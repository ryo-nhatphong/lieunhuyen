import asyncio
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.config import FFMPEG_EXE, VOICE_PREVIEW_DIR
from capcut_tts_api import CapCutClient
from capcut_tts_api.models import SubtitleResult, Utterance
from backend import cancellation


class TTSWorkerPool:
    """
    Persistent pool of disposable `tts_worker --daemon` subprocesses.
    Reuses HTTP keep-alive connections & Voice.json cache across cues (2-3x faster)
    while preserving instant process-tree termination on Cancel.
    """

    def __init__(self, max_workers: int = 6, cancel_check: Optional[Any] = None) -> None:
        self.max_workers = max(1, int(max_workers))
        self.cancel_check = cancel_check or (lambda: False)
        self._lock = threading.Lock()
        self._idle: "queue.Queue[subprocess.Popen]" = queue.Queue()
        self._all: List[subprocess.Popen] = []
        self._closed = False
        self._cwd = str(Path(__file__).resolve().parents[1])
        py = Path(sys.executable)
        if py.name.lower() == "pythonw.exe":
            py = py.with_name("python.exe")
        self._python = str(py)

    def _spawn(self) -> subprocess.Popen:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            [self._python, "-X", "utf8", "-m", "backend.tts_worker", "--daemon"],
            cwd=self._cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        with self._lock:
            self._all.append(proc)
        return proc

    @staticmethod
    def _kill_proc(proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.5)
        except Exception:
            pass
        finally:
            if proc.poll() is not None:
                for pipe in (proc.stdin, proc.stdout, proc.stderr):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except OSError:
                            pass

    def _acquire(self) -> subprocess.Popen:
        while True:
            try:
                proc = self._idle.get_nowait()
            except queue.Empty:
                return self._spawn()
            if proc.poll() is None:
                return proc

    def _release(self, proc: subprocess.Popen, healthy: bool) -> None:
        if healthy and not self._closed and proc.poll() is None:
            self._idle.put(proc)
        else:
            self._kill_proc(proc)

    def submit(self, *, output_path: Path, **values: Any) -> Dict[str, Any]:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        cancellation.check_cancelled(self.cancel_check)
        proc = self._acquire()
        healthy = False
        try:
            with tempfile.TemporaryDirectory(prefix="_tts_job_", dir=output_path.parent) as temp:
                pending = Path(temp) / f"speech{output_path.suffix or '.mp3'}"
                payload = dict(values)
                payload["output_path"] = str(pending)
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps(payload, ensure_ascii=True) + "\n")
                proc.stdin.flush()

                result_box: Dict[str, Any] = {}

                def _reader() -> None:
                    try:
                        for ln in proc.stdout:  # type: ignore[union-attr]
                            if ln.startswith("CINEWEAVE_TTS_RESULT="):
                                result_box["line"] = ln.split("=", 1)[1].strip()
                                return
                    except Exception as exc:
                        result_box["err"] = str(exc)

                t = threading.Thread(target=_reader, daemon=True)
                t.start()
                deadline = time.monotonic() + 360.0
                while t.is_alive():
                    if self.cancel_check():
                        self._kill_proc(proc)
                        raise cancellation.TaskCancelled("Đã dừng lồng tiếng theo yêu cầu.")
                    if time.monotonic() > deadline:
                        self._kill_proc(proc)
                        raise TimeoutError("TTS worker quá thời gian chờ (360s)")
                    t.join(timeout=0.15)

                cancellation.check_cancelled(self.cancel_check)
                if "line" not in result_box:
                    raise RuntimeError(result_box.get("err") or "TTS worker không trả kết quả hợp lệ")
                parsed = json.loads(result_box["line"])
                if not parsed.get("ok"):
                    healthy = proc.poll() is None
                    raise RuntimeError(parsed.get("error") or "TTS worker báo lỗi")
                info = parsed["data"]
                if not pending.is_file():
                    raise RuntimeError("TTS worker không tạo được file audio")
                os.replace(pending, output_path)
                info["audio_path"] = str(output_path)
                healthy = True
                return info
        finally:
            self._release(proc, healthy)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            procs = list(self._all)
            self._all.clear()
        for p in procs:
            self._kill_proc(p)

    def __enter__(self) -> "TTSWorkerPool":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def generate_tts_cancellable(*, cancel_check, output_path, **values):
    """Isolate blocking third-party HTTP/retry calls so Cancel really stops them."""
    import json, os, sys
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cancellation.check_cancelled(cancel_check)
    with tempfile.TemporaryDirectory(prefix='_tts_job_', dir=output_path.parent) as temp:
        pending = Path(temp) / 'speech.mp3'
        values['output_path'] = str(pending)
        python = Path(sys.executable)
        if python.name.lower() == 'pythonw.exe': python = python.with_name('python.exe')
        result = cancellation.run([str(python), '-X', 'utf8', '-m', 'backend.tts_worker'],
            cwd=str(Path(__file__).resolve().parents[1]), input=json.dumps(values),
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=360,
            cancel_check=cancel_check)
        cancellation.check_cancelled(cancel_check)
        if result.returncode:
            raise RuntimeError('TTS worker thất bại: ' + (result.stderr or '')[-400:])
        line=next((line for line in reversed((result.stdout or '').splitlines()) if line.startswith('CINEWEAVE_TTS_RESULT=')), None)
        if not line or not pending.is_file(): raise RuntimeError('TTS worker không trả audio hợp lệ')
        info=json.loads(line.split('=',1)[1])
        cancellation.check_cancelled(cancel_check)
        os.replace(pending, output_path)
        info['audio_path']=str(output_path)
        return info


def get_media_duration_ms(file_path: Path, *, require_mp3_24k: bool = False) -> int:
    """Measure media duration in milliseconds (instant Python wave header for .wav, FFmpeg fallback)."""
    try:
        if not require_mp3_24k and file_path.suffix.lower() == ".wav" and file_path.is_file():
            import wave
            with wave.open(str(file_path), "rb") as wf:
                fr = wf.getframerate()
                if fr > 0:
                    return int(round((wf.getnframes() / float(fr)) * 1000))
    except Exception:
        pass
    try:
        proc = cancellation.run(
            [FFMPEG_EXE, "-i", str(file_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        output = proc.stderr or ""
        if require_mp3_24k and not re.search(r"Audio: mp3[^,]*, 24000 Hz", output):
            return 0
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+)\.(\d+)", output)
        if m:
            h, mins, s, frac = m.groups()
            ms = int(frac.ljust(3, "0")[:3])
            return ((int(h) * 3600) + (int(mins) * 60) + int(s)) * 1000 + ms
    except Exception:
        pass
    return 0


def get_video_dimensions(file_path: Path) -> Dict[str, Any]:
    """Extract width, height, fps, and duration_ms of a video using FFmpeg."""
    info = {"width": 1080, "height": 1920, "fps": 30.0, "duration_ms": 10000}
    info["duration_ms"] = get_media_duration_ms(file_path) or 10000
    try:
        proc = cancellation.run(
            [FFMPEG_EXE, "-i", str(file_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        output = proc.stderr or ""
        for line in output.splitlines():
            if "Video:" in line:
                m_res = re.search(r"(\d{2,5})x(\d{2,5})", line)
                if m_res:
                    info["width"] = int(m_res.group(1))
                    info["height"] = int(m_res.group(2))
                m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
                if m_fps:
                    info["fps"] = float(m_fps.group(1))
                break
    except Exception:
        pass
    return info


def extract_audio_for_stt(
    video_path: Path,
    out_mp3: Path,
    start_sec: Optional[float] = None,
    duration_sec: Optional[float] = None,
    clean_voice: bool = False,
) -> Path:
    """Extract lightweight mono 16kHz MP3 (or a specific time chunk for 60+ hour videos) for fast CapCut STT upload."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    base_cmd = [FFMPEG_EXE, "-y"]
    if start_sec is not None and start_sec > 0:
        base_cmd.extend(["-ss", f"{start_sec:.2f}"])
    base_cmd.extend(["-i", str(video_path)])
    if duration_sec is not None and duration_sec > 0:
        base_cmd.extend(["-t", f"{duration_sec:.2f}"])
    tail = ["-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", str(out_mp3)]
    if clean_voice:
        af_cmd = base_cmd + ["-af", "highpass=f=100,lowpass=f=7600,afftdn=nf=-25,dynaudnorm=f=150:g=15"] + tail
        res = cancellation.run(af_cmd, capture_output=True, timeout=300)
        if res.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 0:
            return out_mp3
    cancellation.run(base_cmd + tail, capture_output=True, check=True, timeout=300)
    return out_mp3


def extract_audio_pitch_f0(audio_path: Path, start_ms: int, end_ms: int) -> float:
    """Measure median fundamental frequency (pitch F0) of an audio segment using autocorrelation."""
    try:
        import numpy as np
        import wave
        dur_s = max(0.2, (end_ms - start_ms) / 1000.0)
        start_s = start_ms / 1000.0
        trash_dir = Path("F:/Trash/Temp")
        if not trash_dir.exists():
            trash_dir = Path(tempfile.gettempdir())
        out_wav = trash_dir / f"p_{start_ms}_{end_ms}_{int(time.time()*1000)%10000}.wav"

        cmd = [
            FFMPEG_EXE, "-y",
            "-ss", f"{start_s:.3f}",
            "-i", str(audio_path),
            "-t", f"{dur_s:.3f}",
            "-vn", "-ar", "16000", "-ac", "1", "-f", "wav",
            str(out_wav)
        ]
        cancellation.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
        with wave.open(str(out_wav), "rb") as wf:
            samples = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
        try:
            out_wav.unlink(missing_ok=True)
        except Exception:
            pass

        frame_size = 640
        hop_size = 320
        pitches = []
        for i in range(0, len(samples) - frame_size, hop_size):
            frame = samples[i:i + frame_size]
            frame = frame - np.mean(frame)
            if np.std(frame) < 120:
                continue
            corr = np.correlate(frame, frame, mode='full')[len(frame)//2:]
            min_lag = 16000 // 400
            max_lag = 16000 // 70
            if len(corr) > max_lag:
                peak = min_lag + np.argmax(corr[min_lag:max_lag])
                if corr[peak] > 0.35 * corr[0]:
                    pitches.append(16000 / peak)
        return float(np.median(pitches)) if pitches else 0.0
    except Exception:
        return 0.0


def smart_merge_utterances(
    utterances: List[Utterance],
    max_gap_ms: int = 380,
    max_duration_ms: int = 4800,
    max_chars_zh: int = 20,
    audio_path: Optional[Path] = None,
) -> List[Utterance]:
    """
    Merge fragmented CapCut ASR word/phrase chunks into natural, complete film dialogue sentences
    (2.0s - 4.5s per cue) while using Acoustic Pitch (F0) & Word-Level Timestamps to prevent
    merging across different speaker voices/tones even when gap is < 400ms.
    """
    if not utterances:
        return []

    # Measure acoustic pitch (F0) only for short clips (<= 180 cues) to avoid spawning
    # thousands of sequential FFmpeg subprocesses on 1-2+ hour videos.
    pitch_cache = {}
    if audio_path and audio_path.exists() and len(utterances) <= 180:
        for u in utterances:
            pitch_cache[u.start_time] = extract_audio_pitch_f0(audio_path, u.start_time, u.end_time)

    # Tonal & semantic merging
    merged: List[Utterance] = []
    sentence_end_re = re.compile(r"[。！？!?…\.\n]+$")

    for u in utterances:
        text = (u.text or "").strip()
        if not text:
            continue
        if not merged:
            merged.append(
                Utterance(
                    text=text,
                    start_time=u.start_time,
                    end_time=u.end_time,
                    words=list(u.words or []),
                    translation_text=u.translation_text,
                )
            )
            continue

        prev = merged[-1]
        gap = u.start_time - prev.end_time
        combined_dur = u.end_time - prev.start_time
        is_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in (prev.text + text))
        joiner = "" if is_cjk else " "
        combined_text = f"{prev.text}{joiner}{text}"
        char_limit = max_chars_zh if is_cjk else int(max_chars_zh * 2.2)

        # Check acoustic pitch difference: if different character is speaking, NEVER merge!
        prev_pitch = pitch_cache.get(prev.start_time, 0.0)
        curr_pitch = pitch_cache.get(u.start_time, 0.0)
        is_different_speaker_tone = False
        if prev_pitch > 0 and curr_pitch > 0:
            pitch_diff = abs(curr_pitch - prev_pitch)
            if pitch_diff > 12.0:
                is_different_speaker_tone = True

        if (
            gap <= max_gap_ms
            and combined_dur <= max_duration_ms
            and len(combined_text) <= char_limit
            and not is_different_speaker_tone
            and not sentence_end_re.search(prev.text)
        ):
            prev.text = combined_text
            prev.end_time = max(prev.end_time, u.end_time)
            if prev.words is not None and u.words:
                prev.words.extend(u.words)
            if u.translation_text:
                prev.translation_text = (
                    f"{prev.translation_text or ''}{joiner}{u.translation_text}".strip()
                )
        else:
            merged.append(
                Utterance(
                    text=text,
                    start_time=u.start_time,
                    end_time=u.end_time,
                    words=list(u.words or []),
                    translation_text=u.translation_text,
                )
            )
    return merged


_ROMAN_VI_CONTEXT_RE = re.compile(
    r"(?<!\w)(?P<label>chương|phần|tập|hồi|cấp|đời|thế\s+kỷ|quyển|mục|điều|loại|nhóm|hạng|bậc|"
    r"phim|mùa|season|part|chapter|vol\.?|volume)(?=\s|[:.–(])"
    r"\s*(?P<number_word>số\s+)?(?:[:.–-]\s*)?\(?\s*\Z",
    re.IGNORECASE,
)
_REGNAL_VI_CONTEXT_RE = re.compile(
    r"(?i:(?<!\w)(?:vua|hoàng\s+đế|giáo\s+hoàng))\s+[^\W\d_]+\s+\Z",
)
_STANDALONE_VI_RE = re.compile(r"(?<!\w)vi(?!\w)", re.IGNORECASE)


def sanitize_vietnamese_tts_text(text: str) -> str:
    """Disambiguate spoken 'vi' without altering stored subtitle text."""
    if not text or "vi" not in text.lower():
        return text

    def _replace(match: re.Match) -> str:
        before = text[:match.start()]
        token = match.group(0)
        ordinal = _ROMAN_VI_CONTEXT_RE.search(before)
        if ordinal:
            # A lowercase token followed by another word can belong to phrases
            # such as “loại vi khuẩn”, not to a numbered section.
            phrase_continues = re.match(r"\s+\w", text[match.end():])
            explicit_label = ordinal.group("label").casefold() in {"chương", "tập", "hồi", "chapter", "season"}
            if token == "VI" or ordinal.group("number_word") or explicit_label or not phrase_continues:
                return "VI"
        if token == "VI" and _REGNAL_VI_CONTEXT_RE.search(before):
            return "VI"
        return "vy" if token.islower() else "Vy"

    return _STANDALONE_VI_RE.sub(_replace, text)


def condense_vietnamese_text_for_slot(text: str, slot_ms: int) -> str:
    """
    Tự động rút gọn các hư từ, từ đệm và đại từ rườm rà trong bản dịch
    khi thời lượng câu gốc quá ngắn (< 3.0s) và mật độ từ vượt quá 3.6 từ/giây.
    Bảo toàn 100% nghĩa gốc điện ảnh nhưng giúp TTS đọc vừa vặn không bị tràn slot.
    """
    if not text or slot_ms <= 0:
        return text

    words = text.split()
    slot_sec = slot_ms / 1000.0
    words_per_sec = len(words) / slot_sec if slot_sec > 0 else 0

    # Nếu mật độ từ bình thường hoặc thời lượng câu thoải mái (> 3.8s), giữ nguyên bản dịch
    if words_per_sec <= 3.6 or slot_sec >= 3.8:
        return text

    condensed = text
    replacements = [
        (r"\bthì ra là\b", "hóa ra"),
        (r"\bquả nhiên là\b", "quả nhiên"),
        (r"\bliệu có thể\b", "liệu"),
        (r"\bhay không\?", "không?"),
        (r"\bđược hay không\b", "được không"),
        (r"\bcủa chúng ta\b", "chúng ta"),
        (r"\bcủa ngươi\b", "ngươi"),
        (r"\bcủa ta\b", "ta"),
        (r"\bngươi có biết rằng\b", "ngươi có biết"),
        (r"\bvậy thì\b", ""),
        (r"\bcho nên là\b", "nên"),
        (r"\bbởi vì\b", "vì"),
        (r"\bchính là vì\b", "vì"),
        (r"\bnhất định phải\b", "phải"),
        (r"\bhoàn toàn không\b", "không hề"),
        (r"\bcó thể nói là\b", "coi như"),
    ]
    for pattern, repl in replacements:
        condensed = re.sub(pattern, repl, condensed, flags=re.IGNORECASE)

    condensed = re.sub(r"\s+", " ", condensed).strip()
    return condensed


def normalize_timestamps(utterances: List[Utterance]) -> List[Utterance]:
    """Keep SRT and cue timing identical, with 400 ms preferred and 120 ms minimum."""
    from dataclasses import replace

    ordered = sorted(utterances, key=lambda u: (u.start_time, u.end_time))
    normalized = []
    previous_end = 0
    for i, u in enumerate(ordered):
        start = max(previous_end, int(u.start_time))
        end = max(start + 400, int(u.end_time))
        if i + 1 < len(ordered):
            end = min(end, int(ordered[i + 1].start_time))
        previous_end = max(start + 120, end)
        normalized.append(replace(u, start_time=start, end_time=previous_end))
    return normalized


class CapCutService:
    """Service layer wrapping K07VN/capcut-tts-api for Voice Bank, TTS, and fast CapCut STT."""

    def __init__(self) -> None:
        self.client = CapCutClient(timeout=60.0)
        self._thread_local = threading.local()
        self._voice_cache_lock = threading.Lock()
        self._voice_lookup: Dict[str, Tuple[str, str]] = {}

    def _get_thread_client(self) -> CapCutClient:
        """Return a per-thread CapCutClient so requests.Session is never shared across threads."""
        cli = getattr(self._thread_local, "client", None)
        if cli is None:
            cli = CapCutClient(timeout=60.0)
            self._thread_local.client = cli
        return cli

    def _resolve_voice_cached(self, voice_type: Optional[str]) -> Tuple[str, Optional[str]]:
        """Cache Voice.json lookups in memory instead of re-reading from disk on every cue."""
        target = (voice_type or "BV074_streaming").strip() or "BV074_streaming"
        key = target.lower()
        if not self._voice_lookup:
            with self._voice_cache_lock:
                if not self._voice_lookup:
                    try:
                        for v in self.client.list_voices():
                            pair = (v.voice_type, v.resource_id)
                            self._voice_lookup[v.voice_type.lower()] = pair
                            self._voice_lookup[v.display_name.lower()] = pair
                    except Exception:
                        pass
        hit = self._voice_lookup.get(key)
        if hit:
            return hit[0], hit[1]
        return target, None

    def get_voice_catalog(self, lang: Optional[str] = None) -> List[Dict[str, Any]]:
        voices = self.client.list_voices(lang=lang)
        items = []
        for v in voices:
            is_vi = v.lang.lower() == "vi-vn" or v.lan.lower() == "vi"
            is_zh = v.lang.lower().startswith("zh") or v.lan.lower().startswith("zh")
            category = "Tiếng Việt (vi-VN)" if is_vi else ("Tiếng Trung (zh-CN)" if is_zh else f" Quốc tế ({v.lang})")
            items.append(
                {
                    "voice_type": v.voice_type,
                    "display_name": v.display_name,
                    "resource_id": v.resource_id,
                    "lang": v.lang,
                    "lan": v.lan,
                    "category": category,
                    "is_vietnamese": is_vi,
                }
            )
        # Sort Vietnamese voices first, then Chinese, then others
        items.sort(
            key=lambda x: (
                0 if x["is_vietnamese"] else (1 if x["lang"].lower().startswith("zh") else 2),
                x["display_name"],
            )
        )
        return items

    def fast_transcribe_to_cues(
        self,
        media_path: Path,
        language: str = "zh-CN",
        smart_merge: bool = True,
        chunk_duration_sec: Optional[int] = None,
        progress_callback: Optional[Any] = None,
        studio=None,
        original=None,
        workers: Optional[int] = None,
        resume: bool = True,
        fallback_local_whisper: bool = False,
    ) -> Dict[str, Any]:
        """
        Upload audio to CapCut STT (same engine as CapCut Auto Captions) and return cues + .srt string.
        v4.3.0: Always-on Session checkpoint + manifest locking, adaptive chunk sizing, single-extract per chunk,
        and AIMD lazy worker queue that downgrades to 1 worker immediately on the first 429.
        """
        from collections import deque
        from concurrent.futures import FIRST_COMPLETED, wait
        from dataclasses import replace
        import uuid

        from backend import subtitle_engine as engine
        from backend.capcut_tts_native import make_fresh_capcut_client
        from backend.hardsub_ocr import build_qa_report
        from backend.tab_context import ContextPool

        media_path = Path(media_path)
        total_dur_ms = get_media_duration_ms(media_path) or 10000
        total_dur_sec = total_dur_ms / 1000.0

        is_studio_v2 = bool(studio and studio.get("stt") in engine.PRESETS)
        session_cfg: Dict[str, Any] = dict(studio) if isinstance(studio, dict) else {}
        if chunk_duration_sec is not None and not session_cfg.get("chunk"):
            session_cfg["chunk"] = int(chunk_duration_sec)
        if workers is not None:
            session_cfg["workers"] = max(1, min(2, int(workers)))

        session = engine.Session(media_path, total_dur_sec, language, session_cfg, resume=resume)
        chunks = session.chunks
        language = session.language

        if progress_callback:
            progress_callback(10, 100, f"⚡ Đang tách âm thanh & gửi lên CapCut ASR ({len(chunks)} phân đoạn)...")

        done_cnt = 0
        gate = session.gate
        if progress_callback:
            gate.on_wait = lambda seconds: progress_callback(
                15 + round(done_cnt * 75 / len(chunks)) if len(chunks) > 1 else 35,
                100,
                f"CapCut giới hạn tách SRT (đã tự hạ về 1 luồng). Chờ {seconds} giây rồi thử lại đoạn đang dở.",
            )

        def _recognize_with_audio(chunk_info, upload_target: Path):
            c_idx, start_s, _ = chunk_info
            last_err: Optional[Exception] = None
            sub_result = None
            for attempt in range(3):
                try:
                    local_client = make_fresh_capcut_client(timeout=90.0)
                    stt_res = local_client.transcribe_file(
                        upload_target,
                        language=language,
                        translation_language="vi-VN",
                        use_translation=False,
                        timeout=240.0,
                    )
                    sub_result = local_client.extract_subtitles(stt_res)
                    last_err = None
                    break
                except cancellation.TaskCancelled:
                    raise
                except Exception as exc:
                    if engine.is_stt_rate_limit(exc):
                        raise  # The whole STT job must pause together.
                    last_err = exc
                    if attempt < 2:
                        jitter = ((hash((c_idx, attempt, int(time.time()))) & 0xFF) / 255.0) * 0.6
                        time.sleep(1.5 * (attempt + 1) + jitter)
            if last_err is not None or sub_result is None:
                raise RuntimeError(f"Phân đoạn {c_idx + 1} thất bại sau 3 lần thử: {last_err}") from last_err
            offset_ms = int(round(start_s * 1000))
            chunk_utts = []
            for u in sub_result.utterances:
                chunk_utts.append(
                    Utterance(
                        text=u.text,
                        start_time=int(u.start_time) + offset_ms,
                        end_time=int(u.end_time) + offset_ms,
                        words=[
                            replace(w, start_time=w.start_time + offset_ms, end_time=w.end_time + offset_ms)
                            for w in (u.words or [])
                        ]
                        if (is_studio_v2 and u.words)
                        else u.words,
                        translation_text=u.translation_text,
                    )
                )
            return c_idx, chunk_utts

        def _process_chunk(chunk_info):
            cancellation.check_cancelled()
            # Short-circuit from cache without touching FFmpeg
            cached = session.load_cached_chunk(chunk_info)
            if cached is not None:
                with session.lock:
                    session.report["cached"] = session.report.get("cached", 0) + 1
                return cached

            c_idx, start_s, dur_s = chunk_info
            temp_audio = media_path.parent / f"_stt_chunk_{c_idx:04d}_{uuid.uuid4().hex}.mp3"
            # Extract MP3 ONCE per chunk and reuse across all SttGate retries
            try:
                extract_audio_for_stt(
                    session.audio if session.audio.exists() else media_path,
                    temp_audio,
                    start_sec=start_s,
                    duration_sec=dur_s,
                )
                upload_target = temp_audio
            except Exception as exc:
                if len(chunks) == 1 and (not media_path.exists() or media_path.stat().st_size <= 40 * 1024 * 1024):
                    upload_target = media_path
                else:
                    raise RuntimeError(f"Không tách được âm thanh phân đoạn {c_idx + 1}: {exc}") from exc

            try:
                return session.run(chunk_info, lambda ch: _recognize_with_audio(ch, upload_target))
            finally:
                if temp_audio.exists():
                    try:
                        temp_audio.unlink()
                    except Exception:
                        pass

        def _fallback_whisper_chunk(chunk_info) -> Tuple[int, List[Utterance]]:
            from faster_whisper import WhisperModel

            c_idx, start_s, dur_s = chunk_info
            temp_audio = media_path.parent / f"_stt_whisper_{c_idx:04d}_{uuid.uuid4().hex}.mp3"
            try:
                extract_audio_for_stt(
                    session.audio if session.audio.exists() else media_path,
                    temp_audio,
                    start_sec=start_s,
                    duration_sec=dur_s,
                )
                model = WhisperModel(
                    os.getenv("CW_WHISPER_MODEL", "base"),
                    device="cpu",
                    compute_type="int8",
                )
                lang_code = (language or "zh-CN").split("-")[0]
                segs, _ = model.transcribe(str(temp_audio), language=lang_code, vad_filter=True)
                offset_ms = int(round(start_s * 1000))
                utts = [
                    Utterance(
                        text=(s.text or "").strip(),
                        start_time=int(round(s.start * 1000)) + offset_ms,
                        end_time=int(round(s.end * 1000)) + offset_ms,
                    )
                    for s in segs
                    if (s.text or "").strip()
                ]
                return c_idx, utts
            finally:
                if temp_audio.exists():
                    try:
                        temp_audio.unlink()
                    except Exception:
                        pass

        # Pre-load cached chunks first so Resume doesn't waste workers on already-saved segments
        chunk_results: Dict[int, List[Utterance]] = {}
        pending_chunks = deque()
        for ch in chunks:
            cached = session.load_cached_chunk(ch)
            if cached is not None:
                chunk_results[cached[0]] = cached[1]
                with session.lock:
                    session.report["cached"] = session.report.get("cached", 0) + 1
            else:
                pending_chunks.append(ch)
        done_cnt = len(chunk_results)

        def _raise_paused(exc: engine.SttRateLimitPaused) -> None:
            saved = len(chunk_results)
            total = len(chunks)
            failed_num = exc.chunk_index + 1
            msg = (
                f"CapCut đang giới hạn tách SRT ở đoạn {failed_num}/{total}. "
                f"Đã lưu an toàn {saved}/{total} đoạn — bấm Tiếp tục (1 luồng) để chạy nốt không cần làm lại từ đầu."
            )
            raise engine.SttRateLimitPaused(
                msg,
                chunk_index=exc.chunk_index,
                saved_chunks=saved,
                total_chunks=total,
                retry_after_sec=exc.retry_after_sec,
                resume_at_iso=exc.resume_at_iso,
            ) from exc

        if pending_chunks:
            if len(chunks) == 1:
                if progress_callback:
                    progress_callback(35, 100, "⚡ CapCut ASR đang nhận diện giọng nói và mốc thời gian...")
                try:
                    c_idx, utts = _process_chunk(pending_chunks.popleft())
                    chunk_results[c_idx] = utts
                    done_cnt += 1
                except engine.SttRateLimitPaused as exc:
                    if fallback_local_whisper:
                        try:
                            c_idx, utts = _fallback_whisper_chunk(chunks[0])
                            chunk_results[c_idx] = utts
                            done_cnt += 1
                            session.report["fallback_whisper"] = True
                        except Exception:
                            _raise_paused(exc)
                    else:
                        _raise_paused(exc)
                if progress_callback:
                    progress_callback(85, 100, f"✅ Đã nhận diện {len(chunk_results.get(0, []))} câu thoại...")
            else:
                # Lazy queue bounded dynamically by gate.active_limit (immediately drops 2 -> 1 on first 429)
                pool_max = max(1, min(2, session.workers))
                paused_exc: Optional[engine.SttRateLimitPaused] = None
                in_flight: Dict[Any, Tuple[int, float, float]] = {}
                failed_chunks: List[Tuple[int, float, float]] = []

                with ContextPool(max_workers=pool_max) as pool:
                    while pending_chunks or in_flight:
                        cancellation.check_cancelled()
                        while (
                            pending_chunks
                            and not gate.blocked
                            and paused_exc is None
                            and len(in_flight) < max(1, min(pool_max, gate.active_limit))
                        ):
                            ch = pending_chunks.popleft()
                            fut = pool.submit(_process_chunk, ch)
                            in_flight[fut] = ch

                        if not in_flight:
                            break

                        done_futs, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                        for fut in done_futs:
                            ch = in_flight.pop(fut)
                            try:
                                c_idx, utts = fut.result()
                                chunk_results[c_idx] = utts
                                done_cnt += 1
                                if progress_callback:
                                    pct = 15 + int(round((done_cnt / len(chunks)) * 75))
                                    mode_tag = "1 luồng" if gate.active_limit == 1 else f"{gate.active_limit} luồng"
                                    progress_callback(
                                        pct,
                                        100,
                                        f"⚡ Đã tách phụ đề {done_cnt}/{len(chunks)} phân đoạn ({mode_tag})...",
                                    )
                            except engine.SttRateLimitPaused as exc:
                                failed_chunks.append(ch)
                                if paused_exc is None:
                                    paused_exc = exc

                if paused_exc is not None:
                    remaining = failed_chunks + list(pending_chunks)
                    if fallback_local_whisper and remaining:
                        try:
                            for ch in remaining:
                                cancellation.check_cancelled()
                                c_idx, utts = _fallback_whisper_chunk(ch)
                                chunk_results[c_idx] = utts
                                done_cnt += 1
                                if progress_callback:
                                    pct = 15 + int(round((done_cnt / len(chunks)) * 75))
                                    progress_callback(pct, 100, f"🎙️ Whisper cục bộ {done_cnt}/{len(chunks)} phân đoạn...")
                            session.report["fallback_whisper"] = True
                        except Exception:
                            _raise_paused(paused_exc)
                    else:
                        _raise_paused(paused_exc)

        all_utterances: List[Utterance] = []
        if len(chunks) > 1:
            all_utterances, session.report["duplicates"] = engine.reconcile(
                [chunk_results[i] for i in sorted(chunk_results)]
            )
        else:
            for c_idx in sorted(chunk_results.keys()):
                all_utterances.extend(chunk_results[c_idx])

        if is_studio_v2 and not all_utterances:
            raise ValueError("Không tìm thấy thoại. Giữ nguyên phụ đề hiện tại.")
        if is_studio_v2 and studio and studio.get("ocr"):
            from backend.srt_refiner import refine_cues_with_hardsub_ocr

            copies = [replace(u) for u in all_utterances]
            refine_cues_with_hardsub_ocr(original or media_path, copies, max_workers=2)
            session.report["ocr"] = [
                {"ms": u.start_time, "reason": v.text}
                for u, v in zip(all_utterances, copies)
                if u.text != v.text
            ]
        session.inspect(all_utterances, total_dur_sec)

        if smart_merge and all_utterances:
            if progress_callback:
                progress_callback(90, 100, "🎯 Đang phân tích tone giọng (Pitch F0) & ngắt câu hội thoại...")
            all_utterances = smart_merge_utterances(all_utterances, audio_path=media_path)

        all_utterances = normalize_timestamps(all_utterances)
        final_sub = SubtitleResult(
            utterances=all_utterances,
            full_text=" ".join(u.text for u in all_utterances),
        )
        cues = []
        for idx, u in enumerate(all_utterances, 1):
            cues.append(
                {
                    "id": f"cue-{idx:05d}",
                    "index": idx,
                    "start_ms": int(u.start_time),
                    "end_ms": int(u.end_time),
                    "source_text": u.text.strip(),
                    "translated_text": (u.translation_text or "").strip(),
                    "speaker": "",
                    "voice_type": "BV074_streaming",
                    "tts_audio_url": None,
                    "tts_duration_ms": 0,
                    "tts_speed": 1.0,
                    "volume": 1.0,
                }
            )
        session.report["mode"] = "audio"
        session.report["qa"] = build_qa_report(cues, total_dur_ms=total_dur_ms)
        return {
            "mode": "audio",
            "cues": cues,
            "srt_content": final_sub.to_srt(use_translation=False),
            "total": len(cues),
            "chunks_processed": len(chunks),
            "quality": session.report,
        }

    def generate_tts_file(
        self,
        text: str,
        voice_type: str,
        output_path: Path,
        target_slot_ms: Optional[int] = None,
        auto_speed_fit: bool = True,
        max_speed: float = 1.38,
        hard_limit_slot: bool = False,
        trim_silence: bool = True,
        raw_only: bool = False,
        allow_edge_fallback: bool = True,
    ) -> Dict[str, Any]:
        """
        Generate speech using K07VN/capcut-tts-api with silence trimming & optional time-stretch (`atempo`).
        When `raw_only=True`, outputs silence-trimmed 1.0x normalized audio so global pacing can apply
        single-pass speed fitting across the whole film.
        """
        clean_text = (text or "").strip()
        if auto_speed_fit and target_slot_ms and not raw_only:
            clean_text = condense_vietnamese_text_for_slot(clean_text, target_slot_ms)
        # Clean newlines and collapse multiple whitespace so TTS reads continuously without acoustic glitch
        clean_text = re.sub(r"\s+", " ", clean_text).strip()
        clean_text = sanitize_vietnamese_tts_text(clean_text)
        if not clean_text:
            raise ValueError("Nội dung lồng tiếng trống")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path = output_path.with_name(f"{output_path.stem}_raw.mp3")

        used_engine = "capcut-tts-api"
        resolved_voice, resolved_res_id = self._resolve_voice_cached(voice_type)
        thread_client = self._get_thread_client()
        from backend.capcut_tts_native import defer_requests, is_rate_limit_error, wait_ready
        capcut_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                wait_ready()
                tts_res = thread_client.generate_speech(
                    clean_text,
                    voice=resolved_voice,
                    resource_id=resolved_res_id,
                    timeout=90.0,
                )
                thread_client.download_tts_audio(tts_res, raw_path)
                capcut_err = None
                break
            except Exception as exc:
                capcut_err = exc
                if isinstance(exc, cancellation.TaskCancelled):
                    raise
                if is_rate_limit_error(exc):
                    defer_requests(exc, attempt)
                elif attempt < 2:
                    time.sleep(1.0 * (attempt + 1) * (attempt + 1))

        if capcut_err is not None:
            if not allow_edge_fallback:
                raise RuntimeError(f"CapCut TTS lỗi sau 3 lần thử: {capcut_err}") from capcut_err
            # Fallback to edge-tts only after 3 CapCut attempts fail
            used_engine = f"edge-tts-fallback ({capcut_err})"
            fallback_voice = (
                "vi-VN-NamMinhNeural"
                if any(k in (voice_type or "").lower() for k in ("male", "nam", "bv075", "bv560"))
                else "vi-VN-HoaiMyNeural"
            )
            self._run_edge_tts_fallback(clean_text, fallback_voice, raw_path)

        try:
            raw_duration_ms = get_media_duration_ms(raw_path) or 1000
            applied_speed = 1.0
            src_for_final = raw_path
            trimmed_tmp: Optional[Path] = None
            effective_trim_silence = trim_silence

            if (
                not raw_only
                and auto_speed_fit
                and target_slot_ms
                and target_slot_ms > 350
                and raw_duration_ms > target_slot_ms + 30
            ):
                eff_speech_ms = raw_duration_ms
                # Trim dead CapCut head/tail silence BEFORE computing speed ratio so we never over-speed
                if trim_silence:
                    cand_trim = output_path.with_name(f"{output_path.stem}_trim.wav")
                    try:
                        self._normalize_and_resample_audio(
                            in_path=raw_path,
                            out_path=cand_trim,
                            speed=1.0,
                            sample_rate=24000,
                            raw_duration_ms=raw_duration_ms,
                            trim_silence=True,
                            normalize=True,
                        )
                        if cand_trim.exists() and cand_trim.stat().st_size > 100:
                            trimmed_tmp = cand_trim
                            src_for_final = cand_trim
                            effective_trim_silence = False
                            eff_speech_ms = get_media_duration_ms(cand_trim) or raw_duration_ms
                    except Exception:
                        pass

                if eff_speech_ms > target_slot_ms + 30:
                    ratio = eff_speech_ms / float(target_slot_ms)
                    effective_max_speed = min(max(max_speed, 1.42), 1.55) if target_slot_ms <= 3000 else max(1.38, max_speed)
                    applied_speed = min(max(ratio, 1.02), effective_max_speed)

            self._normalize_and_resample_audio(
                in_path=src_for_final,
                out_path=output_path,
                speed=applied_speed,
                sample_rate=24000,
                raw_duration_ms=raw_duration_ms,
                trim_silence=effective_trim_silence,
                normalize=(trimmed_tmp is None),
            )
        finally:
            for p_tmp in (raw_path, trimmed_tmp):
                if p_tmp is not None and p_tmp.exists():
                    try:
                        p_tmp.unlink()
                    except Exception:
                        pass

        final_duration_ms = get_media_duration_ms(output_path) or int(raw_duration_ms / applied_speed)
        return {
            "audio_path": str(output_path),
            "raw_duration_ms": raw_duration_ms,
            "duration_ms": final_duration_ms,
            "applied_speed": round(applied_speed, 2),
            "engine": used_engine,
        }

    def process_multicue_artifact(
        self,
        artifact: Dict[str, Any],
        output_path: Path,
        *,
        target_slot_ms: Optional[int] = None,
        auto_speed_fit: bool = True,
        max_speed: float = 1.38,
        trim_silence: bool = True,
        raw_only: bool = True,
    ) -> Dict[str, Any]:
        """Download and normalize a single MP3 artifact returned by CapCut Multi-Cue SSML batch."""
        import requests

        url = artifact.get("speech_url") or artifact.get("audio_url") or artifact.get("url")
        if not url:
            raise RuntimeError("Artifact CapCut TTS không có URL tải xuống.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path = output_path.with_name(f"{output_path.stem}_raw.mp3")
        trimmed_tmp: Optional[Path] = None
        try:
            if artifact.get("mp3"):
                raw_path.write_bytes(artifact["mp3"])
                if not trim_silence and output_path.suffix.lower() == ".mp3" and (
                    raw_only or not auto_speed_fit or not target_slot_ms
                ):
                    duration = get_media_duration_ms(raw_path, require_mp3_24k=True)
                    if duration > 0:
                        raw_path.replace(output_path)
                        return dict(audio_path=str(output_path), raw_duration_ms=duration,
                                    duration_ms=duration, applied_speed=1.0, engine="sami")
            else:
                resp = requests.get(url, timeout=45.0, allow_redirects=True)
                resp.raise_for_status()
                if not resp.content:
                    raise RuntimeError("File MP3 tải từ CapCut trống.")
                raw_path.write_bytes(resp.content)
            raw_duration_ms = get_media_duration_ms(raw_path) or int(artifact.get("duration") or 1000)
            applied_speed = 1.0
            src_for_final = raw_path
            effective_trim_silence = trim_silence

            if (
                not raw_only
                and auto_speed_fit
                and target_slot_ms
                and target_slot_ms > 350
                and raw_duration_ms > target_slot_ms + 30
            ):
                eff_speech_ms = raw_duration_ms
                if trim_silence:
                    cand_trim = output_path.with_name(f"{output_path.stem}_trim.wav")
                    try:
                        self._normalize_and_resample_audio(
                            in_path=raw_path,
                            out_path=cand_trim,
                            speed=1.0,
                            sample_rate=24000,
                            raw_duration_ms=raw_duration_ms,
                            trim_silence=True,
                            normalize=True,
                        )
                        if cand_trim.exists() and cand_trim.stat().st_size > 100:
                            trimmed_tmp = cand_trim
                            src_for_final = cand_trim
                            effective_trim_silence = False
                            eff_speech_ms = get_media_duration_ms(cand_trim) or raw_duration_ms
                    except Exception:
                        pass
                if eff_speech_ms > target_slot_ms + 30:
                    ratio = eff_speech_ms / float(target_slot_ms)
                    effective_max_speed = min(max(max_speed, 1.42), 1.55) if target_slot_ms <= 3000 else max(1.38, max_speed)
                    applied_speed = min(max(ratio, 1.02), effective_max_speed)

            self._normalize_and_resample_audio(
                in_path=src_for_final,
                out_path=output_path,
                speed=applied_speed,
                sample_rate=24000,
                raw_duration_ms=raw_duration_ms,
                trim_silence=effective_trim_silence,
                normalize=(trimmed_tmp is None),
            )
            final_duration_ms = get_media_duration_ms(output_path) or int(raw_duration_ms / applied_speed)
            return {
                "audio_path": str(output_path),
                "raw_duration_ms": raw_duration_ms,
                "duration_ms": final_duration_ms,
                "applied_speed": round(applied_speed, 2),
                "engine": "sami" if artifact.get("mp3") else "capcut-tts-api",
            }
        finally:
            for p_tmp in (raw_path, trimmed_tmp):
                if p_tmp is not None and p_tmp.exists():
                    try:
                        p_tmp.unlink()
                    except Exception:
                        pass

    def preview_voice(self, voice_type: str, sample_text: Optional[str] = None) -> Path:
        text = sample_text or "Xin chào, đây là giọng thuyết minh phim Trung Quốc từ kho giọng CapCut."
        key = hashlib.md5(f"{voice_type}:{text}".encode("utf-8")).hexdigest()[:12]
        out_file = VOICE_PREVIEW_DIR / f"preview_{voice_type}_{key}.mp3"
        if out_file.exists() and out_file.stat().st_size > 500:
            return out_file
        self.generate_tts_file(text, voice_type, out_file, auto_speed_fit=False)
        return out_file

    @staticmethod
    def _build_atempo_chain(speed: float) -> List[str]:
        """Build valid FFmpeg atempo filter chain for any speed ratio while preserving pitch."""
        s = max(0.5, min(3.0, float(speed)))
        if abs(s - 1.0) <= 0.015:
            return []
        chain: List[str] = []
        while s > 2.0:
            chain.append("atempo=2.000")
            s /= 2.0
        while s < 0.5:
            chain.append("atempo=0.500")
            s /= 0.5
        if abs(s - 1.0) > 0.005:
            chain.append(f"atempo={s:.4f}")
        return chain

    @staticmethod
    def _normalize_and_resample_audio(
        in_path: Path,
        out_path: Path,
        speed: float = 1.0,
        sample_rate: int = 24000,
        target_i: float = -16.0,
        target_tp: float = -1.5,
        target_lra: float = 11.0,
        raw_duration_ms: int = 0,
        trim_silence: bool = True,
        normalize: bool = True,
        **kwargs: Any,
    ) -> None:
        """
        Trim dead head/tail silence, apply pitch-preserving time-stretch (`atempo`), optionally
        normalize audio loudness (EBU R128 loudnorm), and standardize sample rate in a single pass.
        Set `normalize=False` when stretching already-normalized audio to prevent double compression.
        """
        filters: List[str] = []
        if trim_silence:
            filters.append(
                "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.04,"
                "areverse,"
                "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.04,"
                "areverse"
            )
        filters.extend(CapCutService._build_atempo_chain(speed))

        if normalize:
            # Bảo vệ audio ngắn (< 3500ms) khỏi lỗi nuốt âm cuối của bộ đệm FFmpeg loudnorm
            if raw_duration_ms and raw_duration_ms < 3500:
                filters.append("volume=1.15,alimiter=limit=0.98")
            else:
                filters.append(f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}")
        elif filters:
            # Gentle peak protection after atempo without altering loudness
            filters.append("alimiter=limit=0.98")

        if out_path.suffix.lower() == ".wav":
            codec_args = ["-c:a", "pcm_s16le"]
        else:
            codec_args = ["-c:a", "libmp3lame", "-b:a", "160k"]

        cmd = [
            FFMPEG_EXE,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-y",
            "-i",
            str(in_path),
        ]
        if filters:
            cmd.extend(["-filter:a", ",".join(filters)])
        cmd.extend(
            [
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                *codec_args,
                "-vn",
                str(out_path),
            ]
        )
        res = cancellation.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            # Fallback without loudnorm if extreme audio length or edge case
            fb_filters = CapCutService._build_atempo_chain(speed)
            if normalize:
                fb_filters.append("volume=1.2")
            fb_cmd = [
                FFMPEG_EXE,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-threads",
                "1",
                "-y",
                "-i",
                str(in_path),
            ]
            if fb_filters:
                fb_cmd.extend(["-filter:a", ",".join(fb_filters)])
            fb_cmd.extend(
                [
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    "1",
                    *codec_args,
                    "-vn",
                    str(out_path),
                ]
            )
            cancellation.run(fb_cmd, capture_output=True, check=True, timeout=30)

    @staticmethod
    def _run_edge_tts_fallback(text: str, voice: str, out_path: Path, rate_percent: int = 0) -> None:
        import edge_tts

        rate_str = f"+{rate_percent}%" if rate_percent >= 0 else f"{rate_percent}%"

        async def _save():
            comm = edge_tts.Communicate(text, voice, rate=rate_str)
            await comm.save(str(out_path))

        asyncio.run(_save())
