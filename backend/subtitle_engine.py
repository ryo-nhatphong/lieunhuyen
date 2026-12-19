"""Source-time planning, per-chunk checkpoints and conservative boundary reconciliation."""

import hashlib
import json
import os
import re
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


class Session:
    def __init__(self, path, seconds, language, cfg):
        target, pad, self.workers = PRESETS[cfg["stt"]]
        self.workers = int(cfg.get("workers") or self.workers)
        target = int(cfg.get("chunk") or target)
        self.root = path.parent / ".stt" / source_id(path)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.forced = cfg.get("retry_ms")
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
        i, result = fn(chunk)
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
