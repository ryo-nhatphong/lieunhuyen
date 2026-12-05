import asyncio
import hashlib
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.config import FFMPEG_EXE, VOICE_PREVIEW_DIR
from capcut_tts_api import CapCutClient
from capcut_tts_api.models import SubtitleResult, Utterance
from backend import cancellation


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
    """Measure media duration in milliseconds using FFmpeg."""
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
) -> Path:
    """Extract lightweight mono 16kHz MP3 (or a specific time chunk for 60+ hour videos) for fast CapCut STT upload."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG_EXE, "-y"]
    if start_sec is not None and start_sec > 0:
        cmd.extend(["-ss", f"{start_sec:.2f}"])
    cmd.extend(["-i", str(video_path)])
    if duration_sec is not None and duration_sec > 0:
        cmd.extend(["-t", f"{duration_sec:.2f}"])
    cmd.extend(
        [
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "48k",
            str(out_mp3),
        ]
    )
    cancellation.run(cmd, capture_output=True, check=True, timeout=300)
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

    def fast_transcribe_to_cues(
        self,
        media_path: Path,
        language: str = "zh-CN",
        smart_merge: bool = True,
        chunk_duration_sec: int = 600,
        progress_callback: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Upload audio to CapCut STT (same engine as CapCut Auto Captions) and return cues + .srt string.
        Automatically chunks long videos (up to 60+ hours) into 10-minute segments processed in parallel!
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        total_dur_ms = get_media_duration_ms(media_path) or 10000
        total_dur_sec = total_dur_ms / 1000.0

        # Build chunk intervals (each 600s = 10 mins)
        chunks = []
        if total_dur_sec <= chunk_duration_sec + 60:
            chunks.append((0, 0.0, None))
        else:
            idx = 0
            cur_s = 0.0
            while cur_s < total_dur_sec:
                chunks.append((idx, cur_s, min(float(chunk_duration_sec), total_dur_sec - cur_s)))
                cur_s += chunk_duration_sec
                idx += 1

        if progress_callback:
            progress_callback(10, 100, f"⚡ Đang tách âm thanh & gửi lên CapCut ASR ({len(chunks)} phân đoạn)...")

        def _process_chunk(chunk_info):
            c_idx, start_s, dur_s = chunk_info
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
                extract_audio_for_stt(media_path, temp_audio, start_sec=start_s, duration_sec=dur_s)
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

        if smart_merge and all_utterances:
            if progress_callback:
                progress_callback(90, 100, "🎯 Đang phân tích tone giọng (Pitch F0) & ngắt câu hội thoại...")
            all_utterances = smart_merge_utterances(all_utterances, audio_path=media_path)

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
    ) -> Dict[str, Any]:
        """
        Generate speech using K07VN/capcut-tts-api and time-stretch (`atempo`)
        so Vietnamese narration fits cleanly inside the subtitle timeline slot without overlapping.
        """
        clean_text = (text or "").strip()
        if auto_speed_fit and target_slot_ms:
            clean_text = condense_vietnamese_text_for_slot(clean_text, target_slot_ms)
        # Clean newlines and collapse multiple whitespace so TTS reads continuously without acoustic glitch
        clean_text = re.sub(r"\s+", " ", clean_text).strip()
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
                    time.sleep(0.8 * (attempt + 1))

        if capcut_err is not None:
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
                auto_speed_fit
                and target_slot_ms
                and target_slot_ms > 350
                and raw_duration_ms > target_slot_ms + 30
            ):
                ratio = raw_duration_ms / float(target_slot_ms)
                # Khớp khung thông minh không mất chữ:
                # Cho phép tăng tốc tối đa 1.65x với atempo (bảo toàn cao độ F0, phát âm rõ từng chữ)
                # Nếu câu ngắn (<= 2500ms), giới hạn 1.60x để đọc vừa vặn slot
                effective_max_speed = 1.65 if target_slot_ms <= 3000 else max(1.40, max_speed)
                applied_speed = min(max(ratio, 1.02), effective_max_speed)

            # Normalize audio loudness (EBU R128 -16 LUFS) and lock sample rate to 24000 Hz.
            # NEVER amputate/cut off spoken sentences with atrim; preserve 100% full speech.
            self._normalize_and_resample_audio(
                in_path=raw_path,
                out_path=output_path,
                speed=applied_speed,
                sample_rate=24000,
                raw_duration_ms=raw_duration_ms,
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
        **kwargs: Any,
    ) -> None:
        """
        Normalize audio loudness (EBU R128 loudnorm) and standardize audio frequency/sample rate.
        Ensures uniform reading volume across all cues without erratic loudness peaks or dips.
        Preserves 100% full spoken sentences without truncation or cutting off words prematurely.
        """
        filters = []
        if abs(speed - 1.0) > 0.01:
            s = max(0.5, min(2.5, float(speed)))
            filters.append(f"atempo={s:.3f}")

        # Bảo vệ audio ngắn (< 3500ms) khỏi lỗi nuốt âm cuối của bộ đệm FFmpeg loudnorm
        if raw_duration_ms and raw_duration_ms < 3500:
            filters.append("volume=1.15,alimiter=limit=0.98")
        else:
            filters.append(f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}")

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
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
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
    def _apply_atempo(in_path: Path, out_path: Path, speed: float) -> None:
        # FFmpeg atempo supports 0.5 to 2.0
        s = max(0.5, min(2.0, float(speed)))
        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i",
            str(in_path),
            "-filter:a",
            f"atempo={s:.3f}",
            "-vn",
            str(out_path),
        ]
        cancellation.run(cmd, capture_output=True, check=True, timeout=30)

    @staticmethod
    def _run_edge_tts_fallback(text: str, voice: str, out_path: Path, rate_percent: int = 0) -> None:
        import edge_tts

        rate_str = f"+{rate_percent}%" if rate_percent >= 0 else f"{rate_percent}%"

        async def _save():
            comm = edge_tts.Communicate(text, voice, rate=rate_str)
            await comm.save(str(out_path))

        asyncio.run(_save())
