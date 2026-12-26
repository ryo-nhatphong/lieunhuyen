"""Source-time planning, adaptive chunking, per-chunk checkpoints, AIMD SttGate v2 and conservative boundary reconciliation."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import random
import re
import shutil
import time
import uuid
from dataclasses import asdict
from difflib import SequenceMatcher
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

from backend import cancellation
from backend.config import DATA_DIR, FFMPEG_EXE

from capcut_tts_api.models import Utterance, Word

PRESETS = {"fast": (300, 1, 4), "balanced": (180, 1.5, 4), "accurate": (120, 2, 2)}

_STT_BACKOFF = (30, 60, 120, 240, 420)
GATE_STATE_FILE: Optional[Path] = None


class SttRateLimitPaused(RuntimeError):
    """Structured exception raised when CapCut STT remains rate-limited after backoff retries."""

    def __init__(
        self,
        message: str,
        *,
        chunk_index: int = 0,
        saved_chunks: int = 0,
        total_chunks: int = 0,
        retry_after_sec: int = 600,
        resume_at_iso: Optional[str] = None,
    ):
        super().__init__(message)
        self.chunk_index = int(chunk_index)
        self.saved_chunks = int(saved_chunks)
        self.total_chunks = int(total_chunks)
        self.retry_after_sec = max(1, int(retry_after_sec))
        if resume_at_iso:
            self.resume_at_iso = str(resume_at_iso)
        else:
            self.resume_at_iso = (
                datetime.now(timezone.utc) + timedelta(seconds=self.retry_after_sec)
            ).isoformat()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": "STT_RATE_LIMIT_PAUSED",
            "message": str(self),
            "saved_chunks": self.saved_chunks,
            "total_chunks": self.total_chunks,
            "failed_chunk": self.chunk_index + 1,
            "chunk_index": self.chunk_index,
            "retry_after_sec": self.retry_after_sec,
            "resume_at_iso": self.resume_at_iso,
            "resumable": True,
        }


def adaptive_chunk_params(seconds: float, cfg: Optional[Dict[str, Any]] = None) -> Tuple[int, float, int]:
    """
    Choose adaptive (target_chunk_sec, pad_sec, default_workers) by video duration to minimize
    CapCut ASR request count and avoid 429 rate limits on long films:
      - <= 30 min (1800s): 300s, max 2 workers
      - 30 - 120 min (7200s): 480s, max 2 workers
      - > 120 min: 600s, default 1 worker
    Explicit `cfg["chunk"]` / `cfg["workers"]` overrides still take precedence.
    """
    cfg = cfg or {}
    preset_name = cfg.get("stt")
    preset_pad = PRESETS[preset_name][1] if preset_name in PRESETS else 1.0

    if seconds <= 1800:
        target, default_workers = 300, 2
    elif seconds <= 7200:
        target, default_workers = 480, 2
    else:
        target, default_workers = 600, 1

    if cfg.get("chunk"):
        target = max(30, int(cfg["chunk"]))
    workers = default_workers
    if cfg.get("workers"):
        workers = max(1, min(2, int(cfg["workers"])))
    return int(target), float(preset_pad), int(workers)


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
        (i, max(0.0, a - pad), min(seconds, b + pad) - max(0.0, a - pad))
        for i, (a, b) in enumerate(zip(boundaries, boundaries[1:]))
    ]


def _trim_boundary_overlap(prev_text: str, next_text: str) -> Tuple[str, str, bool]:
    """
    Detect and strip partial suffix-prefix repetition across an ASR chunk boundary
    (e.g., '...简直像' || '简直像开胃小菜...' or '...谁告诉' || '谁告诉你...').
    Returns (new_prev_text, new_next_text, trimmed_flag).
    """
    p = str(prev_text or "").strip()
    n = str(next_text or "").strip()
    if not p or not n:
        return p, n, False
    # Check longest suffix of p matching prefix of n (up to 16 chars)
    max_k = min(len(p), len(n), 16)
    best_k = 0
    for k in range(max_k, 1, -1):
        sub = p[-k:]
        if n.startswith(sub):
            cjk_cnt = len(re.findall(r"[\u3400-\u9fff]", sub))
            if cjk_cnt >= 2 or len(re.sub(r"\W", "", sub)) >= 4:
                best_k = k
                break
    if best_k <= 0:
        return p, n, False
    # Keep the overlapping phrase in whichever cue has more surrounding context,
    # preferring to keep it at the start of next_text unless prev_text would become empty.
    if len(p) - best_k >= 2:
        return p[:-best_k].rstrip(), n, True
    if len(n) - best_k >= 2:
        return p, n[best_k:].lstrip(), True
    return p, n, False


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
                other_dur = max(1, other.end_time - other.start_time)
                item_dur = max(1, item.end_time - item.start_time)
                shorter = min(other_dur, item_dur)
                gap = item.start_time - other.end_time
                a, b = clean(other.text), clean(item.text)

                # Case 1: Full or near-full duplicate across overlapping pad window
                is_overlap_dup = overlap / shorter >= 0.6
                # Case 2: Tiny <250ms boundary fragment whose text is contained in/similar to adjoining cue
                is_tiny_frag_dup = (
                    gap <= 500
                    and shorter < 250
                    and a
                    and b
                    and (
                        a in b
                        or b in a
                        or (min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.72)
                    )
                )

                if is_overlap_dup or is_tiny_frag_dup:
                    if (
                        a
                        and b
                        and (
                            a == b
                            or is_tiny_frag_dup
                            or (
                                min(len(a), len(b)) >= 4
                                and (
                                    a in b
                                    or b in a
                                    or SequenceMatcher(None, a, b).ratio() >= 0.88
                                )
                            )
                        )
                    ):
                        if len(b) > len(a):
                            merged_item = Utterance(
                                text=item.text,
                                start_time=min(other.start_time, item.start_time),
                                end_time=max(other.end_time, item.end_time),
                                words=getattr(item, "words", None),
                            )
                            out[i] = merged_item
                        else:
                            out[i] = Utterance(
                                text=other.text,
                                start_time=min(other.start_time, item.start_time),
                                end_time=max(other.end_time, item.end_time),
                                words=getattr(other, "words", None),
                            )
                        removed += 1
                        duplicate = True
                        matched.add(i)
                        break

                # Case 3: Partial head-tail phrase overlap across adjoining chunk boundary
                if -1500 <= gap <= 2500 and i == previous - 1:
                    new_prev, new_next, trimmed = _trim_boundary_overlap(other.text, item.text)
                    if trimmed:
                        out[i] = Utterance(
                            text=new_prev,
                            start_time=other.start_time,
                            end_time=other.end_time,
                            words=getattr(other, "words", None),
                        )
                        item = Utterance(
                            text=new_next,
                            start_time=item.start_time,
                            end_time=item.end_time,
                            words=getattr(item, "words", None),
                        )
                        break
            if not duplicate:
                out.append(item)
    return sorted(out, key=lambda u: u.start_time), removed


def source_id(path: Path) -> str:
    try:
        stat = path.stat()
        sig = f"{path.name}/{stat.st_size}/{stat.st_mtime_ns}"
    except OSError:
        sig = f"{path.name}/{str(path)}"
    return hashlib.sha256(sig.encode()).hexdigest()[:20]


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


def _wall_time() -> Optional[float]:
    try:
        val = time.time()
        return float(val) if isinstance(val, (int, float)) else None
    except Exception:
        return None


def _get_gate_state_path() -> Path:
    if GATE_STATE_FILE is not None:
        return Path(GATE_STATE_FILE)
    return Path(DATA_DIR) / ".stt_gate_state.json"


def _read_gate_state() -> Dict[str, Any]:
    path = _get_gate_state_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _write_gate_state(state: Dict[str, Any]) -> None:
    path = _get_gate_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _sleep_interruptible(seconds: float) -> None:
    """Sleep in 0.25s slices checking cancellation so Cancel aborts backoff immediately."""
    rem = float(seconds)
    while rem > 0:
        cancellation.check_cancelled()
        step = min(0.25, rem)
        time.sleep(step)
        rem -= step


class SttGate:
    """
    AIMD Adaptive STT Gate v2:
      - Paces STT chunks across jobs in this process, independently of TTS.
      - Downgrades `active_limit` immediately to 1 on first 429 rate-limit hit.
      - Expands interval to 6-20s + 0.3-1.2s random jitter; only relaxes after >=4 consecutive successes.
      - Persists cooldown window to `DATA_DIR/.stt_gate_state.json` (atomic write) across restarts.
      - Polls in 0.25s cancel-aware steps.
    """

    lock = Lock()
    next_start = 0.0
    interval = 2.2
    successes = 0
    recovering = False
    probing = False
    epoch = 0
    consecutive_429 = 0

    def __init__(self, initial_workers: int = 2, long_video: bool = False):
        self.active_limit = max(1, min(2, int(initial_workers)))
        self.long_video = bool(long_video)
        self.blocked = False
        self.on_wait = None
        self.last_retry_after = 0
        self._sync_from_disk()

    def _sync_from_disk(self) -> Optional[float]:
        """Load persisted cooldown from `.stt_gate_state.json`; returns remaining cooldown sec if active."""
        wall_now = _wall_time()
        if wall_now is None:
            return None
        state = _read_gate_state()
        if not state:
            return None
        cooldown_until = float(state.get("cooldown_until") or 0.0)
        rem = cooldown_until - wall_now
        if rem > 0.2:
            mono_now = time.monotonic()
            with self.lock:
                SttGate.next_start = max(self.next_start, mono_now + rem)
                if state.get("interval"):
                    SttGate.interval = max(self.interval, min(45.0, float(state["interval"])))
                SttGate.recovering = True
                SttGate.consecutive_429 = max(self.consecutive_429, int(state.get("consecutive_429") or 1))
            self.active_limit = 1
            return rem
        return None

    def _enter(self, chunk_index: int = 0):
        rem_disk = self._sync_from_disk()
        notified_disk = False
        while True:
            cancellation.check_cancelled()
            with self.lock:
                if self.blocked:
                    raise SttRateLimitPaused(
                        "CapCut (rate limit) vẫn giới hạn tách SRT. Hãy thử lại sau.",
                        chunk_index=chunk_index,
                        retry_after_sec=max(60, self.last_retry_after or 600),
                    )
                now = time.monotonic()
                if now >= self.next_start and not self.probing:
                    jitter = random.uniform(0.3, 1.2)
                    SttGate.next_start = now + self.interval + jitter
                    SttGate.probing = self.recovering
                    return self.epoch, self.probing
                wait_left = max(0.0, self.next_start - now)
            if rem_disk and not notified_disk and wait_left > 1.0 and self.on_wait:
                notified_disk = True
                self.on_wait(int(round(wait_left)))
            _sleep_interruptible(min(0.25, max(0.05, wait_left)))

    def run(self, chunk, recognize):
        chunk_idx = int(chunk[0]) if chunk else 0
        for attempt in range(len(_STT_BACKOFF) + 1):
            epoch, probe = self._enter(chunk_index=chunk_idx)
            try:
                result = recognize(chunk)
            except cancellation.TaskCancelled:
                raise
            except Exception as exc:
                if not is_stt_rate_limit(exc):
                    raise
                delay = _stt_delay(exc, attempt)
                wall_now = _wall_time()
                with self.lock:
                    SttGate.next_start = max(self.next_start, time.monotonic() + delay)
                    SttGate.interval = min(45.0, max(6.0, self.interval * 1.6))
                    SttGate.successes = 0
                    SttGate.recovering = True
                    SttGate.epoch += 1
                    SttGate.consecutive_429 += 1
                    self.active_limit = 1
                    self.last_retry_after = delay
                    if wall_now is not None:
                        _write_gate_state(
                            {
                                "cooldown_until": wall_now + delay,
                                "interval": round(SttGate.interval, 2),
                                "consecutive_429": SttGate.consecutive_429,
                                "updated_at": wall_now,
                            }
                        )
                    if attempt == len(_STT_BACKOFF):
                        self.blocked = True
                        raise SttRateLimitPaused(
                            f"CapCut (rate limit) vẫn giới hạn tách SRT ở đoạn {chunk_idx + 1}. Hãy thử lại sau.",
                            chunk_index=chunk_idx,
                            retry_after_sec=max(delay, 300),
                        ) from exc
                if self.on_wait:
                    self.on_wait(delay)
            else:
                with self.lock:
                    if epoch == self.epoch:
                        SttGate.successes += 1
                        SttGate.consecutive_429 = 0
                        if self.successes >= 4:
                            SttGate.recovering = False
                            SttGate.interval = max(3.5, self.interval * 0.85)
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


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


class Session:
    def __init__(self, path: Path, seconds: float, language: str, cfg: Optional[Dict[str, Any]] = None, resume: bool = True):
        cfg = cfg or {}
        path = Path(path)
        target, pad, default_workers = adaptive_chunk_params(seconds, cfg)
        self.workers = max(1, min(2, int(cfg.get("workers") or default_workers)))
        self.source_id = source_id(path)
        self.root = path.parent / ".stt" / self.source_id
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        self.forced = cfg.get("retry_ms")
        self.resume = bool(resume)
        self.gate = SttGate(initial_workers=self.workers, long_video=(seconds > 7200))
        self.report: Dict[str, Any] = {"cached": 0, "duplicates": 0, "issues": [], "ocr": []}
        self.silences: List[Tuple[float, float]] = []
        self.audio = path
        self.manifest_path = self.root / "manifest.json"
        self.completed_chunks: set[int] = set()

        if not self.resume:
            # Clear chunk checkpoints & manifest when user explicitly requests fresh start
            for p in self.root.glob("*.json"):
                if p.name == "silence.json":
                    continue
                try:
                    p.unlink()
                except OSError:
                    pass

        # Avoid a full PCM intermediate for long films, low free space, or mocked nonexistent test paths.
        if (
            path.exists()
            and seconds < 30000
            and shutil.disk_usage(self.root).free > seconds * 33000 + 512 * 1024**2
        ):
            self.audio = self.root / "mono.wav"

        meta = self.root / "silence.json"
        if path.exists():
            if not meta.exists() or not self.audio.exists():
                output = ["-f", "null", "-"] if self.audio == path else [str(self.root / "preparing.wav")]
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

        start = next((b for a, b in self.silences if a < 1), 0)
        self.language = (
            detect_language(self.audio, start) if language == "auto" else language
        )
        self.report["language"] = self.language

        # Lock chunk plan from manifest.json on resume so 100% saved chunks match cache keys
        loaded_chunks: Optional[List[Tuple[int, float, float]]] = None
        if self.resume and self.manifest_path.exists():
            try:
                mdata = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if (
                    mdata.get("source_id") == self.source_id
                    and mdata.get("language") == self.language
                    and isinstance(mdata.get("chunks"), list)
                    and mdata["chunks"]
                ):
                    loaded_chunks = [
                        (int(c[0]), float(c[1]), float(c[2]))
                        for c in mdata["chunks"]
                    ]
                    self.completed_chunks = {int(i) for i in (mdata.get("completed") or [])}
            except (OSError, ValueError, TypeError, KeyError):
                loaded_chunks = None

        self.chunks = loaded_chunks if loaded_chunks is not None else plan(seconds, target, pad, self.silences)
        self._save_manifest()

    def _chunk_path(self, chunk) -> Path:
        key = hashlib.sha256(repr((tuple(chunk), self.language)).encode()).hexdigest()
        return self.root / (key + ".json")

    def _is_redo(self, chunk) -> bool:
        forced = getattr(self, "forced", None)
        if forced is None:
            return False
        return chunk[1] * 1000 <= forced < (chunk[1] + chunk[2]) * 1000

    def _save_manifest(self) -> None:
        manifest_path = getattr(self, "manifest_path", None)
        chunks = getattr(self, "chunks", None)
        if not manifest_path or not chunks:
            return
        wall_now = _wall_time() or 0.0
        _atomic_write_json(
            manifest_path,
            {
                "source_id": getattr(self, "source_id", ""),
                "language": self.language,
                "total_chunks": len(chunks),
                "chunks": [list(c) for c in chunks],
                "completed": sorted(getattr(self, "completed_chunks", set())),
                "updated_at": int(wall_now),
            },
        )

    def load_cached_chunk(self, chunk) -> Optional[Tuple[int, List[Utterance]]]:
        """Return (chunk_idx, utterances) if a valid checkpoint exists (including verified_empty)."""
        path = self._chunk_path(chunk)
        if not path.exists() or self._is_redo(chunk):
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if raw.get("verified_empty"):
                    return int(chunk[0]), []
                items = raw.get("utterances")
                if not isinstance(items, list):
                    return None
            elif isinstance(raw, list):
                items = raw
            else:
                return None
            result = [
                Utterance(**{**x, "words": [Word(**w) for w in (x.get("words") or [])]})
                for x in items
            ]
            return int(chunk[0]), result
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def saved_chunk_count(self) -> int:
        chunks = getattr(self, "chunks", [])
        return sum(1 for ch in chunks if self.load_cached_chunk(ch) is not None)

    def run(self, chunk, fn):
        path = self._chunk_path(chunk)
        redo = self._is_redo(chunk)
        cached = self.load_cached_chunk(chunk) if not redo else None
        if cached is not None:
            lock = getattr(self, "lock", None)
            if lock:
                with lock:
                    self.report["cached"] = self.report.get("cached", 0) + 1
            else:
                self.report["cached"] = self.report.get("cached", 0) + 1
            return cached

        i, result = self.gate.run(chunk, fn)
        recovering = getattr(self.gate, "recovering", False) is True
        if not result and not recovering:
            _, start, duration = chunk
            quiet = sum(
                max(0, min(end, start + duration) - max(begin, start))
                for begin, end in self.silences
            )
            if duration - quiet >= 3:
                i, result = self.gate.run(chunk, fn)

        if redo and not result and path.exists():
            raise ValueError("Không có lời thoại mới. Đã giữ kết quả cũ.")

        if result:
            _atomic_write_json(path, [asdict(u) for u in result])
        else:
            # Persist verified-empty checkpoint so Resume never re-sends silent/music segments
            _atomic_write_json(path, {"utterances": [], "verified_empty": True})
            self.report["issues"].append(
                {
                    "ms": round(chunk[1] * 1000),
                    "reason": f"Đoạn {i + 1} không trả lời thoại",
                }
            )

        lock = getattr(self, "lock", None)
        if lock:
            with lock:
                if hasattr(self, "completed_chunks"):
                    self.completed_chunks.add(int(i))
                    self._save_manifest()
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
