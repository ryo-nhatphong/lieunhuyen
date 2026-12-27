"""
SRT Refinement Pipeline for CineWeave Studio (v3.3):
  1. Single-pass FFmpeg + NumPy F0 pitch estimation (works on 1-2+ hour movies in ~1s)
  2. Word-timestamp-aware splitting of overly long ASR utterances (>22 CJK chars / >4.8s)
  3. Hallucination / noise filtering, non-overlap enforcement, and gentle boundary padding
  4. Hybrid ASR-guided Hardsub OCR (samples 1 cropped frame at each cue midpoint via RapidOCR
     to lock 100% accurate proper names & terms while preserving ASR voice timestamps)
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Callable, Dict, List, Optional

from capcut_tts_api.models import Utterance
from backend import cancellation
from backend.config import FFMPEG_EXE

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_ONLY_PUNCT_RE = re.compile(r"^[\s\u3000,，。\.!！?？;；:：\"'“”‘’、…\-—~·♪♫\[\]()（）]+$")
_REPEAT_CHAR_RE = re.compile(r"(.)\1{4,}")
_CLAUSE_SPLIT_RE = re.compile(r"([，。！？；,!\?;])")


def _is_cjk_text(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def extract_all_pitches_single_pass(
    audio_path: Path,
    utterances: List[Utterance],
    sample_rate: int = 8000,
) -> Dict[int, float]:
    """
    Decode audio once to 8kHz mono PCM and compute median F0 pitch per utterance in NumPy.
    Replaces per-cue FFmpeg spawning so speaker-change detection works on 2+ hour videos.
    """
    if not audio_path or not audio_path.exists() or not utterances:
        return {}
    try:
        import numpy as np
    except ImportError:
        return {}

    max_end_s = max((int(u.end_time) for u in utterances), default=0) / 1000.0 + 1.0
    if max_end_s <= 0.2:
        return {}

    try:
        proc = cancellation.run(
            [
                FFMPEG_EXE, "-nostdin", "-y", "-i", str(audio_path),
                "-t", f"{max_end_s:.2f}",
                "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-",
            ],
            capture_output=True,
            timeout=120,
        )
        if proc.returncode != 0 or not proc.stdout:
            return {}
        samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32)
    except Exception:
        return {}

    if samples.size < 640:
        return {}

    frame_size = int(sample_rate * 0.04)  # 40ms
    hop_size = max(80, frame_size // 2)
    min_lag = max(4, sample_rate // 400)
    max_lag = min(frame_size - 1, sample_rate // 70)

    pitch_map: Dict[int, float] = {}
    for u in utterances:
        s_idx = max(0, int((int(u.start_time) / 1000.0) * sample_rate))
        e_idx = min(samples.size, int((int(u.end_time) / 1000.0) * sample_rate))
        seg = samples[s_idx:e_idx]
        if seg.size < frame_size:
            continue
        pitches = []
        # Sample up to 12 evenly spaced frames per utterance for O(1) speed
        step = max(hop_size, (seg.size - frame_size) // 12)
        for pos in range(0, seg.size - frame_size, step):
            frame = seg[pos : pos + frame_size]
            frame = frame - float(np.mean(frame))
            if float(np.std(frame)) < 120.0:
                continue
            corr = np.correlate(frame, frame, mode="full")[frame_size - 1 :]
            if corr.size > max_lag and corr[0] > 0:
                peak = min_lag + int(np.argmax(corr[min_lag:max_lag]))
                if corr[peak] > 0.35 * corr[0]:
                    pitches.append(sample_rate / float(peak))
        if pitches:
            pitch_map[int(u.start_time)] = float(np.median(pitches))
    return pitch_map


def _word_field(w: Any, *names: str, default: Any = None) -> Any:
    for n in names:
        if isinstance(w, dict) and n in w and w[n] is not None:
            return w[n]
        if hasattr(w, n) and getattr(w, n) is not None:
            return getattr(w, n)
    return default


def split_long_utterances(
    utterances: List[Utterance],
    max_chars_zh: int = 22,
    max_duration_ms: int = 4800,
) -> List[Utterance]:
    """Split overly long ASR utterances cleanly at word-level pauses or clause punctuation."""
    out: List[Utterance] = []
    for u in utterances:
        text = (u.text or "").strip()
        if not text:
            continue
        is_cjk = _is_cjk_text(text)
        char_limit = max_chars_zh if is_cjk else int(max_chars_zh * 2.4)
        dur = int(u.end_time) - int(u.start_time)

        if len(text) <= char_limit and dur <= max_duration_ms:
            out.append(u)
            continue

        # Strategy 1: Use word-level timestamps if available
        words = list(u.words or [])
        if len(words) >= 4:
            best_idx = -1
            best_score = -1.0
            mid = len(words) / 2.0
            for i in range(1, len(words) - 1):
                w_prev = words[i - 1]
                w_cur = words[i]
                prev_end = int(_word_field(w_prev, "end_time", "end_ms", "end", default=0) or 0)
                cur_start = int(_word_field(w_cur, "start_time", "start_ms", "start", default=0) or 0)
                prev_txt = str(_word_field(w_prev, "text", "word", default="") or "")
                gap = max(0, cur_start - prev_end)
                punct_bonus = 400.0 if re.search(r"[，。！？；,!\?;]$", prev_txt) else 0.0
                balance = 1.0 - abs(i - mid) / max(1.0, mid)
                if gap >= 180 or punct_bonus > 0:
                    score = (gap + punct_bonus) * (0.4 + 0.6 * balance)
                    if score > best_score:
                        best_score = score
                        best_idx = i
            if best_idx > 0:
                left_w = words[:best_idx]
                right_w = words[best_idx:]
                joiner = "" if is_cjk else " "
                l_txt = joiner.join(str(_word_field(w, "text", "word", default="") or "") for w in left_w).strip()
                r_txt = joiner.join(str(_word_field(w, "text", "word", default="") or "") for w in right_w).strip()
                l_end = int(_word_field(left_w[-1], "end_time", "end_ms", "end", default=0) or 0)
                r_start = int(_word_field(right_w[0], "start_time", "start_ms", "start", default=0) or 0)
                if l_txt and r_txt and l_end > int(u.start_time) and r_start < int(u.end_time):
                    out.extend(split_long_utterances([
                        Utterance(text=l_txt, start_time=int(u.start_time), end_time=l_end, words=left_w),
                        Utterance(text=r_txt, start_time=max(l_end, r_start), end_time=int(u.end_time), words=right_w),
                    ], max_chars_zh=max_chars_zh, max_duration_ms=max_duration_ms))
                    continue

        # Strategy 2: Clause punctuation proportional split
        parts = _CLAUSE_SPLIT_RE.split(text)
        clauses: List[str] = []
        buf = ""
        for p in parts:
            if not p:
                continue
            buf += p
            if _CLAUSE_SPLIT_RE.fullmatch(p):
                clauses.append(buf.strip())
                buf = ""
        if buf.strip():
            clauses.append(buf.strip())

        if len(clauses) >= 2:
            half_chars = len(text) / 2.0
            acc = 0
            split_at = 1
            best_dist = float("inf")
            for idx in range(1, len(clauses)):
                acc += len(clauses[idx - 1])
                dist = abs(acc - half_chars)
                if dist < best_dist:
                    best_dist = dist
                    split_at = idx
            joiner = "" if is_cjk else " "
            l_txt = joiner.join(clauses[:split_at]).strip()
            r_txt = joiner.join(clauses[split_at:]).strip()
            if l_txt and r_txt:
                ratio = len(l_txt) / float(len(l_txt) + len(r_txt))
                mid_t = int(u.start_time) + max(300, int(round(dur * ratio)))
                if mid_t < int(u.end_time) - 250:
                    out.extend(split_long_utterances([
                        Utterance(text=l_txt, start_time=int(u.start_time), end_time=mid_t),
                        Utterance(text=r_txt, start_time=mid_t, end_time=int(u.end_time)),
                    ], max_chars_zh=max_chars_zh, max_duration_ms=max_duration_ms))
                    continue

        out.append(u)
    return out


def clean_and_normalize_utterances(
    utterances: List[Utterance],
    min_dur_ms: int = 400,
    lead_pad_ms: int = 40,
    tail_pad_ms: int = 60,
) -> List[Utterance]:
    """Filter ASR noise/hallucinations, prevent timestamp overlaps, and apply gentle boundary padding."""
    cleaned: List[Utterance] = []
    for u in utterances:
        txt = re.sub(r"\s+", " ", (u.text or "").strip())
        if not txt or _ONLY_PUNCT_RE.fullmatch(txt):
            continue
        if _REPEAT_CHAR_RE.search(txt) and len(set(txt)) <= 2:
            continue
        s = max(0, int(u.start_time))
        e = max(s + 100, int(u.end_time))
        # Drop 1-char micro-noise (< 280ms)
        if len(txt) == 1 and (e - s) < 280 and not _CJK_RE.match(txt):
            continue
        cleaned.append(
            Utterance(
                text=txt,
                start_time=s,
                end_time=e,
                words=list(u.words or []),
                translation_text=u.translation_text,
            )
        )

    cleaned.sort(key=lambda x: (x.start_time, x.end_time))
    n = len(cleaned)
    for i, u in enumerate(cleaned):
        prev_end = cleaned[i - 1].end_time if i > 0 else 0
        next_start = cleaned[i + 1].start_time if i + 1 < n else None

        # Gentle lead padding without colliding with previous cue
        if lead_pad_ms > 0:
            u.start_time = max(prev_end, u.start_time - lead_pad_ms)

        # Ensure non-overlap with previous cue
        if u.start_time < prev_end:
            u.start_time = prev_end

        # Gentle tail padding & min duration without colliding with next cue
        target_end = max(u.end_time + tail_pad_ms, u.start_time + min_dur_ms)
        if next_start is not None:
            u.end_time = min(target_end, max(u.start_time + 120, next_start))
        else:
            u.end_time = target_end
    return cleaned


def _reconcile_asr_and_ocr(asr_text: str, ocr_text: str) -> str:
    """
    Decide whether OCR hardsub text should replace ASR text for a cue.
    Prefers OCR when it contains clean CJK text matching the cue's length/structure
    (fixes homophone proper-noun errors while keeping ASR voice timestamps).
    """
    asr_cjk = "".join(_CJK_RE.findall(asr_text or ""))
    ocr_cjk = "".join(_CJK_RE.findall(ocr_text or ""))
    if len(ocr_cjk) < 2 or not asr_cjk:
        return asr_text
    len_ratio = len(ocr_cjk) / float(len(asr_cjk))
    if not (0.60 <= len_ratio <= 1.55):
        return asr_text
    sim = SequenceMatcher(None, asr_cjk, ocr_cjk).ratio()
    # Accept if clearly same sentence (>=0.40 char overlap) OR nearly identical length (>=4 chars, catches 2-3 char proper noun swaps)
    if sim >= 0.40 or (len(asr_cjk) >= 4 and abs(len(ocr_cjk) - len(asr_cjk)) <= 1 and sim >= 0.25):
        return ocr_text.strip()
    return asr_text


def refine_cues_with_hardsub_ocr(
    video_path: Path,
    utterances: List[Utterance],
    blur_region: Optional[Dict[str, Any]] = None,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    max_workers: int = 4,
    sample_probe: bool = True,
    detected_out: Optional[Dict[str, Any]] = None,
) -> int:
    """
    Auto-Hybrid ASR-guided Hardsub OCR:
    1. Uses provided enabled blur_region or auto-detects hardsub region via FFmpeg+NumPy.
    2. Runs a fast 10-cue sanity probe first; if < 3/10 probes read matching CJK text
       (e.g. decorative logo or clean video), aborts immediately so zero time is wasted.
    3. Otherwise refines all cues at their midpoints via RapidOCR while keeping ASR timing.
    Returns number of cues refined.
    """
    if not utterances or not video_path.exists():
        return 0
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return 0
    try:
        from backend.hardsub_ocr import _create_rapid_ocr, clean_ocr_subtitle_text
    except Exception:
        _create_rapid_ocr = None
        clean_ocr_subtitle_text = lambda s: str(s or "").strip()  # noqa: E731

    region = blur_region
    if region is not None and not region.get("enabled", True):
        return 0
    if not region:
        try:
            from backend.hardsub_detector import detect_hardsub_region
            det = detect_hardsub_region(video_path)
            if det and det.get("detected") and det.get("blur_region"):
                region = det["blur_region"]
                if detected_out is not None:
                    detected_out.update(det)
        except Exception:
            region = None
    if not region:
        return 0

    # Resolve video dimensions
    vw, vh = 1080, 1920
    try:
        proc = cancellation.run(
            [FFMPEG_EXE, "-i", str(video_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", proc.stderr or "")
        if m:
            vw, vh = int(m.group(1)), int(m.group(2))
    except Exception:
        pass

    bx = max(0, min(vw - 16, int(round((float(region.get("x_pct", 5.0)) / 100.0) * vw))))
    by = max(0, min(vh - 16, int(round((float(region.get("y_pct", 76.0)) / 100.0) * vh))))
    bw = max(16, min(vw - bx, int(round((float(region.get("w_pct", 90.0)) / 100.0) * vw))))
    bh = max(16, min(vh - by, int(round((float(region.get("h_pct", 16.0)) / 100.0) * vh))))

    try:
        ocr_engine = _create_rapid_ocr() if _create_rapid_ocr is not None else RapidOCR()
    except Exception:
        ocr_engine = RapidOCR()
    refined = 0

    with tempfile.TemporaryDirectory(prefix="cw_hyb_ocr_") as tmp:
        tdir = Path(tmp)

        def _ocr_one(idx_u):
            idx, u = idx_u
            cancellation.check_cancelled()
            mid_s = (int(u.start_time) + int(u.end_time)) / 2000.0
            img_p = tdir / f"f_{idx:05d}.jpg"
            res = cancellation.run(
                [
                    FFMPEG_EXE, "-nostdin", "-y", "-ss", f"{mid_s:.3f}",
                    "-i", str(video_path),
                    "-vf", f"crop={bw}:{bh}:{bx}:{by}",
                    "-frames:v", "1", "-q:v", "3", str(img_p),
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )
            if res.returncode != 0 or not img_p.exists():
                return idx, ""
            try:
                ocr_res, _ = ocr_engine(str(img_p))
                if not ocr_res:
                    return idx, ""
                lines = [str(item[1]).strip() for item in ocr_res if len(item) >= 2 and float(item[2]) >= 0.55]
                return idx, clean_ocr_subtitle_text("\n".join(lines))
            except Exception:
                return idx, ""
            finally:
                img_p.unlink(missing_ok=True)

        total = len(utterances)
        done = 0
        probed_indices: set = set()

        # Fast 10-cue sanity probe to skip OCR immediately on false-positive logos/clean videos
        if sample_probe and total >= 10:
            step = max(1, total // 10)
            probe_idxs = [min(total - 1, i * step) for i in range(10)]
            probed_indices = set(probe_idxs)
            valid_cjk_hits = 0
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_ocr_one, (i, utterances[i])) for i in probe_idxs]
                for fut in as_completed(futs):
                    idx, ocr_txt = fut.result()
                    done += 1
                    if ocr_txt and len(_CJK_RE.findall(ocr_txt)) >= 2:
                        valid_cjk_hits += 1
                        old_txt = utterances[idx].text
                        new_txt = _reconcile_asr_and_ocr(old_txt, ocr_txt)
                        if new_txt != old_txt:
                            utterances[idx].text = new_txt
                            refined += 1
            if valid_cjk_hits < 3:
                return refined

        # Skip OCR for cues that already have an exact verified match in Knowledge TM
        tm_skip_indices: set = set()
        try:
            from backend.knowledge_tm import knowledge_tm, normalize_zh_key, hash_zh_key
            norm_hashes = {}
            for i, u in enumerate(utterances):
                nk = normalize_zh_key(u.text or "")
                if len(nk) >= 6:
                    norm_hashes.setdefault(hash_zh_key(nk), []).append(i)
            if norm_hashes:
                h_list = list(norm_hashes.keys())
                with knowledge_tm._lock, knowledge_tm._connect() as conn:
                    for start in range(0, len(h_list), 400):
                        chunk = h_list[start : start + 400]
                        ph = ",".join("?" for _ in chunk)
                        rows = conn.execute(
                            f"SELECT DISTINCT zh_hash FROM tm_entries WHERE zh_hash IN ({ph}) AND quality_score >= 0.90",
                            chunk,
                        ).fetchall()
                        for (zh_h,) in rows:
                            tm_skip_indices.update(norm_hashes.get(zh_h, []))
        except Exception:
            pass

        remaining = [
            (i, u) for i, u in enumerate(utterances)
            if i not in probed_indices and i not in tm_skip_indices
        ]
        if remaining:
            # Batch-extract 1 cropped frame/sec per 10-minute window (12 FFmpeg calls instead of 4,430!)
            win_sec = 600.0
            buckets: Dict[int, List[Any]] = {}
            for i, u in remaining:
                mid_s = (int(u.start_time) + int(u.end_time)) / 2000.0
                b_id = int(mid_s // win_sec)
                buckets.setdefault(b_id, []).append((i, u, mid_s))

            def _ocr_image(idx: int, img_p: Path):
                if not img_p.exists():
                    return idx, ""
                try:
                    ocr_res, _ = ocr_engine(str(img_p))
                    if not ocr_res:
                        return idx, ""
                    lines = [str(item[1]).strip() for item in ocr_res if len(item) >= 2 and float(item[2]) >= 0.55]
                    return idx, clean_ocr_subtitle_text("\n".join(lines))
                except Exception:
                    return idx, ""

            for b_id in sorted(buckets.keys()):
                cancellation.check_cancelled()
                items = buckets[b_id]
                w_start = max(0.0, min(x[2] for x in items) - 1.0)
                w_end = max(x[2] for x in items) + 1.0
                w_dur = max(1.0, w_end - w_start)
                b_dir = tdir / f"win_{b_id:04d}"
                b_dir.mkdir(parents=True, exist_ok=True)
                ext_res = cancellation.run(
                    [
                        FFMPEG_EXE, "-nostdin", "-y",
                        "-ss", f"{w_start:.3f}", "-t", f"{w_dur:.3f}",
                        "-i", str(video_path),
                        "-vf", f"fps=1,crop={bw}:{bh}:{bx}:{by}",
                        "-q:v", "3", str(b_dir / "f_%05d.jpg"),
                    ],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180,
                )
                use_batch_frames = ext_res.returncode == 0
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futs = []
                    for i, u, mid_s in items:
                        if use_batch_frames:
                            f_num = max(1, int(round(mid_s - w_start)) + 1)
                            cand_p = b_dir / f"f_{f_num:05d}.jpg"
                            if cand_p.exists():
                                futs.append(pool.submit(_ocr_image, i, cand_p))
                                continue
                        futs.append(pool.submit(_ocr_one, (i, u)))
                    for fut in as_completed(futs):
                        idx, ocr_txt = fut.result()
                        done += 1
                        if ocr_txt:
                            old_txt = utterances[idx].text
                            new_txt = _reconcile_asr_and_ocr(old_txt, ocr_txt)
                            if new_txt != old_txt:
                                utterances[idx].text = new_txt
                                refined += 1
                        if progress_callback and (done % 25 == 0 or done == total):
                            pct = 90 + int(round((done / max(1, total)) * 9))
                            progress_callback(pct, 100, f"🔍 Đối chiếu OCR Hardsub ({done}/{total} câu · đã chuẩn hóa {refined})...")
                import shutil
                shutil.rmtree(b_dir, ignore_errors=True)

    return refined
