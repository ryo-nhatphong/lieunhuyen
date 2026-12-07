"""
CineWeave Studio — Pure FFmpeg + NumPy + Pillow Hardsub Region Detector (Phương án 1).
Zero extra dependencies, 100% offline, ~1-2s on CPU.
Detects the burned-in subtitle (hardsub) bounding box and computes aligned Blur + Subtitle coordinates.
"""

from __future__ import annotations

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import imageio_ffmpeg
import numpy as np


def _probe_video_info(video_path: Path) -> Tuple[int, int, int]:
    """Return (width, height, duration_ms) via FFmpeg stderr probe."""
    import re

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg_exe, "-hide_banner", "-i", str(video_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=15)
    stderr = proc.stderr or ""

    w, h = 1280, 720
    dur_ms = 0
    m_dim = re.search(r"Stream #.*Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
    if m_dim:
        w, h = int(m_dim.group(1)), int(m_dim.group(2))
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m_dur:
        hh, mm, ss = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
        dur_ms = int((hh * 3600 + mm * 60 + ss) * 1000)
    return w, h, dur_ms


def _extract_frame_gray(
    ffmpeg_exe: str,
    video_path: Path,
    ts_sec: float,
    target_w: int,
    target_h: int,
) -> Optional[np.ndarray]:
    """Fast keyframe-seek extraction of a single grayscale frame (target_h x target_w, float32)."""
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, ts_sec):.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={target_w}:{target_h}:flags=fast_bilinear",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=12)
        expected = target_w * target_h
        if proc.returncode != 0 or len(proc.stdout) < expected:
            return None
        arr = np.frombuffer(proc.stdout[:expected], dtype=np.uint8).reshape((target_h, target_w))
        return arr.astype(np.float32)
    except Exception:
        return None


def _select_sample_timestamps(
    duration_ms: int,
    cues: Optional[List[Dict[str, Any]]] = None,
    num_samples: int = 20,
) -> List[float]:
    """
    Pick representative timestamps where hardsubs are most likely visible.
    If SRT cues exist, sample midpoints of longer dialogue cues spread across the video.
    """
    dur_s = max(2.0, duration_ms / 1000.0)
    if cues and len(cues) >= 6:
        # Filter meaningful cues with decent duration & text length
        candidates = []
        for c in cues:
            st = float(c.get("start_ms") or 0)
            en = float(c.get("end_ms") or st)
            txt = str(c.get("source_text") or c.get("translated_text") or "").strip()
            if en > st + 450 and len(txt) >= 4:
                mid_s = ((st + en) / 2.0) / 1000.0
                if 0.05 * dur_s <= mid_s <= 0.95 * dur_s:
                    candidates.append((mid_s, len(txt)))
        if len(candidates) >= 6:
            # Divide timeline into num_samples buckets and pick the longest cue in each bucket
            candidates.sort(key=lambda x: x[0])
            bucket_size = max(1, len(candidates) // num_samples)
            picked: List[float] = []
            for i in range(0, len(candidates), bucket_size):
                chunk = candidates[i : i + bucket_size]
                best = max(chunk, key=lambda x: x[1])
                picked.append(best[0])
                if len(picked) >= num_samples:
                    break
            if len(picked) >= 6:
                return picked

    # Fallback: evenly spaced between 10% and 90% of video duration
    start_s = dur_s * 0.10
    end_s = dur_s * 0.90
    if num_samples <= 1:
        return [dur_s * 0.5]
    step = (end_s - start_s) / (num_samples - 1)
    return [start_s + i * step for i in range(num_samples)]


def _smooth_1d(arr: np.ndarray, k: int) -> np.ndarray:
    if k <= 1 or arr.size < k:
        return arr
    kernel = np.ones(k, dtype=np.float32) / float(k)
    return np.convolve(arr, kernel, mode="same")


def detect_hardsub_region(
    video_path: Path,
    duration_ms: int = 0,
    cues: Optional[List[Dict[str, Any]]] = None,
    num_samples: int = 20,
) -> Dict[str, Any]:
    """
    Detect hardsub bounding box using pure FFmpeg + NumPy Temporal Text-Stroke Heatmap.
    Returns dict with `detected`, `confidence`, `hardsub_box`, `blur_region`, `subtitle_pos`.
    """
    t0 = time.perf_counter()
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file video: {video_path}")

    orig_w, orig_h, probed_dur_ms = _probe_video_info(video_path)
    eff_dur_ms = duration_ms if duration_ms > 0 else probed_dur_ms
    if eff_dur_ms <= 0:
        eff_dur_ms = 60_000

    # Downscale to ~640px width (preserving aspect ratio, even height)
    target_w = 640
    target_h = max(160, int(round(orig_h * (target_w / max(1, orig_w)) / 2.0) * 2))
    is_portrait = target_h > target_w

    timestamps = _select_sample_timestamps(eff_dur_ms, cues=cues, num_samples=num_samples)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    frames: List[np.ndarray] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            pool.submit(_extract_frame_gray, ffmpeg_exe, video_path, ts, target_w, target_h)
            for ts in timestamps
        ]
        for f in futs:
            arr = f.result()
            if arr is not None:
                frames.append(arr)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    if len(frames) < 4:
        return {
            "detected": False,
            "confidence": 0.0,
            "frames_analyzed": len(frames),
            "elapsed_ms": elapsed_ms,
            "message": "Không đủ khung hình mẫu để nhận diện hardsub.",
        }

    stack = np.stack(frames, axis=0)  # (N, H, W)
    n_frames, H, W = stack.shape

    # ROI: lower half where hardsubs live
    roi_y0 = int(H * (0.50 if is_portrait else 0.56))
    roi_y1 = int(H * (0.96 if is_portrait else 0.985))
    roi = stack[:, roi_y0:roi_y1, :]  # (N, Hr, W)
    Hr = roi.shape[1]

    # 1. Text-stroke edge energy (dense horizontal & vertical contrast)
    gx = np.abs(roi[:, :, 1:] - roi[:, :, :-1])[:, :-1, :]
    gy = np.abs(roi[:, 1:, :] - roi[:, :-1, :])[:, :, :-1]
    grad = np.minimum(gx, 120.0) + 0.65 * np.minimum(gy, 120.0)
    stroke = (grad > 30.0).astype(np.float32)

    # 2. Temporal variation mask: kill static & semi-static watermarks/disclaimers/channel logos
    diffs = np.abs(roi[1:, :-1, :-1] - roi[:-1, :-1, :-1])
    change_ratio = np.mean(diffs > 14.0, axis=0)
    dynamic_mask = (change_ratio >= 0.28).astype(np.float32)

    weighted_stroke = stroke * dynamic_mask[None, :, :]

    # 3. Axis-Y profile in central 64% width (avoids corner logos & bottom-left/right disclaimers)
    x18 = int(W * 0.18)
    x82 = int(W * 0.82)
    row_per_frame = np.mean(weighted_stroke[:, :, x18:x82], axis=2)  # (N, Hr-1)
    # 60th percentile across frames keeps persistent subtitle band & suppresses scene clutter
    row_p60 = np.percentile(row_per_frame, 60, axis=0).astype(np.float32)
    row_smooth = _smooth_1d(row_p60, max(3, int(H * 0.012)))

    baseline = float(np.percentile(row_smooth, 25))
    y_sig = np.maximum(0.0, row_smooth - baseline)
    peak_idx = int(np.argmax(y_sig))
    peak_val = float(y_sig[peak_idx])

    # Confidence heuristic (calibrated on real Bilibili/Hongguo hardsub videos)
    confidence = round(min(1.0, peak_val / 0.14), 2)
    if peak_val < 0.032:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "detected": False,
            "confidence": confidence,
            "frames_analyzed": n_frames,
            "elapsed_ms": elapsed_ms,
            "message": "Không phát hiện vùng hardsub rõ ràng trong video (giữ nguyên mặc định).",
        }

    # Expand vertically around peak (threshold 25% of peak)
    thresh_y = peak_val * 0.25
    top_i = peak_idx
    while top_i > 0 and y_sig[top_i - 1] >= thresh_y:
        top_i -= 1
    bot_i = peak_idx
    while bot_i < len(y_sig) - 1 and y_sig[bot_i + 1] >= thresh_y:
        bot_i += 1

    # Check if there is a 2nd subtitle line right above or below within a small gap (<= 3.8% H)
    max_gap = max(4, int(H * 0.038))
    # Look above
    for g in range(1, max_gap + 1):
        cand = top_i - g
        if cand >= 0 and y_sig[cand] >= peak_val * 0.35:
            top_i = cand
            while top_i > 0 and y_sig[top_i - 1] >= thresh_y:
                top_i -= 1
            break
    # Look below
    for g in range(1, max_gap + 1):
        cand = bot_i + g
        if cand < len(y_sig) and y_sig[cand] >= peak_val * 0.35:
            bot_i = cand
            while bot_i < len(y_sig) - 1 and y_sig[bot_i + 1] >= thresh_y:
                bot_i += 1
            break

    # 4. Axis-X profile inside [top_i, bot_i] restricted to [10%..90%] (ignores corner watermarks/disclaimers)
    x_scan_l = int(W * 0.10)
    x_scan_r = int(W * 0.90)
    band = weighted_stroke[:, top_i : bot_i + 1, x_scan_l:x_scan_r]  # (N, band_h, W_scan)
    col_per_frame = np.mean(band, axis=1)  # (N, W_scan)
    col_p92 = np.percentile(col_per_frame, 92, axis=0).astype(np.float32)
    col_smooth = _smooth_1d(col_p92, max(9, int(W * 0.03)))
    col_base = float(np.percentile(col_smooth, 10))
    x_sig = np.maximum(0.0, col_smooth - col_base)
    x_peak = float(np.max(x_sig)) if x_sig.size else 0.0

    if x_peak > 0.015:
        active_x = np.where(x_sig >= x_peak * 0.24)[0]
        if active_x.size >= 10:
            left_x = x_scan_l + int(active_x[0])
            right_x = x_scan_l + int(active_x[-1])
        else:
            left_x, right_x = int(W * 0.15), int(W * 0.85)
    else:
        left_x, right_x = int(W * 0.15), int(W * 0.85)

    # Convert detected hardsub box to percentages of full frame
    box_x = round((left_x / W) * 100.0, 1)
    box_w = round(((right_x - left_x) / W) * 100.0, 1)
    box_y = round(((roi_y0 + top_i) / H) * 100.0, 1)
    box_h = round(((bot_i - top_i + 1) / H) * 100.0, 1)

    # Always enforce centered horizontal symmetry for movie hardsubs (prevents off-center drift from background edges)
    half_w = min(40.0, max(24.0, (box_w / 2.0)))
    box_x = round(50.0 - half_w, 1)
    box_w = round(half_w * 2.0, 1)

    # 5. Compute safe padded Blur Region, adaptive Sigma, & aligned Subtitle Typography
    pad_y = 1.5
    pad_x = 4.0
    min_blur_w = 82.0 if is_portrait else 68.0
    blur_w = round(max(min_blur_w, min(88.0, box_w + 2.0 * pad_x)), 1)
    blur_x = round(50.0 - blur_w / 2.0, 1)

    blur_y = round(max(0.0, box_y - pad_y), 1)
    blur_h = round(min(100.0 - blur_y, max(8.5, min(22.0, box_h + 2.0 * pad_y))), 1)
    # If hardsub sits very close to bottom edge (>96%), extend blur cleanly to bottom & lift slightly for 2-line VN sub
    if blur_y + blur_h >= 97.5:
        blur_h = round(min(100.0 - blur_y, max(blur_h, 100.0 - blur_y)), 1)
        if blur_h < 10.0:
            blur_y = round(max(0.0, 100.0 - 10.5), 1)
            blur_h = 10.5

    # Adaptive blur sigma based on original hardsub height
    sigma = max(16, min(34, int(round(box_h * 2.6))))

    # Measure background luminance of the hardsub band directly from in-memory ROI (0ms)
    bg_luma = float(np.mean(roi[:, top_i : bot_i + 1, x_scan_l:x_scan_r])) if roi.size else 100.0
    bg_opacity = 0.55 if bg_luma > 155.0 else 0.38

    # Optimal 2-line Vietnamese font size fitting cleanly inside blur_h
    raw_fs = (blur_h - 1.8) / 2.55
    font_size = round(
        max(2.8, min(4.0, raw_fs)) if is_portrait else max(3.6, min(5.2, raw_fs)),
        2,
    )
    stroke_width = round(max(2.0, min(3.6, font_size * 0.65)), 1)

    sub_pos_x = 50.0
    # Safe bottom area: <=88.5% for 9:16 portrait (TikTok/Shorts/Reels UI), <=91.5% for 16:9 landscape
    max_sub_y = 88.5 if is_portrait else 91.5
    sub_pos_y = round(min(max_sub_y, blur_y + blur_h / 2.0), 1)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "detected": True,
        "confidence": confidence,
        "frames_analyzed": n_frames,
        "elapsed_ms": elapsed_ms,
        "video_dimensions": {"width": orig_w, "height": orig_h},
        "hardsub_box": {
            "x_pct": box_x,
            "y_pct": box_y,
            "w_pct": box_w,
            "h_pct": box_h,
        },
        "blur_region": {
            "x_pct": blur_x,
            "y_pct": blur_y,
            "w_pct": blur_w,
            "h_pct": blur_h,
            "sigma": sigma,
        },
        "subtitle_pos": {
            "posX": sub_pos_x,
            "posY": sub_pos_y,
        },
        "subtitle_fit": {
            "fontSize": font_size,
            "strokeWidth": stroke_width,
            "bgOpacity": bg_opacity,
            "bgLuma": round(bg_luma, 1),
            "isPortrait": is_portrait,
        },
        "message": (
            f"Đã nhận diện Hardsub ({int(confidence * 100)}%, {elapsed_ms}ms): "
            f"Blur X={blur_x}% Y={blur_y}% W={blur_w}% H={blur_h}% (σ={sigma}) · "
            f"Phụ đề ({sub_pos_x}%, {sub_pos_y}%, cỡ {font_size}%)"
        ),
    }
