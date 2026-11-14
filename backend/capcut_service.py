import asyncio
import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.config import FFMPEG_EXE, VOICE_PREVIEW_DIR
from capcut_tts_api import CapCutClient
from capcut_tts_api.models import SubtitleResult, Utterance


def get_media_duration_ms(file_path: Path) -> int:
    """Measure media duration in milliseconds using FFmpeg."""
    try:
        proc = subprocess.run(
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
        proc = subprocess.run(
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
    subprocess.run(cmd, capture_output=True, check=True, timeout=300)
    return out_mp3


def smart_merge_utterances(
    utterances: List[Utterance],
    max_gap_ms: int = 380,
    max_duration_ms: int = 5500,
    max_chars_zh: int = 24,
) -> List[Utterance]:
    """
    Merge fragmented CapCut ASR word/phrase chunks into natural film dialogue sentences
    while preserving accurate start/end timestamps.
    """
    if not utterances:
        return []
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
        # Check if mostly CJK characters
        is_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in (prev.text + text))
        joiner = "" if is_cjk else " "
        combined_text = f"{prev.text}{joiner}{text}"
        char_limit = max_chars_zh if is_cjk else max_chars_zh * 2

        if (
            gap <= max_gap_ms
            and combined_dur <= max_duration_ms
            and len(combined_text) <= char_limit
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


class CapCutService:
    """Service layer wrapping K07VN/capcut-tts-api for Voice Bank, TTS, and fast CapCut STT."""

    def __init__(self) -> None:
        self.client = CapCutClient(timeout=60.0)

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
            temp_audio = media_path.parent / f"_stt_chunk_{c_idx:04d}_{media_path.stem}.mp3"
            try:
                extract_audio_for_stt(media_path, temp_audio, start_sec=start_s, duration_sec=dur_s)
                upload_target = temp_audio
            except Exception:
                upload_target = media_path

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
            all_utterances = smart_merge_utterances(all_utterances)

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
        max_speed: float = 1.45,
    ) -> Dict[str, Any]:
        """
        Generate speech using K07VN/capcut-tts-api and optionally time-stretch (`atempo`)
        so Vietnamese narration fits cleanly inside the subtitle timeline slot.
        """
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("Nội dung lồng tiếng trống")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path = output_path.with_name(f"{output_path.stem}_raw.mp3")

        used_engine = "capcut-tts-api"
        try:
            tts_res = self.client.generate_speech(
                clean_text,
                voice=voice_type or "BV074_streaming",
                timeout=90.0,
            )
            self.client.download_tts_audio(tts_res, raw_path)
        except Exception as capcut_err:
            # Fallback to edge-tts only if CapCut endpoint rejects a rare/archived voice ID
            used_engine = f"edge-tts-fallback ({capcut_err})"
            fallback_voice = (
                "vi-VN-NamMinhNeural"
                if any(k in (voice_type or "").lower() for k in ("male", "nam", "bv075", "bv560"))
                else "vi-VN-HoaiMyNeural"
            )
            self._run_edge_tts_fallback(clean_text, fallback_voice, raw_path)

        raw_duration_ms = get_media_duration_ms(raw_path) or 1000
        applied_speed = 1.0

        if (
            auto_speed_fit
            and target_slot_ms
            and target_slot_ms > 350
            and raw_duration_ms > target_slot_ms + 80
        ):
            ratio = raw_duration_ms / float(target_slot_ms)
            applied_speed = min(max(ratio, 1.02), max_speed)
            self._apply_atempo(raw_path, output_path, applied_speed)
            try:
                raw_path.unlink()
            except Exception:
                pass
        else:
            if output_path.exists():
                output_path.unlink()
            raw_path.rename(output_path)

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
        subprocess.run(cmd, capture_output=True, check=True, timeout=30)

    @staticmethod
    def _run_edge_tts_fallback(text: str, voice: str, out_path: Path) -> None:
        import edge_tts

        async def _save():
            comm = edge_tts.Communicate(text, voice)
            await comm.save(str(out_path))

        asyncio.run(_save())
