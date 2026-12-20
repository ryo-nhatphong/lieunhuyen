"""Source-time planning, per-chunk checkpoints and conservative boundary reconciliation."""

import hashlib
import json
import os
import re
import time
import shutil
import uuid
from dataclasses import asdict
from difflib import SequenceMatcher
from threading import Lock

from capcut_tts_api.models import Utterance, Word

from backend import cancellation
from backend.config import FFMPEG_EXE

PRESETS = {"fast": (300, 1, 4), "balanced": (180, 1.5, 4), "accurate": (120, 2, 2)}


def plan(seconds, target, pad, silences):
    boundaries = [0.0]
    while seconds - boundaries[-1] > target + 10:
        ideal = boundaries[-1] + target
        choices = [
            min(b, max(a, ideal))
            for a, b in silences
            if a <= ideal + 8 and b >= ideal - 8
        ]
        boundaries.append(min(choices, key=lambda x: abs(x - ideal), default=ideal))
    boundaries.append(seconds)
    return [
        (i, max(0, a - pad), min(seconds, b + pad) - max(0, a - pad))
        for i, (a, b) in enumerate(zip(boundaries, boundaries[1:]))
    ]


def reconcile(groups):
    """Only compare across adjoining batches, never collapse repeats within one batch."""

    def clean(text):
        return re.sub(r"\W", "", text).casefold()

    out = []
    removed = 0
    for group in groups:
        previous = len(out)
        matched = set()
        for item in group:
            duplicate = False
            for i in range(previous - 1, -1, -1):
                other = out[i]
                if other.end_time < item.start_time - 4000:
                    break
                if i in matched:
                    continue
                overlap = min(other.end_time, item.end_time) - max(
                    other.start_time, item.start_time
                )
                shorter = max(
                    1,
                    min(
                        other.end_time - other.start_time,
                        item.end_time - item.start_time,
                    ),
                )
                if overlap / shorter < 0.6:
                    continue
                a, b = clean(other.text), clean(item.text)
                if (
                    a
                    and b
                    and (
                        a == b
                        or min(len(a), len(b)) >= 4
                        and (
                            a in b
                            or b in a
                            or SequenceMatcher(None, a, b).ratio() >= 0.88
                        )
                    )
                ):
                    if len(b) > len(a):
                        out[i] = item
                    removed += 1
                    duplicate = True
                    matched.add(i)
                    break
            if not duplicate:
                out.append(item)
    return sorted(out, key=lambda u: u.start_time), removed


def source_id(path):
    stat = path.stat()
    return hashlib.sha256(
        f"{path.name}/{stat.st_size}/{stat.st_mtime_ns}".encode()
    ).hexdigest()[:20]


def detect_language(path, start):
    try:
        import numpy as np
        from faster_whisper import WhisperModel

        samples = cancellation.run(
            [
                FFMPEG_EXE,
                "-v",
                "error",
                "-ss",
                str(start),
                "-i",
                str(path),
                "-t",
                "20",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "f32le",
                "-",
            ],
            capture_output=True,
            check=True,
            timeout=90,
        )
        model = WhisperModel(
            os.getenv("CW_WHISPER_MODEL", "tiny"),
            device="cpu",
            compute_type="int8",
            local_files_only=True,
        )
        _, info = model.transcribe(
            np.frombuffer(samples.stdout, dtype="float32"), beam_size=1
        )
        if info.language_probability >= 0.55:
            return {
                "zh": "zh-CN",
                "ja": "ja-JP",
                "ko": "ko-KR",
                "en": "en-US",
                "vi": "vi-VN",
            }[info.language]
    except (ImportError, OSError, ValueError, KeyError, RuntimeError):
        pass
    raise ValueError(
        "Không xác định được ngôn ngữ. Chọn thủ công hoặc cài faster-whisper và mô hình tiny cục bộ."
    )


_STT_BACKOFF = (20, 40, 60, 90, 120)


class SttGate:
    """Pace STT chunks across jobs in this process, independently of TTS."""

    lock = Lock()
    next_start = 0.0
    interval = 2.2
    successes = 0
    recovering = False
    probing = False
    epoch = 0

    def __init__(self):
        self.blocked = False
        self.on_wait = None

    def _enter(self):
        while True:
            cancellation.check_cancelled()
            with self.lock:
                if self.blocked:
                    raise RuntimeError("CapCut (rate limit) vẫn giới hạn tách SRT. Hãy thử lại sau.")
                now = time.monotonic()
                if now >= self.next_start and not self.probing:
                    SttGate.next_start = now + self.interval
                    SttGate.probing = self.recovering
                    return self.epoch, self.probing
            time.sleep(0.25)

    def run(self, chunk, recognize):
        for attempt in range(len(_STT_BACKOFF) + 1):
            epoch, probe = self._enter()
            try:
                result = recognize(chunk)
            except cancellation.TaskCancelled:
                raise
            except Exception as exc:
                if not is_stt_rate_limit(exc):
                    raise
                delay = _stt_delay(exc, attempt)
                with self.lock:
                    SttGate.next_start = max(self.next_start, time.monotonic() + delay)
                    SttGate.interval = min(6.0, self.interval * 1.35)
                    SttGate.successes = 0
                    SttGate.recovering = True
                    SttGate.epoch += 1
                    if attempt == len(_STT_BACKOFF):
                        self.blocked = True
                        raise RuntimeError(
                            f"CapCut (rate limit) vẫn giới hạn tách SRT ở đoạn {chunk[0] + 1}. Hãy thử lại sau."
                        ) from exc
                if self.on_wait:
                    self.on_wait(delay)
            else:
                with self.lock:
                    if epoch == self.epoch:
                        SttGate.successes += 1
                        if self.successes >= 2:
                            SttGate.recovering = False
                            SttGate.interval = max(2.2, self.interval * 0.9)
                return result
            finally:
                if probe:
                    with self.lock:
                        SttGate.probing = False


def _stt_delay(exc, attempt):
    from email.utils import parsedate_to_datetime
    from math import ceil

    delay = _STT_BACKOFF[min(attempt, len(_STT_BACKOFF) - 1)]
    header = getattr(exc, "retry_after", None) or getattr(
        getattr(exc, "response", None), "headers", {}
    ).get("Retry-After")
    if header:
        try:
            value = str(header).strip()
            seconds = int(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp() - time.time()
            delay = max(delay, ceil(seconds))
        except (ValueError, TypeError, OverflowError):
            pass
    return delay


class Session:
    def __init__(self, path, seconds, language, cfg):
        target, pad, self.workers = PRESETS[cfg["stt"]]
        self.workers = int(cfg.get("workers") or self.workers)
        target = int(cfg.get("chunk") or target)
        self.root = path.parent / ".stt" / source_id(path)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.forced = cfg.get("retry_ms")
        self.gate = SttGate()
        self.report = {"cached": 0, "duplicates": 0, "issues": [], "ocr": []}
        self.silences = []
        self.audio = path
        # Avoid a full PCM intermediate for long films or low free space.
        if (
            seconds < 30000
            and shutil.disk_usage(self.root).free > seconds * 33000 + 512 * 1024**2
        ):
            self.audio = self.root / "mono.wav"
        meta = self.root / "silence.json"
        if not meta.exists() or not self.audio.exists():
            output = ["-f", "null", "-"] if self.audio == path else [str(self.audio)]
            if self.audio != path:
                output = [str(self.root / "preparing.wav")]
            res = cancellation.run(
                [
                    FFMPEG_EXE,
                    "-y",
                    "-nostats",
                    "-i",
                    str(path),
                    "-vn",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-af",
                    "silencedetect=noise=-36dB:d=0.32",
                    *output,
                ],
                capture_output=True,
                check=True,
                timeout=3600,
            )
            if self.audio != path:
                (self.root / "preparing.wav").replace(self.audio)
            marks = re.findall(rb"silence_(?:start|end): ([\d.]+)", res.stderr)
            self.silences = list(zip(map(float, marks[::2]), map(float, marks[1::2])))
            meta.write_text(json.dumps(self.silences))
        else:
            self.silences = json.loads(meta.read_text())
        self.chunks = plan(seconds, target, pad, self.silences)
        start = next((b for a, b in self.silences if a < 1), 0)
        self.language = (
            detect_language(self.audio, start) if language == "auto" else language
        )
        self.report["language"] = self.language

    def run(self, chunk, fn):
        key = hashlib.sha256(repr((chunk, self.language)).encode()).hexdigest()
        path = self.root / (key + ".json")
        redo = (
            self.forced is not None
            and chunk[1] * 1000 <= self.forced < (chunk[1] + chunk[2]) * 1000
        )
        if path.exists() and not redo:
            try:
                items = json.loads(path.read_text(encoding="utf8"))
                result = [
                    Utterance(**{**x, "words": [Word(**w) for w in x["words"]]})
                    for x in items
                ]
                with self.lock:
                    self.report["cached"] += 1
                return chunk[0], result
            except (ValueError, TypeError, KeyError):
                pass
        i, result = self.gate.run(chunk, fn)
        if not result:
            _, start, duration = chunk
            quiet = sum(max(0, min(end, start + duration) - max(begin, start))
                        for begin, end in self.silences)
            if duration - quiet >= 3:
                i, result = self.gate.run(chunk, fn)
        if redo and not result and path.exists():
            raise ValueError("Không có lời thoại mới. Đã giữ kết quả cũ.")
        if result:
            tmp = path.with_suffix("." + uuid.uuid4().hex)
            tmp.write_text(json.dumps([asdict(u) for u in result]), encoding="utf8")
            tmp.replace(path)
        else:
            self.report["issues"].append(
                {
                    "ms": round(chunk[1] * 1000),
                    "reason": f"Đoạn {i + 1} không trả lời thoại",
                }
            )
        return i, result

    def inspect(self, utts, seconds):
        prev = 0
        for u in utts:
            gap = (u.start_time - prev) / 1000
            if gap >= 6:
                silent = sum(
                    max(0, min(b, u.start_time / 1000) - max(a, prev / 1000))
                    for a, b in self.silences
                )
                if gap - silent >= 4:
                    self.report["issues"].append(
                        {"ms": prev, "reason": "Có âm thanh chưa có phụ đề"}
                    )
            if (
                u.start_time < prev
                or not 350 <= u.end_time - u.start_time <= 9000
                or len(u.text) > 90
            ):
                self.report["issues"].append(
                    {"ms": u.start_time, "reason": "Kiểm tra độ dài hoặc mốc chồng lấn"}
                )
            prev = max(prev, u.end_time)
        if seconds - prev / 1000 >= 6:
            silent = sum(max(0, b - max(a, prev / 1000)) for a, b in self.silences)
            if seconds - prev / 1000 - silent >= 4:
                self.report["issues"].append(
                    {"ms": prev, "reason": "Kiểm tra âm thanh cuối phim"}
                )


def is_stt_rate_limit(exc) -> bool:
    """Trả True nếu lỗi là rate limit (dùng lại capcut_tts_native.is_rate_limit_error hoặc regex 429)."""
    from backend.capcut_tts_native import is_rate_limit_error
    return is_rate_limit_error(exc) or bool(re.search(r"\b429\b|rate[_-]limit", str(exc), re.I))
