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


def get_media_duration_ms(file_path: Path) -> int:
    """Measure media duration in milliseconds (instant Python wave header for .wav, FFmpeg fallback)."""
    try:
        if file_path.suffix.lower() == ".wav" and file_path.is_file():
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
    clean_voice: bool = True,
) -> Path:
    """Extract lightweight mono 16kHz MP3 with optional FFmpeg voice-band cleaning for accurate ASR."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    base_cmd = [FFMPEG_EXE, "-y"]
    if start_sec is not None and start_sec > 0:
        base_cmd.extend(["-ss", f"{start_sec:.2f}"])
    base_cmd.extend(["-i", str(video_path)])
    if duration_sec is not None and duration_sec > 0:
        base_cmd.extend(["-t", f"{duration_sec:.2f}"])
    tail = ["-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(out_mp3)]
    if clean_voice:
        af_cmd = base_cmd + ["-af", "highpass=f=100,lowpass=f=7600,afftdn=nf=-25,dynaudnorm=f=150:g=15"] + tail
        res = cancellation.run(af_cmd, capture_output=True, timeout=300)
        if res.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 0:
            return out_mp3
    cancellation.run(base_cmd + tail, capture_output=True, check=True, timeout=300)
    return out_mp3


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

    from backend.srt_refiner import (
        clean_and_normalize_utterances,
        extract_all_pitches_single_pass,
        split_long_utterances,
    )

    # Single-pass FFmpeg + NumPy F0 pitch estimation (works on 1-2+ hour movies in ~1s)
    pitch_cache = extract_all_pitches_single_pass(audio_path, utterances) if (audio_path and audio_path.exists()) else {}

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
    merged = split_long_utterances(merged, max_chars_zh=max(max_chars_zh + 2, 22), max_duration_ms=max_duration_ms)
    return clean_and_normalize_utterances(merged)


_ROMAN_VI_CONTEXT_RE = re.compile(
    r"(?:chương|phần|tập|hồi|cấp|đời|thế\s+kỷ|quyển|mục|điều|loại|nhóm|hạng|bậc|vua|hoàng\s+đế|giáo\s+hoàng|phim|mùa|season|part|chapter|vol\.?|volume)\s+$",
    re.IGNORECASE,
)
_STANDALONE_VI_RE = re.compile(r"(?<!\w)(Vi|VI)(?!\w)")


def sanitize_vietnamese_tts_text(text: str) -> str:
    """Prevent Vietnamese TTS engines (CapCut/Edge) from reading 'Vi' as Roman numeral VI ('sáu')."""
    if not text or ("Vi" not in text and "VI" not in text):
        return text

    def _replace(match: re.Match) -> str:
        if _ROMAN_VI_CONTEXT_RE.search(text[: match.start()]):
            return match.group(0)
        return "Vy"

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

    @staticmethod
    def _find_silence_split_point(
        media_path: Path,
        target_sec: float,
        total_dur_sec: float,
        window_sec: float = 15.0,
    ) -> float:
        """Find the midpoint of the nearest silence gap around target_sec so ASR never cuts mid-sentence."""
        win_start = max(0.0, target_sec - window_sec)
        win_dur = min(total_dur_sec - win_start, window_sec * 2.0)
        if win_dur < 2.0:
            return target_sec
        try:
            proc = cancellation.run(
                [
                    FFMPEG_EXE, "-nostdin", "-ss", f"{win_start:.2f}", "-t", f"{win_dur:.2f}",
                    "-i", str(media_path), "-vn",
                    "-af", "silencedetect=noise=-35dB:d=0.25",
                    "-f", "null", "-",
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            )
            stderr = proc.stderr or ""
            starts = [float(m) for m in re.findall(r"silence_start:\s*([\d.]+)", stderr)]
            ends = [float(m) for m in re.findall(r"silence_end:\s*([\d.]+)", stderr)]
            candidates = []
            for s_rel, e_rel in zip(starts, ends):
                mid = win_start + (s_rel + e_rel) / 2.0
                if 1.0 < mid < total_dur_sec - 1.0:
                    candidates.append((abs(mid - target_sec), mid))
            if candidates:
                candidates.sort(key=lambda x: x[0])
                return round(candidates[0][1], 3)
        except Exception:
            pass
        return target_sec

    def fast_transcribe_to_cues(
        self,
        media_path: Path,
        language: str = "zh-CN",
        smart_merge: bool = True,
        chunk_duration_sec: int = 600,
        progress_callback: Optional[Any] = None,
        episode_markers: Optional[List[Dict[str, Any]]] = None,
        clean_voice: bool = True,
        hybrid_ocr: bool = False,
        blur_region: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Upload audio to CapCut STT (same engine as CapCut Auto Captions) and return cues + .srt string.
        Automatically splits long videos at episode boundaries or silence gaps and caches completed chunks.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        total_dur_ms = get_media_duration_ms(media_path) or 10000
        total_dur_sec = total_dur_ms / 1000.0

        # Build smart chunk intervals (prefer episode boundaries or silence gaps near 10-min marks)
        chunks = []
        if total_dur_sec <= chunk_duration_sec + 60:
            chunks.append((0, 0.0, None))
        else:
            ep_bounds_sec = [
                float(m["end_ms"]) / 1000.0
                for m in (episode_markers or [])
                if m.get("end_ms") and 1.0 < float(m["end_ms"]) / 1000.0 < total_dur_sec - 1.0
            ]
            idx = 0
            cur_s = 0.0
            while cur_s < total_dur_sec - 0.5:
                remaining = total_dur_sec - cur_s
                if remaining <= chunk_duration_sec + 60:
                    chunks.append((idx, cur_s, remaining))
                    break
                target = cur_s + chunk_duration_sec
                snapped = None
                if ep_bounds_sec:
                    near_ep = [b for b in ep_bounds_sec if abs(b - target) <= 45.0 and b > cur_s + 30.0]
                    if near_ep:
                        snapped = min(near_ep, key=lambda b: abs(b - target))
                cut_s = snapped if snapped is not None else self._find_silence_split_point(
                    media_path, target, total_dur_sec, window_sec=15.0
                )
                if cut_s <= cur_s + 10.0:
                    cut_s = target
                chunks.append((idx, cur_s, cut_s - cur_s))
                cur_s = cut_s
                idx += 1

        cache_dir = media_path.parent / ".stt_cache"
        try:
            st = media_path.stat()
            media_sig = f"{st.st_size}_{int(st.st_mtime)}_{language}"
        except OSError:
            media_sig = f"{media_path.name}_{language}"

        if progress_callback:
            progress_callback(10, 100, f"⚡ Đang tách âm thanh & gửi lên CapCut ASR ({len(chunks)} phân đoạn)...")

        def _process_chunk(chunk_info):
            c_idx, start_s, dur_s = chunk_info
            cache_key = hashlib.md5(f"{media_sig}:{c_idx}:{start_s:.2f}:{dur_s}".encode("utf-8")).hexdigest()[:16]
            cache_file = cache_dir / f"chunk_{c_idx:04d}_{cache_key}.json"
            if cache_file.exists():
                try:
                    cached = json.loads(cache_file.read_text(encoding="utf-8"))
                    return c_idx, [
                        Utterance(
                            text=u["text"],
                            start_time=int(u["start_time"]),
                            end_time=int(u["end_time"]),
                            words=u.get("words") or [],
                            translation_text=u.get("translation_text") or "",
                        )
                        for u in cached
                    ]
                except Exception:
                    pass

            trash_temp = Path("F:/Trash/Temp")
            temp_audio = media_path.parent / f"_stt_chunk_{c_idx:04d}_{media_path.stem}.mp3"
            if trash_temp.exists() or Path("F:/Trash").exists():
                try:
                    trash_temp.mkdir(parents=True, exist_ok=True)
                    cand = trash_temp / f"_stt_chunk_{c_idx:04d}_{media_path.stem}_{int(time.time()*1000)}.mp3"
                    cand.touch()
                    cand.unlink(missing_ok=True)
                    temp_audio = cand
                except OSError:
                    pass
            try:
                extract_audio_for_stt(media_path, temp_audio, start_sec=start_s, duration_sec=dur_s, clean_voice=clean_voice)
                upload_target = temp_audio
            except Exception as exc:
                if len(chunks) == 1 and media_path.stat().st_size <= 40 * 1024 * 1024:
                    upload_target = media_path
                else:
                    raise RuntimeError(f"Không tách được âm thanh phân đoạn {c_idx + 1}: {exc}") from exc

            try:
                last_err: Optional[Exception] = None
                sub_result = None
                for attempt in range(3):
                    try:
                        local_client = CapCutClient(timeout=90.0)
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
                    except Exception as exc:
                        last_err = exc
                        if attempt < 2:
                            time.sleep(1.5 * (attempt + 1))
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
                            words=u.words,
                            translation_text=u.translation_text,
                        )
                    )
                if len(chunks) > 1:
                    try:
                        cache_dir.mkdir(parents=True, exist_ok=True)
                        cache_file.write_text(
                            json.dumps(
                                [
                                    {
                                        "text": u.text,
                                        "start_time": int(u.start_time),
                                        "end_time": int(u.end_time),
                                        "translation_text": u.translation_text or "",
                                    }
                                    for u in chunk_utts
                                ],
                                ensure_ascii=False,
                            ),
                            encoding="utf-8",
                        )
                    except Exception:
                        pass
                return c_idx, chunk_utts
            finally:
                if temp_audio.exists():
                    try:
                        temp_audio.unlink()
                    except Exception:
                        pass

        all_utterances: List[Utterance] = []
        if len(chunks) == 1:
            if progress_callback:
                progress_callback(35, 100, "⚡ CapCut ASR đang nhận diện giọng nói và mốc thời gian...")
            _, utts = _process_chunk(chunks[0])
            all_utterances.extend(utts)
            if progress_callback:
                progress_callback(85, 100, f"✅ Đã nhận diện {len(all_utterances)} câu thoại, đang quét tên nhân vật...")
        else:
            chunk_results = {}
            done_cnt = 0
            with ThreadPoolExecutor(max_workers=4) as pool:
                futs = {pool.submit(_process_chunk, ch): ch[0] for ch in chunks}
                for fut in as_completed(futs):
                    c_idx, utts = fut.result()
                    chunk_results[c_idx] = utts
                    done_cnt += 1
                    if progress_callback:
                        pct = 15 + int(round((done_cnt / len(chunks)) * 75))
                        progress_callback(
                            pct,
                            100,
                            f"⚡ Đã tách phụ đề {done_cnt}/{len(chunks)} phân đoạn (10 phút/đoạn)...",
                        )
            for c_idx in sorted(chunk_results.keys()):
                all_utterances.extend(chunk_results[c_idx])
            shutil.rmtree(cache_dir, ignore_errors=True)

        if smart_merge and all_utterances:
            if progress_callback:
                progress_callback(88, 100, "🎯 Đang phân tích tone giọng (Pitch F0), tách câu dài & chuẩn hóa mốc...")
            all_utterances = smart_merge_utterances(all_utterances, audio_path=media_path)

        ocr_refined_count = 0
        detected_hardsub: Dict[str, Any] = {}
        if hybrid_ocr and all_utterances:
            from backend.srt_refiner import refine_cues_with_hardsub_ocr
            if progress_callback:
                progress_callback(90, 100, "🔍 Đang đối chiếu Hardsub OCR để chốt tên riêng & thuật ngữ...")
            ocr_refined_count = refine_cues_with_hardsub_ocr(
                media_path,
                all_utterances,
                blur_region=blur_region,
                progress_callback=progress_callback,
                detected_out=detected_hardsub,
            )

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
                    "end_ms": max(int(u.start_time) + 400, int(u.end_time)),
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
        return {
            "cues": cues,
            "srt_content": final_sub.to_srt(use_translation=False),
            "total": len(cues),
            "chunks_processed": len(chunks),
            "ocr_refined_count": ocr_refined_count,
            "detected_hardsub": detected_hardsub if detected_hardsub.get("detected") else None,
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
        capcut_err: Optional[Exception] = None
        for attempt in range(3):
            try:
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
                if attempt < 2:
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

            if (
                not raw_only
                and auto_speed_fit
                and target_slot_ms
                and target_slot_ms > 350
                and raw_duration_ms > target_slot_ms + 30
            ):
                ratio = raw_duration_ms / float(target_slot_ms)
                effective_max_speed = 1.65 if target_slot_ms <= 3000 else max(1.40, max_speed)
                applied_speed = min(max(ratio, 1.02), effective_max_speed)

            self._normalize_and_resample_audio(
                in_path=raw_path,
                out_path=output_path,
                speed=applied_speed,
                sample_rate=24000,
                raw_duration_ms=raw_duration_ms,
                trim_silence=trim_silence,
            )
        finally:
            try:
                if raw_path.exists():
                    raw_path.unlink()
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

    def preview_voice(self, voice_type: str, sample_text: Optional[str] = None) -> Path:
        text = sample_text or "Xin chào, đây là giọng thuyết minh phim Trung Quốc từ kho giọng CapCut."
        key = hashlib.md5(f"{voice_type}:{text}".encode("utf-8")).hexdigest()[:12]
        out_file = VOICE_PREVIEW_DIR / f"preview_{voice_type}_{key}.mp3"
        if out_file.exists() and out_file.stat().st_size > 500:
            return out_file
        self.generate_tts_file(text, voice_type, out_file, auto_speed_fit=False)
        return out_file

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
        **kwargs: Any,
    ) -> None:
        """
        Trim dead head/tail silence, apply time-stretch (`atempo`), normalize audio loudness
        (EBU R128 loudnorm), and standardize sample rate in a single FFmpeg pass.
        """
        filters = []
        if trim_silence:
            filters.append(
                "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.04,"
                "areverse,"
                "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.04,"
                "areverse"
            )
        if abs(speed - 1.0) > 0.01:
            s = max(0.5, min(2.0, float(speed)))
            filters.append(f"atempo={s:.3f}")

        # Bảo vệ audio ngắn (< 3500ms) khỏi lỗi nuốt âm cuối của bộ đệm FFmpeg loudnorm
        if raw_duration_ms and raw_duration_ms < 3500:
            filters.append("volume=1.15,alimiter=limit=0.98")
        else:
            filters.append(f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}")

        if out_path.suffix.lower() == ".wav":
            codec_args = ["-c:a", "pcm_s16le"]
        else:
            codec_args = ["-c:a", "libmp3lame", "-b:a", "160k"]

        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i",
            str(in_path),
            "-filter:a",
            ",".join(filters),
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            *codec_args,
            "-vn",
            str(out_path),
        ]
        res = cancellation.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            # Fallback without loudnorm if extreme audio length or edge case
            fb_filters = []
            if abs(speed - 1.0) > 0.01:
                s = max(0.5, min(2.0, float(speed)))
                fb_filters.append(f"atempo={s:.3f}")
            fb_filters.append("volume=1.2")
            fb_cmd = [
                FFMPEG_EXE,
                "-y",
                "-i",
                str(in_path),
                "-filter:a",
                ",".join(fb_filters),
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "160k",
                "-vn",
                str(out_path),
            ]
            cancellation.run(fb_cmd, capture_output=True, check=True, timeout=30)

    @staticmethod
    def _run_edge_tts_fallback(text: str, voice: str, out_path: Path, rate_percent: int = 0) -> None:
        import edge_tts

        rate_str = f"+{rate_percent}%" if rate_percent >= 0 else f"{rate_percent}%"

        async def _save():
            comm = edge_tts.Communicate(text, voice, rate=rate_str)
            await comm.save(str(out_path))

        asyncio.run(_save())
