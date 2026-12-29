"""
CineWeave Studio — Offline Hardsub OCR Engine (v4.3.0).

Zero network calls, zero CapCut 429 rate-limit risk.
Pipeline:
  0. Auto-ROI via backend.hardsub_detector (or user manual ROI override).
  1. Parallel chunked FFmpeg grayscale rawvideo pipe (ROI-cropped only, 5 FPS).
  2. Morphological White/Black Top-Hat + Gx Stroke Change Detector (IoU >= 0.82 = same cue,
     >= 2 consecutive differing frames = confirmed boundary, best-contrast mid-frame selection).
  3. RapidVideOCR-inspired Concat-Batch OCR (batch_size=10, padding_img, auto-upscale < 24px,
     process_same_line with Y-centroid + poly IoU + nested-box filtering).
  4. Static logo/watermark filter (>40% persistence), confidence filter (<0.55),
     adjacent duplicate merge (similarity >= 0.90), per-chunk atomic checkpoint in .stt_ocr/<source_id>/.
  5. Shared post-processing (garbage filter <250ms / repeated chars / punctuation-only,
     strict non-overlapping timestamps) + QA report (long gaps, >25 chars/sec).
"""

from __future__ import annotations

import inspect
import json
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from backend import cancellation
from backend.config import FFMPEG_EXE
from backend.subtitle_engine import source_id as compute_source_id

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PUNCT_ONLY_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_REPEAT_CHAR_RE = re.compile(r"^(.)\1{3,}$")


class OcrDependencyMissing(RuntimeError):
    """Raised when rapidocr_onnxruntime or opencv-python is not installed."""


@dataclass
class SubtitleEvent:
    """A continuous temporal span where a single hardsub visual state is displayed."""

    start_ms: int
    end_ms: int
    best_frame: np.ndarray
    best_score: float = 0.0
    stroke_bbox: Optional[Tuple[int, int, int, int]] = None  # (x1, y1, x2, y2) in frame px
    frame_count: int = 1
    alt_frames: List[np.ndarray] = field(default_factory=list)


def _import_cv2():
    try:
        import cv2
        return cv2
    except ImportError as exc:
        raise OcrDependencyMissing(
            "Thiếu thư viện OpenCV (opencv-python). Cài đặt: pip install rapidocr-onnxruntime opencv-python"
        ) from exc


def _detect_ocr_gpu_provider() -> Optional[str]:
    """Return 'cuda' or 'dml' if onnxruntime exposes a usable GPU provider, else None."""
    try:
        import onnxruntime as ort
        providers = set(ort.get_available_providers() or [])
        if "CUDAExecutionProvider" in providers:
            return "cuda"
        if "DmlExecutionProvider" in providers:
            return "dml"
    except Exception:
        pass
    return None


def _create_rapid_ocr(intra_threads: Optional[int] = None, allow_gpu: bool = True):
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise OcrDependencyMissing(
            "Thiếu thư viện RapidOCR (rapidocr-onnxruntime). Cài đặt: pip install rapidocr-onnxruntime"
        ) from exc

    desired_kwargs: Dict[str, Any] = {
        "use_angle_cls": False,
        "use_cls": False,
        "det_limit_side_len": 1280,
        "det_db_box_thresh": 0.45,
        "det_db_unclip_ratio": 1.8,
    }
    if intra_threads is not None and int(intra_threads) > 0:
        desired_kwargs["intra_op_num_threads"] = int(intra_threads)

    gpu_provider = _detect_ocr_gpu_provider() if allow_gpu else None
    gpu_kwargs: Dict[str, Any] = {}
    if gpu_provider == "cuda":
        gpu_kwargs = {"use_cuda": True, "det_use_cuda": True, "rec_use_cuda": True}
    elif gpu_provider == "dml":
        gpu_kwargs = {"use_dml": True, "det_use_dml": True, "rec_use_dml": True}

    try:
        params = inspect.signature(RapidOCR.__init__).parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        base_kw = (
            dict(desired_kwargs)
            if accepts_var_kw
            else {k: v for k, v in desired_kwargs.items() if k in params}
        )
        if gpu_kwargs:
            filtered_gpu = (
                dict(gpu_kwargs)
                if accepts_var_kw
                else {k: v for k, v in gpu_kwargs.items() if k in params}
            )
            if filtered_gpu:
                try:
                    inst = RapidOCR(**{**base_kw, **filtered_gpu})
                    print(f"[HardsubOCR] RapidOCR initialized with GPU provider: {gpu_provider}")
                    return inst
                except Exception as gpu_err:
                    print(f"[HardsubOCR] GPU provider ({gpu_provider}) failed, falling back to CPU: {gpu_err}")
        if base_kw:
            return RapidOCR(**base_kw)
    except TypeError:
        return RapidOCR()
    except Exception:
        pass
    return RapidOCR()


# ---------------------------------------------------------------------------
# Step 0: Auto-ROI suggestion
# ---------------------------------------------------------------------------


def suggest_hardsub_roi(
    video_path: Path,
    duration_ms: int = 0,
    num_samples: int = 16,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Scan ~12-16 timestamps using backend.hardsub_detector and return an OCR scan ROI
    with generous vertical coverage so multi-episode vertical shifts are also captured.
    """
    from backend.hardsub_detector import _probe_video_info, detect_hardsub_region

    video_path = Path(video_path)
    vw, vh, probed_dur = _probe_video_info(video_path)
    eff_dur = duration_ms if duration_ms > 0 else probed_dur
    is_portrait = vh > vw

    det: Dict[str, Any] = {}
    det_samples = max(12, int(num_samples))
    if eff_dur >= 900_000 and num_samples == 16:
        det_samples = 24
    else:
        det_samples = min(24, det_samples)
    try:
        det = detect_hardsub_region(
            video_path,
            duration_ms=eff_dur,
            num_samples=det_samples,
            force_refresh=force_refresh,
        )
    except Exception:
        det = {"detected": False, "confidence": 0.0}

    if det.get("detected") and det.get("hardsub_box"):
        hb = det["hardsub_box"]
        by = float(hb.get("y_pct", 80.0))
        bh = float(hb.get("h_pct", 8.0))
        conf = float(det.get("confidence", 0.0))
        # Adaptive Baseline Band Lock: keep 1-line subtitles tight (9%–14%) to exclude upper UI/panels,
        # while expanding gracefully (10%–18.5%) for genuine 2-line hardsubs (bh > 8.5%).
        if conf >= 0.45:
            min_y0 = 55.0 if is_portrait else 65.0
            center_y = by + bh / 2.0
            if bh > 8.5:
                band_h = max(10.0, min(18.5, bh + 4.8))
            else:
                pad_up = 2.2
                pad_down = 2.5
                raw_y0 = max(min_y0, by - pad_up)
                raw_y1 = min(99.5, by + bh + pad_down)
                band_h = max(9.0, min(14.0, raw_y1 - raw_y0))
            roi_y0 = max(min_y0, round(center_y - band_h / 2.0, 1))
            roi_y1 = min(99.5, round(roi_y0 + band_h, 1))
            roi_y0 = max(min_y0, round(roi_y1 - band_h, 1))
        else:
            roi_y0 = max(50.0 if is_portrait else 62.0, round(by - 5.0, 1))
            roi_y1 = min(99.5, round(by + bh + 4.0, 1))
        roi = {
            "x_pct": 4.0,
            "y_pct": roi_y0,
            "w_pct": 92.0,
            "h_pct": round(max(9.0, roi_y1 - roi_y0), 1),
        }
    else:
        roi = (
            {"x_pct": 4.0, "y_pct": 72.0, "w_pct": 92.0, "h_pct": 18.0}
            if is_portrait
            else {"x_pct": 4.0, "y_pct": 78.0, "w_pct": 92.0, "h_pct": 16.0}
        )

    return {
        "detected": bool(det.get("detected")),
        "confidence": float(det.get("confidence", 0.0)),
        "roi": roi,
        "hardsub_box": det.get("hardsub_box"),
        "blur_region": det.get("blur_region"),
        "subtitle_pos": det.get("subtitle_pos"),
        "subtitle_fit": det.get("subtitle_fit"),
        "video_dimensions": {"width": vw, "height": vh},
        "duration_ms": eff_dur,
    }


def _normalize_roi(roi: Optional[Dict[str, Any]], vw: int, vh: int) -> Tuple[Dict[str, float], Tuple[int, int, int, int]]:
    """Clamp ROI percentages and compute even pixel coordinates (cx, cy, cw, ch)."""
    is_portrait = vh > vw
    default_roi = (
        {"x_pct": 4.0, "y_pct": 56.0, "w_pct": 92.0, "h_pct": 40.0}
        if is_portrait
        else {"x_pct": 4.0, "y_pct": 66.0, "w_pct": 92.0, "h_pct": 33.0}
    )
    src = roi or default_roi
    x_pct = max(0.0, min(90.0, float(src.get("x_pct", default_roi["x_pct"]))))
    y_pct = max(0.0, min(92.0, float(src.get("y_pct", default_roi["y_pct"]))))
    w_pct = max(10.0, min(100.0 - x_pct, float(src.get("w_pct", default_roi["w_pct"]))))
    h_pct = max(6.0, min(100.0 - y_pct, float(src.get("h_pct", default_roi["h_pct"]))))

    cx = max(0, min(vw - 16, (int(round(vw * x_pct / 100.0)) // 2) * 2))
    cy = max(0, min(vh - 16, (int(round(vh * y_pct / 100.0)) // 2) * 2))
    cw = max(16, min(vw - cx, (int(round(vw * w_pct / 100.0)) // 2) * 2))
    ch = max(16, min(vh - cy, (int(round(vh * h_pct / 100.0)) // 2) * 2))

    clean_roi = {
        "x_pct": round(cx * 100.0 / max(1, vw), 2),
        "y_pct": round(cy * 100.0 / max(1, vh), 2),
        "w_pct": round(cw * 100.0 / max(1, vw), 2),
        "h_pct": round(ch * 100.0 / max(1, vh), 2),
    }
    return clean_roi, (cx, cy, cw, ch)


# ---------------------------------------------------------------------------
# Step 1 & 2: Top-Hat Stroke Change Detector
# ---------------------------------------------------------------------------


def compute_stroke_features(
    gray: np.ndarray,
    morph_k: int = 9,
    th_thresh: float = 28.0,
    gx_thresh: float = 22.0,
) -> Tuple[np.ndarray, np.ndarray, float]:
    """
    Compute (stroke_mask, core_mask, score) from a grayscale ROI frame.
    Uses White + Black Morphological Top-Hat combined with horizontal gradient Gx so it isolates
    crisp text strokes and ignores smooth gradients, letterboxing, and slow lighting shifts.
    `core_mask` narrows to high-local-contrast bright/dark glyph pixels to stay immune to
    mid-tone moving background edges (falling back to `stroke_mask` on low-contrast subtitles).
    """
    if gray.ndim == 3:
        gray = gray[:, :, 0]
    img = gray.astype(np.uint8, copy=False)

    try:
        import cv2

        k = max(3, int(morph_k) | 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, 3))
        eroded = cv2.erode(img, kernel)
        opened = cv2.dilate(eroded, kernel)
        white_th = cv2.subtract(img, opened)
        dilated = cv2.dilate(img, kernel)
        closed = cv2.erode(dilated, kernel)
        black_th = cv2.subtract(closed, img)
        local_contrast = cv2.subtract(dilated, eroded)
        tophat = np.maximum(white_th, black_th)
        # Horizontal gradient (vertical strokes of characters)
        gx = np.abs(cv2.Sobel(img, cv2.CV_16S, 1, 0, ksize=3))
        gx = np.clip(gx // 2, 0, 255).astype(np.uint8)
        mask = ((tophat >= th_thresh) & (gx >= gx_thresh)).astype(np.uint8)
        # Light horizontal closing connects stroke segments of the same character for stable IoU
        close_k = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, close_k)
        core_mask = ((mask > 0) & (local_contrast >= 85) & ((img >= 180) | (img <= 70))).astype(np.uint8)
        if int(np.count_nonzero(core_mask)) < 25:
            core_mask = mask
        active = mask > 0
        score = float(tophat[active].mean()) if np.any(active) else 0.0
        return mask, core_mask, score
    except ImportError:
        # Pure-NumPy fallback when cv2 is unavailable (e.g. minimal unit test environment)
        from numpy.lib.stride_tricks import sliding_window_view

        f = img.astype(np.float32)
        k = max(3, int(morph_k) | 1)
        pad = k // 2
        padded = np.pad(f, ((0, 0), (pad, pad)), mode="edge")
        win = sliding_window_view(padded, k, axis=1)
        eroded = np.min(win, axis=-1)
        ep = np.pad(eroded, ((0, 0), (pad, pad)), mode="edge")
        opened = np.max(sliding_window_view(ep, k, axis=1), axis=-1)
        white_th = np.maximum(0.0, f - opened)

        dilated = np.max(win, axis=-1)
        dp = np.pad(dilated, ((0, 0), (pad, pad)), mode="edge")
        closed = np.min(sliding_window_view(dp, k, axis=1), axis=-1)
        black_th = np.maximum(0.0, closed - f)
        local_contrast = dilated - eroded
        tophat = np.maximum(white_th, black_th)

        gx = np.zeros_like(f)
        gx[:, 1:-1] = np.maximum(np.abs(f[:, 1:-1] - f[:, :-2]), np.abs(f[:, 2:] - f[:, 1:-1]))
        mask = ((tophat >= th_thresh) & (gx >= gx_thresh)).astype(np.uint8)
        core_mask = ((mask > 0) & (local_contrast >= 85.0) & ((img >= 180) | (img <= 70))).astype(np.uint8)
        if int(np.count_nonzero(core_mask)) < 25:
            core_mask = mask
        active = mask > 0
        score = float(tophat[active].mean()) if np.any(active) else 0.0
        return mask, core_mask, score


def compute_stroke_mask(
    gray: np.ndarray,
    morph_k: int = 9,
    th_thresh: float = 28.0,
    gx_thresh: float = 22.0,
) -> Tuple[np.ndarray, float]:
    """
    Compute binary text-stroke mask (uint8 {0, 1}) and contrast energy score from a grayscale ROI frame.
    Thin backward-compatible wrapper around `compute_stroke_features`.
    """
    mask, _core, score = compute_stroke_features(
        gray,
        morph_k=morph_k,
        th_thresh=th_thresh,
        gx_thresh=gx_thresh,
    )
    return mask, score


def stroke_iou(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    """Compute Intersection-over-Union of two binary stroke masks."""
    a = mask_a > 0
    b = mask_b > 0
    union = int(np.count_nonzero(a | b))
    if union == 0:
        return 1.0
    inter = int(np.count_nonzero(a & b))
    return inter / float(union)


def _mask_similarity(
    ref_core: np.ndarray,
    cur_core: np.ndarray,
    ref_gray: np.ndarray,
    cur_gray: np.ndarray,
    ref_persist: Optional[np.ndarray] = None,
) -> float:
    """
    Background-motion-immune subtitle similarity in [0, 1]:
      1. Standard IoU on high-contrast glyph cores.
      2. Area-ratio guard (< 0.55): returns raw IoU so typewriter / 1-line -> 2-line growth splits cleanly.
      3. Containment * intersection luma stability: moving background outside the text does not split cues.
      4. Persistent-core recall * luma stability: tracks confirmed static text strokes across an event.
    """
    a = ref_core > 0
    b = cur_core > 0
    na = int(np.count_nonzero(a))
    nb = int(np.count_nonzero(b))
    if na == 0 and nb == 0:
        return 1.0
    if na == 0 or nb == 0:
        return 0.0

    inter_m = a & b
    inter = int(np.count_nonzero(inter_m))
    union = na + nb - inter
    iou = inter / float(max(1, union))

    area_ratio = min(na, nb) / float(max(1, max(na, nb)))
    if area_ratio < 0.55:
        return iou

    contain = inter / float(max(1, min(na, nb)))
    if inter >= 20:
        mad = float(np.mean(np.abs(ref_gray[inter_m].astype(np.float32) - cur_gray[inter_m].astype(np.float32))))
        luma_sim = max(0.0, 1.0 - mad / 55.0)
    else:
        luma_sim = 0.0

    if ref_persist is not None:
        p = ref_persist > 0
        np_cnt = int(np.count_nonzero(p))
        if np_cnt >= 25:
            p_recall = int(np.count_nonzero(p & b)) / float(np_cnt)
            p_mad = float(np.mean(np.abs(ref_gray[p].astype(np.float32) - cur_gray[p].astype(np.float32))))
            p_luma = max(0.0, 1.0 - p_mad / 45.0)
            persist_sim = p_recall * p_luma
            return max(iou, min(contain, luma_sim), persist_sim)

    return max(iou, min(contain, luma_sim))


def _stroke_bbox(mask: np.ndarray) -> Optional[Tuple[int, int, int, int]]:
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def detect_subtitle_events(
    frames: Iterable[Tuple[int, np.ndarray]],
    fps: float = 5.0,
    start_offset_ms: int = 0,
    iou_threshold: float = 0.82,
    min_confirm_frames: int = 2,
    min_stroke_pixels: Optional[int] = None,
    downsample_for_mask: bool = True,
) -> List[SubtitleEvent]:
    """
    Stream `(frame_idx, gray_frame)` and segment into distinct subtitle events.

    Rules:
      - Dual stroke/core similarity >= sim_thresh (default 0.82 -> 0.72) => same subtitle cue,
        staying immune to moving background edges while splitting real text changes and 1->2 line growth.
      - Differing mask for >= min_confirm_frames (2) consecutive frames => confirmed boundary.
      - Picks the cleanest high-contrast frame near the middle plus up to 2 diverse `alt_frames`
        and anchors `stroke_bbox` to the persistent glyph core to keep crops tight.
    """
    frame_step_ms = 1000.0 / max(0.5, float(fps))
    sim_thresh = max(0.55, min(float(iou_threshold), float(iou_threshold) - 0.10))
    events: List[SubtitleEvent] = []

    # Active event state
    active = False
    ev_start_idx = 0
    ev_end_idx = 0
    ev_ref_core: Optional[np.ndarray] = None
    ev_ref_gray: Optional[np.ndarray] = None
    ev_persist: Optional[np.ndarray] = None
    ev_scale_back = 1
    ev_frame_wh = (0, 0)
    # Keep lightweight candidates: (frame_idx, clean_score, gray_frame, bbox)
    ev_candidates: List[Tuple[int, float, np.ndarray, Optional[Tuple[int, int, int, int]]]] = []
    ev_frame_count = 0

    # Pending transition state: (frame_idx, core, small_gray, full_gray, clean_score, bbox, scale_back, frame_wh)
    pending_kind: Optional[str] = None  # "appear" | "change" | "disappear"
    pending_items: List[Tuple[int, np.ndarray, np.ndarray, np.ndarray, float, Optional[Tuple[int, int, int, int]], int, Tuple[int, int]]] = []

    def _to_ms(idx: int) -> int:
        return int(round(start_offset_ms + idx * frame_step_ms))

    def _finalize_active() -> None:
        nonlocal active, ev_ref_core, ev_ref_gray, ev_persist, ev_candidates, ev_frame_count
        if not active or not ev_candidates:
            active = False
            ev_ref_core = None
            ev_ref_gray = None
            ev_persist = None
            ev_candidates = []
            ev_frame_count = 0
            return
        mid_idx = 0.5 * (ev_start_idx + ev_end_idx)
        span = max(1.0, float(ev_end_idx - ev_start_idx))
        # Prefer cleanest, highest-contrast frames near the middle of the event
        ranked = sorted(
            ev_candidates,
            key=lambda item: item[1] * (1.0 - 0.25 * min(1.0, abs(item[0] - mid_idx) / (span * 0.5 + 1.0))),
            reverse=True,
        )
        best = ranked[0]
        picked_ids = {best[0]}
        alt_frames: List[np.ndarray] = []
        # Prefer diverse runner-up frames >= 2 frames away from best
        for cand in ranked[1:]:
            if len(alt_frames) >= 2:
                break
            if cand[0] in picked_ids:
                continue
            if all(abs(cand[0] - pid) >= 2 for pid in picked_ids):
                picked_ids.add(cand[0])
                alt_frames.append(cand[2])
        if len(alt_frames) < 2:
            for cand in ranked[1:]:
                if len(alt_frames) >= 2:
                    break
                if cand[0] in picked_ids:
                    continue
                picked_ids.add(cand[0])
                alt_frames.append(cand[2])

        ev_bbox = best[3]
        if ev_persist is not None and int(np.count_nonzero(ev_persist)) >= 40:
            p_bb = _stroke_bbox(ev_persist)
            if p_bb is not None:
                fw, fh = ev_frame_wh
                ev_bbox = (
                    p_bb[0] * ev_scale_back,
                    p_bb[1] * ev_scale_back,
                    min(fw, p_bb[2] * ev_scale_back),
                    min(fh, p_bb[3] * ev_scale_back),
                )

        events.append(
            SubtitleEvent(
                start_ms=_to_ms(ev_start_idx),
                end_ms=_to_ms(ev_end_idx + 1),
                best_frame=best[2],
                best_score=best[1],
                stroke_bbox=ev_bbox,
                frame_count=ev_frame_count,
                alt_frames=alt_frames,
            )
        )
        active = False
        ev_ref_core = None
        ev_ref_gray = None
        ev_persist = None
        ev_candidates = []
        ev_frame_count = 0

    def _add_candidate(idx: int, score: float, frame: np.ndarray, bbox: Optional[Tuple[int, int, int, int]]) -> None:
        ev_candidates.append((idx, score, frame, bbox))
        if len(ev_candidates) > 9:
            # Keep first, latest, middle, and top-ranked snapshots (bounded RAM)
            mid_pos = len(ev_candidates) // 2
            keep = {0, len(ev_candidates) - 1, mid_pos}
            ranked_pos = sorted(range(len(ev_candidates)), key=lambda k: ev_candidates[k][1], reverse=True)
            for k in ranked_pos:
                keep.add(k)
                if len(keep) >= 6:
                    break
            ev_candidates[:] = [ev_candidates[k] for k in sorted(keep)]

    def _open_from_pending() -> None:
        nonlocal active, ev_start_idx, ev_end_idx, ev_ref_core, ev_ref_gray, ev_persist
        nonlocal ev_scale_back, ev_frame_wh, ev_candidates, ev_frame_count
        first = pending_items[0]
        last = pending_items[-1]
        active = True
        ev_start_idx = first[0]
        ev_end_idx = last[0]
        ev_ref_core = last[1]
        ev_ref_gray = last[2]
        ev_persist = (first[1] & last[1]).astype(np.uint8)
        ev_scale_back = last[6]
        ev_frame_wh = last[7]
        ev_candidates = [(it[0], it[4], it[3], it[5]) for it in pending_items]
        ev_frame_count = len(pending_items)

    try:
        import cv2 as _cv2_fast
    except ImportError:
        _cv2_fast = None

    prev_small: Optional[np.ndarray] = None
    for frame_idx, gray in frames:
        h, w = gray.shape[:2]
        if downsample_for_mask and w >= 480 and h >= 80:
            small = gray[::2, ::2]
            scale_back = 2
        else:
            small = gray
            scale_back = 1

        # Static-frame fast path: skip expensive morphology/Sobel when <0.15% of ROI pixels changed
        if prev_small is not None and small.shape == prev_small.shape and pending_kind is None:
            if _cv2_fast is not None:
                diff_px = int(np.count_nonzero(_cv2_fast.absdiff(small, prev_small) > 22))
            else:
                diff_px = int(np.count_nonzero(np.abs(small.astype(np.int16) - prev_small.astype(np.int16)) > 22))
            if diff_px < max(15, int(small.size * 0.0015)):
                if active and ev_frame_count >= 2:
                    ev_end_idx = frame_idx
                    ev_frame_count += 1
                    continue
                if not active:
                    continue
        prev_small = small

        mask, core, score = compute_stroke_features(small, morph_k=7 if scale_back == 2 else 9)
        px_thresh = (
            min_stroke_pixels
            if min_stroke_pixels is not None
            else max(18, int(small.shape[0] * small.shape[1] * 0.00045))
        )
        stroke_px = int(np.count_nonzero(mask))
        core_px = int(np.count_nonzero(core))
        purity = core_px / float(max(1, stroke_px))
        clean_score = score * (0.55 + 0.45 * purity)
        has_text = stroke_px >= px_thresh
        raw_bb = _stroke_bbox(core if core_px >= 25 else mask) if has_text else None
        bb = (
            (raw_bb[0] * scale_back, raw_bb[1] * scale_back, min(w, raw_bb[2] * scale_back), min(h, raw_bb[3] * scale_back))
            if raw_bb is not None
            else None
        )

        if not active:
            if has_text:
                if pending_kind != "appear":
                    pending_kind = "appear"
                    pending_items = []
                pending_items.append((frame_idx, core, small, gray, clean_score, bb, scale_back, (w, h)))
                if len(pending_items) >= min_confirm_frames:
                    _open_from_pending()
                    pending_kind = None
                    pending_items = []
            else:
                pending_kind = None
                pending_items = []
            continue

        # Currently active event
        if not has_text:
            if pending_kind != "disappear":
                pending_kind = "disappear"
                pending_items = []
            pending_items.append((frame_idx, core, small, gray, clean_score, None, scale_back, (w, h)))
            if len(pending_items) >= min_confirm_frames:
                _finalize_active()
                pending_kind = None
                pending_items = []
            continue

        # Active event AND current frame has text -> compare background-immune similarity
        assert ev_ref_core is not None and ev_ref_gray is not None
        sim = _mask_similarity(ev_ref_core, core, ev_ref_gray, small, ref_persist=ev_persist)
        if sim >= sim_thresh:
            # Same subtitle
            ev_end_idx = frame_idx
            ev_frame_count += 1
            if ev_frame_count <= 6 and ev_persist is not None:
                cand_p = (ev_persist & core).astype(np.uint8)
                if int(np.count_nonzero(cand_p)) >= 40:
                    ev_persist = cand_p
            _add_candidate(frame_idx, clean_score, gray, bb)
            pending_kind = None
            pending_items = []
        else:
            # Different visual strokes: require min_confirm_frames consecutive differing frames
            if pending_kind != "change":
                pending_kind = "change"
                pending_items = []
            else:
                # Ensure pending frames are mutually consistent; if the pending frame itself jumped, restart streak
                if pending_items and _mask_similarity(pending_items[-1][1], core, pending_items[-1][2], small) < 0.45:
                    pending_items = []
            pending_items.append((frame_idx, core, small, gray, clean_score, bb, scale_back, (w, h)))
            if len(pending_items) >= min_confirm_frames:
                _finalize_active()
                _open_from_pending()
                pending_kind = None
                pending_items = []

    if active:
        _finalize_active()

    return events


# ---------------------------------------------------------------------------
# Step 3: RapidVideOCR-inspired Padding, Same-Line Merge, Concat-Batch OCR
# ---------------------------------------------------------------------------


def padding_img(
    img: np.ndarray,
    padding_value: Tuple[int, int, int, int] = (12, 12, 16, 16),
    fill_val: int = 0,
) -> np.ndarray:
    """Pad image (top, bottom, left, right) to prevent detector clipping edge glyphs."""
    top, bottom, left, right = (max(0, int(v)) for v in padding_value)
    if img.ndim == 2:
        return np.pad(img, ((top, bottom), (left, right)), mode="constant", constant_values=fill_val)
    return np.pad(img, ((top, bottom), (left, right), (0, 0)), mode="constant", constant_values=fill_val)


def _poly_to_xyxy(poly: Sequence[Sequence[float]]) -> Tuple[float, float, float, float]:
    pts = np.asarray(poly, dtype=np.float32)
    if pts.ndim == 1 and pts.size == 4:
        return float(pts[0]), float(pts[1]), float(pts[2]), float(pts[3])
    return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


def compute_centroid(poly: Sequence[Sequence[float]]) -> Tuple[float, float]:
    pts = np.asarray(poly, dtype=np.float32)
    if pts.ndim == 1 and pts.size == 4:
        return float((pts[0] + pts[2]) * 0.5), float((pts[1] + pts[3]) * 0.5)
    return float(pts[:, 0].mean()), float(pts[:, 1].mean())


def compute_poly_iou(poly_a: Sequence[Sequence[float]], poly_b: Sequence[Sequence[float]]) -> float:
    """Compute IoU between two quadrilateral/axis-aligned OCR boxes."""
    ax1, ay1, ax2, ay2 = _poly_to_xyxy(poly_a)
    bx1, by1, bx2, by2 = _poly_to_xyxy(poly_b)
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-6, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1e-6, (bx2 - bx1) * (by2 - by1))
    return float(inter / max(1e-6, area_a + area_b - inter))


def is_inclusive_each_other(
    poly_a: Sequence[Sequence[float]],
    poly_b: Sequence[Sequence[float]],
    thresh: float = 0.85,
) -> Optional[int]:
    """
    Check if one box is nested inside the other.
    Returns 0 if poly_a is contained in poly_b, 1 if poly_b is contained in poly_a, else None.
    """
    ax1, ay1, ax2, ay2 = _poly_to_xyxy(poly_a)
    bx1, by1, bx2, by2 = _poly_to_xyxy(poly_b)
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return None
    area_a = max(1e-6, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1e-6, (bx2 - bx1) * (by2 - by1))
    if inter / area_a >= thresh and area_a <= area_b:
        return 0
    if inter / area_b >= thresh and area_b <= area_a:
        return 1
    return None


def _join_line_segments(segments: Sequence[str]) -> str:
    """Join text boxes on the same line without injecting spurious spaces between CJK glyphs."""
    out = ""
    for raw in segments:
        part = str(raw or "").strip()
        if not part:
            continue
        if not out:
            out = part
            continue
        if _CJK_CHAR_RE.search(out[-1]) or _CJK_CHAR_RE.search(part[0]):
            out += part
        else:
            out += " " + part
    return out.strip()


def process_same_line(
    dt_boxes: Sequence[Any],
    rec_texts: Sequence[str],
    rec_scores: Sequence[float],
    y_tol_ratio: float = 0.55,
    iou_dup_thresh: float = 0.65,
) -> Tuple[str, float, Optional[Tuple[float, float, float, float]]]:
    """
    RapidVideOCR-style same-line box processor:
      1. Drop nested or heavily overlapping duplicate boxes (keeping higher confidence / longer text).
      2. Group boxes whose Y-centroids align within `y_tol_ratio * min(h_a, h_b)`.
      3. Sort boxes left-to-right per line and lines top-to-bottom.
      4. Return (merged_text, avg_confidence, union_xyxy).
    """
    items: List[Dict[str, Any]] = []
    for poly, txt, sc in zip(dt_boxes, rec_texts, rec_scores):
        clean_txt = str(txt or "").strip()
        if not clean_txt:
            continue
        x1, y1, x2, y2 = _poly_to_xyxy(poly)
        cx, cy = compute_centroid(poly)
        items.append(
            {
                "poly": poly,
                "xyxy": (x1, y1, x2, y2),
                "cx": cx,
                "cy": cy,
                "h": max(1.0, y2 - y1),
                "text": clean_txt,
                "score": float(sc),
            }
        )
    if not items:
        return "", 0.0, None

    # 1. Remove nested / duplicate overlapping boxes
    dropped = set()
    n = len(items)
    for i in range(n):
        if i in dropped:
            continue
        for j in range(i + 1, n):
            if j in dropped:
                continue
            nested = is_inclusive_each_other(items[i]["poly"], items[j]["poly"])
            iou = compute_poly_iou(items[i]["poly"], items[j]["poly"])
            if nested is not None or iou >= iou_dup_thresh:
                # Keep the one with higher (len_bonus + score)
                rank_i = items[i]["score"] + 0.05 * min(10, len(items[i]["text"]))
                rank_j = items[j]["score"] + 0.05 * min(10, len(items[j]["text"]))
                if nested == 0 and len(items[j]["text"]) >= len(items[i]["text"]):
                    dropped.add(i)
                    break
                elif nested == 1 and len(items[i]["text"]) >= len(items[j]["text"]):
                    dropped.add(j)
                elif rank_i >= rank_j:
                    dropped.add(j)
                else:
                    dropped.add(i)
                    break

    kept = [it for idx, it in enumerate(items) if idx not in dropped]
    if not kept:
        return "", 0.0, None

    # 2. Cluster into lines by Y-centroid
    kept.sort(key=lambda it: (it["cy"], it["xyxy"][0]))
    lines: List[List[Dict[str, Any]]] = []
    for it in kept:
        placed = False
        for line in lines:
            ref_cy = float(np.mean([m["cy"] for m in line]))
            ref_h = min(it["h"], min(m["h"] for m in line))
            if abs(it["cy"] - ref_cy) <= y_tol_ratio * max(8.0, ref_h):
                line.append(it)
                placed = True
                break
        if not placed:
            lines.append([it])

    # 3. Sort each line left-to-right and lines top-to-bottom
    lines.sort(key=lambda ln: float(np.mean([m["cy"] for m in ln])))
    line_texts: List[str] = []
    scores: List[float] = []
    xs1, ys1, xs2, ys2 = [], [], [], []
    for ln in lines:
        ln.sort(key=lambda m: m["xyxy"][0])
        joined = _join_line_segments([m["text"] for m in ln])
        if joined:
            line_texts.append(joined)
        for m in ln:
            scores.append(m["score"])
            xs1.append(m["xyxy"][0])
            ys1.append(m["xyxy"][1])
            xs2.append(m["xyxy"][2])
            ys2.append(m["xyxy"][3])

    merged_text = "\n".join(line_texts).strip()
    avg_conf = float(np.mean(scores)) if scores else 0.0
    union_box = (min(xs1), min(ys1), max(xs2), max(ys2))
    return merged_text, avg_conf, union_box


def _enhance_strip_contrast(gray: np.ndarray) -> np.ndarray:
    """Apply percentile contrast stretch (p5..p98 -> 0..255) and gentle unsharp mask."""
    arr = gray[:, :, 0] if gray.ndim == 3 else gray
    f = arr.astype(np.float32)
    p5 = float(np.percentile(f, 5))
    p98 = float(np.percentile(f, 98))
    if p98 > p5 + 4.0:
        stretched = np.clip((f - p5) * (255.0 / (p98 - p5)), 0.0, 255.0)
    else:
        stretched = f
    try:
        cv2 = _import_cv2()
        blur = cv2.GaussianBlur(stretched.astype(np.uint8), (3, 3), 0).astype(np.float32)
    except OcrDependencyMissing:
        # Pure-NumPy 3x3 box blur fallback
        p = np.pad(stretched, ((1, 1), (1, 1)), mode="edge")
        blur = (
            p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
            + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
            + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]
        ) / 9.0
    sharp = np.clip(1.35 * stretched - 0.35 * blur, 0.0, 255.0).astype(np.uint8)
    return sharp


def _prepare_event_strip(
    event: SubtitleEvent,
    min_text_height: int = 24,
    pad: Tuple[int, int, int, int] = (10, 10, 14, 14),
    frame_override: Optional[np.ndarray] = None,
) -> Tuple[np.ndarray, Dict[str, float]]:
    """
    Crop around active stroke band (with vertical padding), upscale if text height < min_text_height,
    and apply padding_img. Returns (3-channel BGR strip, mapping metadata to recover ROI coords).
    """
    frame = frame_override if frame_override is not None else event.best_frame
    fh, fw = frame.shape[:2]

    # Tight vertical crop around active stroke band with generous padding
    if event.stroke_bbox is not None:
        _, sy1, _, sy2 = event.stroke_bbox
        band_h = max(12, sy2 - sy1)
        vpad = max(16, int(round(band_h * 0.45)))
        crop_y0 = max(0, sy1 - vpad)
        crop_y1 = min(fh, sy2 + vpad)
        est_text_h = band_h
    else:
        crop_y0, crop_y1 = 0, fh
        est_text_h = fh

    sub = frame[crop_y0:crop_y1, :]
    scale = 1.0
    if est_text_h < min_text_height:
        scale = min(2.5, float(min_text_height) / max(8.0, float(est_text_h)))
        new_w = max(16, int(round(sub.shape[1] * scale)))
        new_h = max(16, int(round(sub.shape[0] * scale)))
        try:
            cv2 = _import_cv2()
            sub = cv2.resize(sub, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
        except OcrDependencyMissing:
            # Nearest-neighbor fallback in pure NumPy for tests without cv2
            ys = np.linspace(0, sub.shape[0] - 1, new_h).astype(np.int32)
            xs = np.linspace(0, sub.shape[1] - 1, new_w).astype(np.int32)
            sub = sub[np.ix_(ys, xs)]

    padded = padding_img(sub, padding_value=pad, fill_val=0)
    if padded.ndim == 2:
        bgr = np.stack([padded, padded, padded], axis=-1)
    else:
        bgr = padded

    meta = {
        "crop_y0": float(crop_y0),
        "scale": float(scale),
        "pad_top": float(pad[0]),
        "pad_left": float(pad[2]),
        "strip_h": float(bgr.shape[0]),
        "strip_w": float(bgr.shape[1]),
        "frame_w": float(fw),
        "frame_h": float(fh),
    }
    return bgr, meta


def _map_pts_to_roi_frame(
    poly: Any,
    sy0: float,
    meta: Dict[str, float],
) -> np.ndarray:
    pts = np.asarray(poly, dtype=np.float32).copy()
    if pts.ndim == 1 and pts.size == 4:
        pts = np.array(
            [[pts[0], pts[1]], [pts[2], pts[1]], [pts[2], pts[3]], [pts[0], pts[3]]],
            dtype=np.float32,
        )
    pts[:, 0] = (pts[:, 0] - meta["pad_left"]) / meta["scale"]
    pts[:, 1] = ((pts[:, 1] - sy0) - meta["pad_top"]) / meta["scale"] + meta["crop_y0"]
    pts[:, 0] = np.clip(pts[:, 0], 0.0, meta["frame_w"])
    pts[:, 1] = np.clip(pts[:, 1], 0.0, meta["frame_h"])
    return pts


def _xyxy_to_box_pct(
    xyxy: Tuple[float, float, float, float],
    meta: Dict[str, float],
    roi_px: Tuple[int, int, int, int],
    video_wh: Tuple[int, int],
) -> Dict[str, float]:
    cx, cy, cw, ch = roi_px
    vw, vh = max(1, int(video_wh[0])), max(1, int(video_wh[1]))
    rx1, ry1, rx2, ry2 = xyxy
    sx_to_orig = cw / max(1.0, meta["frame_w"])
    sy_to_orig = ch / max(1.0, meta["frame_h"])
    fx1 = cx + rx1 * sx_to_orig
    fy1 = cy + ry1 * sy_to_orig
    fx2 = cx + rx2 * sx_to_orig
    fy2 = cy + ry2 * sy_to_orig
    return {
        "x_pct": round(max(0.0, min(100.0, fx1 * 100.0 / vw)), 2),
        "y_pct": round(max(0.0, min(100.0, fy1 * 100.0 / vh)), 2),
        "w_pct": round(max(0.5, min(100.0, (fx2 - fx1) * 100.0 / vw)), 2),
        "h_pct": round(max(0.5, min(100.0, (fy2 - fy1) * 100.0 / vh)), 2),
    }


def _build_slot_result(
    ev: SubtitleEvent,
    s_boxes: List[Any],
    s_texts: List[str],
    s_scores: List[float],
    meta: Dict[str, float],
    roi_px: Tuple[int, int, int, int],
    video_wh: Tuple[int, int],
    conf_threshold: float,
) -> Optional[Dict[str, Any]]:
    if not s_boxes:
        return None
    merged_text, avg_conf, union_roi = process_same_line(s_boxes, s_texts, s_scores)
    if not merged_text or avg_conf < conf_threshold or union_roi is None:
        return None

    box_pct = _xyxy_to_box_pct(union_roi, meta, roi_px, video_wh)
    boxes_meta: List[Dict[str, Any]] = []
    for poly, txt, sc in zip(s_boxes, s_texts, s_scores):
        clean_t = str(txt or "").strip()
        if not clean_t or float(sc) < conf_threshold:
            continue
        boxes_meta.append(
            {
                "text": clean_t,
                "score": round(float(sc), 3),
                "box_pct": _xyxy_to_box_pct(_poly_to_xyxy(poly), meta, roi_px, video_wh),
            }
        )

    return {
        "start_ms": int(ev.start_ms),
        "end_ms": int(ev.end_ms),
        "source_text": merged_text,
        "ocr_confidence": round(avg_conf, 3),
        "box_pct": box_pct,
        "boxes": boxes_meta,
    }


def _ocr_quality_key(res: Optional[Dict[str, Any]]) -> Tuple[int, float]:
    if not res:
        return (0, -1.0)
    txt = str(res.get("source_text") or "")
    cjk_len = len(_CJK_CHAR_RE.findall(txt))
    conf = float(res.get("ocr_confidence") or 0.0)
    return (1 if cjk_len >= 1 else 0, round(conf, 3) + 0.025 * min(8, cjk_len))


def _ocr_single_event_recovery(
    ev: SubtitleEvent,
    ocr_fn: Callable[[np.ndarray], Tuple[Optional[List[Any]], Any]],
    roi_px: Tuple[int, int, int, int],
    video_wh: Tuple[int, int],
    min_text_height: int,
    conf_threshold: float,
) -> Optional[Dict[str, Any]]:
    """
    Re-run OCR on a single full-resolution padded strip across `best_frame`, `alt_frames[:2]`,
    and (if still weak) a contrast-enhanced/sharpened version of `best_frame`.
    """
    candidates: List[Tuple[str, np.ndarray]] = [("best", ev.best_frame)]
    for alt in list(ev.alt_frames or [])[:2]:
        candidates.append(("alt", alt))

    best_res: Optional[Dict[str, Any]] = None
    best_key = _ocr_quality_key(None)

    def _try_frame(frame_arr: np.ndarray) -> Optional[Dict[str, Any]]:
        strip, meta = _prepare_event_strip(ev, min_text_height=max(min_text_height, 28), frame_override=frame_arr)
        sw = strip.shape[1]
        border = np.zeros((16, sw, 3), dtype=np.uint8)
        canvas = np.concatenate([border, strip, border], axis=0)
        ocr_raw, _ = ocr_fn(canvas)
        if not ocr_raw:
            return None
        s_boxes: List[Any] = []
        s_texts: List[str] = []
        s_scores: List[float] = []
        for item in ocr_raw:
            if not item or len(item) < 3:
                continue
            poly, text, score = item[0], item[1], float(item[2])
            if score < conf_threshold:
                continue
            pts = _map_pts_to_roi_frame(poly, 16.0, meta)
            s_boxes.append(pts)
            s_texts.append(str(text))
            s_scores.append(score)
        return _build_slot_result(ev, s_boxes, s_texts, s_scores, meta, roi_px, video_wh, conf_threshold)

    for _label, frame_arr in candidates:
        cancellation.check_cancelled()
        cand_res = _try_frame(frame_arr)
        cand_key = _ocr_quality_key(cand_res)
        if cand_key > best_key:
            best_res = cand_res
            best_key = cand_key
        if best_res is not None:
            cjk_len = len(_CJK_CHAR_RE.findall(best_res["source_text"]))
            if best_res["ocr_confidence"] >= 0.88 and cjk_len >= 2:
                return best_res

    if best_res is None or float(best_res["ocr_confidence"]) < 0.78:
        cancellation.check_cancelled()
        enh_res = _try_frame(_enhance_strip_contrast(ev.best_frame))
        enh_key = _ocr_quality_key(enh_res)
        if enh_key > best_key:
            best_res = enh_res

    return best_res


def ocr_events_concat_batch(
    events: Sequence[SubtitleEvent],
    ocr_fn: Callable[[np.ndarray], Tuple[Optional[List[Any]], Any]],
    roi_px: Tuple[int, int, int, int],
    video_wh: Tuple[int, int],
    batch_size: int = 10,
    sep_height: int = 32,
    min_text_height: int = 24,
    conf_threshold: float = 0.55,
    max_canvas_height: int = 0,
    retry_low_conf: bool = False,
    retry_threshold: float = 0.82,
    stats_out: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """
    Run RapidVideOCR-style Concat-Batch OCR on subtitle events.
    Vertically concatenates up to `batch_size` (default 10) padded strips separated by dark bands,
    runs OCR once per batch, maps boxes back to each slot + full-frame `box_pct` & per-box `boxes`.
    When `max_canvas_height > 0`, splits batches dynamically to prevent DBNet downscale loss.
    When `retry_low_conf=True`, runs single-strip high-res recovery on weak/missed slots.
    """
    if not events:
        return []

    bsize = max(1, int(batch_size))
    h_cap = max(0, int(max_canvas_height))
    results: List[Dict[str, Any]] = []
    recovered_count = 0

    # Pre-build strips so canvas height capping can partition batches accurately
    prepared: List[Tuple[SubtitleEvent, np.ndarray, Dict[str, float]]] = []
    for ev in events:
        strip, meta = _prepare_event_strip(ev, min_text_height=min_text_height)
        prepared.append((ev, strip, meta))

    batches: List[List[Tuple[SubtitleEvent, np.ndarray, Dict[str, float]]]] = []
    cur_batch: List[Tuple[SubtitleEvent, np.ndarray, Dict[str, float]]] = []
    cur_h = 32  # top 16 + bottom 16 borders
    for item in prepared:
        sh = int(item[1].shape[0])
        add_h = sh + (sep_height if cur_batch else 0)
        if cur_batch and (len(cur_batch) >= bsize or (h_cap > 0 and cur_h + add_h > h_cap)):
            batches.append(cur_batch)
            cur_batch = [item]
            cur_h = 32 + sh
        else:
            cur_batch.append(item)
            cur_h += add_h
    if cur_batch:
        batches.append(cur_batch)

    for batch in batches:
        cancellation.check_cancelled()
        batch_events = [it[0] for it in batch]
        strips = [it[1] for it in batch]
        metas = [it[2] for it in batch]
        max_w = max(s.shape[1] for s in strips)

        # Build vertically concatenated canvas with solid dark separator bands
        canvas_parts: List[np.ndarray] = []
        slot_bounds: List[Tuple[int, int]] = []
        cur_y = 0
        canvas_parts.append(np.zeros((16, max_w, 3), dtype=np.uint8))
        cur_y += 16

        for idx, strip in enumerate(strips):
            sh, sw = strip.shape[:2]
            if sw < max_w:
                strip = np.pad(strip, ((0, 0), (0, max_w - sw), (0, 0)), mode="constant", constant_values=0)
            y0 = cur_y
            y1 = cur_y + sh
            slot_bounds.append((y0, y1))
            canvas_parts.append(strip)
            cur_y = y1
            if idx < len(strips) - 1:
                canvas_parts.append(np.zeros((sep_height, max_w, 3), dtype=np.uint8))
                cur_y += sep_height

        canvas_parts.append(np.zeros((16, max_w, 3), dtype=np.uint8))
        canvas = np.concatenate(canvas_parts, axis=0)

        ocr_raw, _ = ocr_fn(canvas)
        slot_boxes: List[List[Any]] = [[] for _ in batch_events]
        slot_texts: List[List[str]] = [[] for _ in batch_events]
        slot_scores: List[List[float]] = [[] for _ in batch_events]

        if ocr_raw:
            for item in ocr_raw:
                if not item or len(item) < 3:
                    continue
                poly, text, score = item[0], item[1], float(item[2])
                if score < conf_threshold:
                    continue
                _, cy_box = compute_centroid(poly)
                matched_slot = -1
                for s_idx, (sy0, sy1) in enumerate(slot_bounds):
                    if sy0 - 4 <= cy_box <= sy1 + 4:
                        matched_slot = s_idx
                        break
                if matched_slot < 0:
                    continue

                sy0, _ = slot_bounds[matched_slot]
                m = metas[matched_slot]
                pts = _map_pts_to_roi_frame(poly, sy0, m)
                slot_boxes[matched_slot].append(pts)
                slot_texts[matched_slot].append(str(text))
                slot_scores[matched_slot].append(score)

        for s_idx, ev in enumerate(batch_events):
            m = metas[s_idx]
            slot_res = _build_slot_result(
                ev, slot_boxes[s_idx], slot_texts[s_idx], slot_scores[s_idx], m, roi_px, video_wh, conf_threshold
            )
            if retry_low_conf:
                need_retry = slot_res is None
                if not need_retry and slot_res is not None:
                    if float(slot_res["ocr_confidence"]) < retry_threshold:
                        need_retry = True
                    elif ev.stroke_bbox is not None:
                        sx1, _, sx2, _ = ev.stroke_bbox
                        span_ratio = (sx2 - sx1) / max(1.0, m["frame_w"])
                        if span_ratio >= 0.18 and len(_CJK_CHAR_RE.findall(slot_res["source_text"])) <= 1:
                            need_retry = True
                if need_retry:
                    rec_res = _ocr_single_event_recovery(
                        ev,
                        ocr_fn=ocr_fn,
                        roi_px=roi_px,
                        video_wh=video_wh,
                        min_text_height=min_text_height,
                        conf_threshold=conf_threshold,
                    )
                    if rec_res is not None and (slot_res is None or _ocr_quality_key(rec_res) > _ocr_quality_key(slot_res)):
                        slot_res = rec_res
                        recovered_count += 1
            if slot_res is not None:
                results.append(slot_res)

    if stats_out is not None:
        stats_out["recovered"] = int(stats_out.get("recovered", 0)) + recovered_count
    return results


def _calibrate_roi_with_ocr(
    video_path: Path,
    duration_ms: int,
    vw: int,
    vh: int,
    ocr_fn: Callable[[np.ndarray], Tuple[Optional[List[Any]], Any]],
    num_samples: int = 12,
) -> Optional[Dict[str, Any]]:
    """
    Sample up to `num_samples` timestamps across a wide lower candidate band and run OCR to lock
    the exact vertical baseline(s) of real centered CJK dialogue (rejecting UI status panels and
    corner watermarks). Returns None if < 3 verified dialogue frames are found.
    """
    from backend.hardsub_detector import _extract_roi_gray, _select_sample_timestamps

    is_portrait = vh > vw
    min_y0 = 50.0 if is_portrait else 60.0
    y0_frac = 0.52 if is_portrait else 0.60
    y1_frac = 0.98 if is_portrait else 0.99

    crop_y = max(0, int(round(vh * y0_frac / 2.0) * 2))
    crop_y1 = min(vh, int(round(vh * y1_frac / 2.0) * 2))
    crop_h = max(32, ((crop_y1 - crop_y) // 2) * 2)

    target_w = max(32, (min(vw, 960) // 2) * 2)
    target_h = max(32, (int(round(crop_h * (target_w / float(max(1, vw))))) // 2) * 2)
    eff_dur = max(2000, int(duration_ms))
    eff_samples = max(4, min(16, int(num_samples)))
    timestamps = _select_sample_timestamps(eff_dur, cues=None, num_samples=eff_samples)

    x0_frac, x1_frac = 0.04, 0.96
    cx = max(0, (int(round(vw * x0_frac)) // 2) * 2)
    cw = max(32, min(vw - cx, (int(round(vw * (x1_frac - x0_frac))) // 2) * 2))
    sx0 = max(0, int(round(target_w * x0_frac)))
    sx1 = max(sx0 + 16, min(target_w, int(round(target_w * x1_frac))))

    max_workers = min(6, max(2, os.cpu_count() or 2), len(timestamps))
    sample_events: List[SubtitleEvent] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [
            pool.submit(_extract_roi_gray, FFMPEG_EXE, video_path, ts, crop_y, crop_h, target_w, target_h)
            for ts in timestamps
        ]
        for idx, fut in enumerate(futs):
            cancellation.check_cancelled()
            arr = fut.result()
            if arr is None:
                continue
            gray = np.clip(arr, 0, 255).astype(np.uint8)[:, sx0:sx1]
            t_ms = int(round(timestamps[idx] * 1000.0))
            sample_events.append(
                SubtitleEvent(
                    start_ms=t_ms,
                    end_ms=t_ms + 500,
                    best_frame=gray,
                    best_score=1.0,
                    stroke_bbox=None,
                )
            )

    if len(sample_events) < 3:
        return None

    ocr_samples = ocr_events_concat_batch(
        sample_events,
        ocr_fn=ocr_fn,
        roi_px=(cx, crop_y, cw, crop_h),
        video_wh=(vw, vh),
        batch_size=6,
        max_canvas_height=1080,
        min_text_height=24,
        conf_threshold=0.65,
    )

    y1s: List[float] = []
    y2s: List[float] = []
    ycs: List[float] = []
    hs: List[float] = []
    verified_frames = 0

    for item in ocr_samples:
        frame_ok = False
        for b in item.get("boxes") or []:
            txt = str(b.get("text") or "").strip()
            score = float(b.get("score") or 0.0)
            bp = b.get("box_pct") or {}
            if score < 0.65 or not txt:
                continue
            if _OCR_PURE_ASCII_NUM_RE.match(txt) and not _CJK_CHAR_RE.search(txt):
                continue
            # Reject UI/status panels & watermark tokens when measuring subtitle baseline
            stripped = _OCR_UI_STATUS_RE.sub(" ", txt)
            stripped = _OCR_WATERMARK_TOKEN_RE.sub(" ", stripped)
            if len(_CJK_CHAR_RE.findall(stripped)) < 2:
                continue
            if len(_CJK_CHAR_RE.findall(txt)) < 2:
                continue
            x_pct = float(bp.get("x_pct", 0.0))
            y_pct = float(bp.get("y_pct", 0.0))
            w_pct = float(bp.get("w_pct", 0.0))
            h_pct = float(bp.get("h_pct", 0.0))
            xc = x_pct + w_pct * 0.5
            if not (0.15 <= xc / 100.0 <= 0.85) or h_pct < 1.2 or h_pct > 20.0:
                continue
            y1s.append(y_pct)
            y2s.append(y_pct + h_pct)
            ycs.append(y_pct + h_pct * 0.5)
            hs.append(h_pct)
            frame_ok = True
        if frame_ok:
            verified_frames += 1

    if verified_frames < 3 or len(y1s) < 3:
        return None

    y1_p05 = float(np.percentile(y1s, 5))
    y2_p95 = float(np.percentile(y2s, 95))
    med_yc = float(np.median(ycs))
    med_h = float(np.median(hs))

    if y2_p95 - y1_p05 <= 12.0:
        raw_y0 = max(min_y0, y1_p05 - 2.4)
        raw_y1 = min(99.5, y2_p95 + 2.4)
        band_h = max(9.5, min(15.5, raw_y1 - raw_y0))
    else:
        shift_min_y0 = 48.0 if is_portrait else 58.0
        min_y0 = shift_min_y0
        raw_y0 = max(shift_min_y0, y1_p05 - 2.2)
        raw_y1 = min(99.5, y2_p95 + 2.2)
        band_h = max(12.0, min(22.0, raw_y1 - raw_y0))

    center_y = (raw_y0 + raw_y1) * 0.5
    roi_y0 = max(min_y0, round(center_y - band_h * 0.5, 1))
    roi_y1 = min(99.5, round(roi_y0 + band_h, 1))
    roi_y0 = max(min_y0, round(roi_y1 - band_h, 1))

    return {
        "roi": {
            "x_pct": 4.0,
            "y_pct": roi_y0,
            "w_pct": 92.0,
            "h_pct": round(max(9.5, roi_y1 - roi_y0), 1),
        },
        "y1_pct": round(y1_p05, 2),
        "y2_pct": round(y2_p95, 2),
        "med_yc_pct": round(med_yc, 2),
        "med_h_pct": round(med_h, 2),
        "verified_frames": verified_frames,
    }


# ---------------------------------------------------------------------------
# Step 4 & 5: Watermark Filter, Duplicate Merge, Post-Processing, QA Report
# ---------------------------------------------------------------------------


def _norm_text_for_match(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text or ""), flags=re.UNICODE).casefold()


def filter_static_watermarks(
    cues: List[Dict[str, Any]],
    total_dur_ms: int = 0,
    max_persist_ratio: float = 0.40,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Drop static watermark / corner logo cues whose normalized text + coarse spatial box
    persists across >40% of events or video duration.
    """
    if len(cues) < 6:
        return list(cues), 0

    groups: Dict[Tuple[str, int, int], List[int]] = {}
    for idx, c in enumerate(cues):
        norm = _norm_text_for_match(c.get("source_text", ""))
        if not norm:
            continue
        box = c.get("box_pct") or {}
        # Coarse 4% spatial bucket
        bx = int(round(float(box.get("x_pct", 50.0)) / 4.0))
        by = int(round(float(box.get("y_pct", 85.0)) / 4.0))
        groups.setdefault((norm, bx, by), []).append(idx)

    drop_indices = set()
    n_total = len(cues)
    for (_, _, _), idxs in groups.items():
        count_ratio = len(idxs) / float(n_total)
        dur_sum = sum(max(0, int(cues[i]["end_ms"]) - int(cues[i]["start_ms"])) for i in idxs)
        dur_ratio = (dur_sum / float(total_dur_ms)) if total_dur_ms > 0 else 0.0
        if count_ratio > max_persist_ratio or dur_ratio > max_persist_ratio:
            drop_indices.update(idxs)

    kept = [c for i, c in enumerate(cues) if i not in drop_indices]
    return kept, len(drop_indices)


_OCR_UI_STATUS_RE = re.compile(
    r"(?:[【「『\[][^】」』\]]{0,32}(?:精神|魅力|力量|敏捷|灵性值|生命值|属性值|超凡技能|使用次数)[^】」』\]]{0,24}[】」』\]J丁]?|"
    r"(?:精神|魅力|力量|敏捷|灵性值|生命值|属性值|超凡技能|使用次数)\s*[:：]\s*[0-9A-Za-z\+\-\.]{1,10}[】」』\]J丁]?)"
)
_OCR_WATERMARK_TOKEN_RE = re.compile(
    r"(?:^|\s)(?:Sta[l1]?R/?|Stag|Stu|taR|Sto|HP|UW|LDI|L\d{1,2}|QWERTY[A-Z]*|ASDFGH[A-Z]*|ZXCVBN[A-Z]*|符\d{2,4}|\d{2,3})(?=\s|$)",
    re.IGNORECASE,
)
_OCR_PURE_ASCII_NUM_RE = re.compile(r"^[A-Za-z0-9_\-\.\,\:\;\!\?\+\=\/\(\)\[\]\s]+$")
_OCR_COMMON_TYPOS: Tuple[Tuple[str, str], ...] = (
    ("户体", "尸体"),
    ("允换", "兑换"),
    ("韩诚", "韩城"),
    ("王若子", "王若梓"),
    ("极月水晶", "极越水晶"),
    ("己经", "已经"),
    ("自已", "自己"),
    ("什幺", "什么"),
    ("没冇", "没有"),
    ("这祥", "这样"),
    ("那祥", "那样"),
    ("时侯", "时候"),
    ("知通", "知道"),
)


def _strip_unmatched_brackets(text: str) -> str:
    """Strip stray leading closing brackets or trailing opening brackets left behind after UI removal."""
    s = text
    pairs = (("【", "】"), ("「", "」"), ("『", "』"), ("[", "]"))
    for opener, closer in pairs:
        while s.startswith(closer) and opener not in s:
            s = s[1:].lstrip()
        while s.endswith(opener) and closer not in s:
            s = s[:-1].rstrip()
    return s


def filter_boxes_and_rebuild_text(
    cues: List[Dict[str, Any]],
    total_dur_ms: int = 0,
    baseline_info: Optional[Dict[str, Any]] = None,
    max_persist_ratio: float = 0.25,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Surgical box-level watermark and spatial outlier filtering for cues carrying `boxes`:
      Pass A: Discover static watermark boxes appearing across >25% of cues/duration
              (>= 6 occurrences) and strip them even when real dialogue shares the same frame.
      Pass B: On multi-box frames, drop UI/pure-ASCII boxes, tiny far-off-baseline boxes,
              and short corner labels when centered dialogue is present.
    Legacy cues without `boxes` pass through untouched.
    """
    stats = {"box_watermarks_removed": 0, "spatial_outliers_removed": 0}
    if not cues:
        return [], stats

    has_any_boxes = any(isinstance(c.get("boxes"), list) and len(c["boxes"]) > 0 for c in cues)
    if not has_any_boxes:
        return [dict(c) for c in cues], stats

    # Pass A: box-level static watermark auto-discovery
    watermark_keys: set[Tuple[str, int, int]] = set()
    if len(cues) >= 8:
        bucket_cues: Dict[Tuple[str, int, int], Dict[int, int]] = {}
        for c_idx, c in enumerate(cues):
            dur = max(0, int(c.get("end_ms", 0)) - int(c.get("start_ms", 0)))
            for b in c.get("boxes") or []:
                norm = _norm_text_for_match(b.get("text", ""))
                bp = b.get("box_pct") or {}
                if not norm:
                    continue
                bx = int(round(float(bp.get("x_pct", 50.0)) / 4.0))
                by = int(round(float(bp.get("y_pct", 85.0)) / 4.0))
                bucket_cues.setdefault((norm, bx, by), {})[c_idx] = dur

        n_total = float(len(cues))
        for key, cue_map in bucket_cues.items():
            if len(cue_map) < 6:
                continue
            count_ratio = len(cue_map) / n_total
            dur_sum = sum(cue_map.values())
            dur_ratio = (dur_sum / float(total_dur_ms)) if total_dur_ms > 0 else 0.0
            if count_ratio > max_persist_ratio or dur_ratio > max_persist_ratio:
                watermark_keys.add(key)

    after_wm: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    for c in cues:
        raw_boxes = c.get("boxes")
        if not isinstance(raw_boxes, list) or not raw_boxes:
            after_wm.append((c, []))
            continue
        kept_b: List[Dict[str, Any]] = []
        for b in raw_boxes:
            norm = _norm_text_for_match(b.get("text", ""))
            bp = b.get("box_pct") or {}
            key = (
                norm,
                int(round(float(bp.get("x_pct", 50.0)) / 4.0)),
                int(round(float(bp.get("y_pct", 85.0)) / 4.0)),
            )
            if norm and key in watermark_keys:
                stats["box_watermarks_removed"] += 1
                continue
            kept_b.append(b)
        if not kept_b:
            # All boxes on this cue were static watermarks
            continue
        after_wm.append((c, kept_b))

    # Determine dominant subtitle vertical baseline (med_yc, med_h)
    med_yc: Optional[float] = None
    med_h: Optional[float] = None
    if isinstance(baseline_info, dict) and baseline_info.get("med_yc_pct") is not None:
        med_yc = float(baseline_info["med_yc_pct"])
        med_h = max(1.5, float(baseline_info.get("med_h_pct") or 5.0))
    else:
        ycs: List[float] = []
        hs: List[float] = []
        for _c, boxes in after_wm:
            for b in boxes:
                txt = str(b.get("text") or "")
                if len(_CJK_CHAR_RE.findall(txt)) < 2:
                    continue
                bp = b.get("box_pct") or {}
                h = float(bp.get("h_pct", 0.0))
                y = float(bp.get("y_pct", 0.0))
                if h >= 1.2:
                    ycs.append(y + h * 0.5)
                    hs.append(h)
        if ycs:
            med_yc = float(np.median(ycs))
            med_h = max(1.5, float(np.median(hs)))

    # Pass B: spatial baseline, UI/ASCII, and corner short label outlier rejection
    out_cues: List[Dict[str, Any]] = []
    for c, boxes in after_wm:
        if not boxes:
            # Legacy cue without boxes metadata
            out_cues.append(dict(c))
            continue

        surviving = list(boxes)
        if len(surviving) >= 2:
            # (a) Drop UI status panels and pure ASCII/numeric boxes
            step_a: List[Dict[str, Any]] = []
            for b in surviving:
                txt = str(b.get("text") or "").strip()
                if _OCR_PURE_ASCII_NUM_RE.match(txt) and not _CJK_CHAR_RE.search(txt):
                    stats["spatial_outliers_removed"] += 1
                    continue
                if _OCR_UI_STATUS_RE.search(txt):
                    stripped = _OCR_WATERMARK_TOKEN_RE.sub(" ", _OCR_UI_STATUS_RE.sub(" ", txt))
                    if not _CJK_CHAR_RE.search(stripped):
                        stats["spatial_outliers_removed"] += 1
                        continue
                step_a.append(b)
            surviving = step_a

        if len(surviving) >= 2 and med_yc is not None and med_h is not None:
            # (b) Drop tiny boxes far off the subtitle baseline
            dy_limit = max(4.5, 1.8 * med_h)
            step_b: List[Dict[str, Any]] = []
            dropped_b = 0
            for b in surviving:
                bp = b.get("box_pct") or {}
                h = float(bp.get("h_pct", 0.0))
                yc = float(bp.get("y_pct", 0.0)) + h * 0.5
                if abs(yc - med_yc) > dy_limit and h < 0.60 * med_h:
                    dropped_b += 1
                    continue
                step_b.append(b)
            if step_b:
                surviving = step_b
                stats["spatial_outliers_removed"] += dropped_b

        if len(surviving) >= 2:
            # (c) Drop corner short labels when at least one centered CJK dialogue box remains
            has_centered_dialogue = any(
                (16.0 <= float((b.get("box_pct") or {}).get("x_pct", 0.0)) + float((b.get("box_pct") or {}).get("w_pct", 0.0)) * 0.5 <= 84.0)
                and len(_CJK_CHAR_RE.findall(str(b.get("text") or ""))) >= 2
                for b in surviving
            )
            if has_centered_dialogue:
                step_c: List[Dict[str, Any]] = []
                for b in surviving:
                    bp = b.get("box_pct") or {}
                    xc = float(bp.get("x_pct", 50.0)) + float(bp.get("w_pct", 0.0)) * 0.5
                    norm = _norm_text_for_match(b.get("text", ""))
                    if (xc < 16.0 or xc > 84.0) and len(norm) <= 6:
                        stats["spatial_outliers_removed"] += 1
                        continue
                    step_c.append(b)
                if step_c:
                    surviving = step_c

        if not surviving:
            continue

        # Rebuild cue text, confidence, and union box_pct via process_same_line (scale % by 10x
        # so process_same_line's min line-height floor of 8px doesn't merge separate lines).
        dt_boxes = []
        rec_texts = []
        rec_scores = []
        for b in surviving:
            bp = b.get("box_pct") or {}
            x1 = float(bp.get("x_pct", 0.0)) * 10.0
            y1 = float(bp.get("y_pct", 0.0)) * 10.0
            x2 = x1 + float(bp.get("w_pct", 0.0)) * 10.0
            y2 = y1 + float(bp.get("h_pct", 0.0)) * 10.0
            dt_boxes.append([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])
            rec_texts.append(str(b.get("text") or ""))
            rec_scores.append(float(b.get("score") or 0.8))

        rebuilt_text, rebuilt_conf, union_s = process_same_line(dt_boxes, rec_texts, rec_scores)
        if not rebuilt_text or union_s is None:
            continue
        ux1, uy1, ux2, uy2 = (v / 10.0 for v in union_s)
        nc = dict(c)
        nc["source_text"] = rebuilt_text
        nc["ocr_confidence"] = round(rebuilt_conf, 3)
        nc["box_pct"] = {
            "x_pct": round(max(0.0, min(100.0, ux1)), 2),
            "y_pct": round(max(0.0, min(100.0, uy1)), 2),
            "w_pct": round(max(0.5, min(100.0, ux2 - ux1)), 2),
            "h_pct": round(max(0.5, min(100.0, uy2 - uy1)), 2),
        }
        nc["boxes"] = surviving
        out_cues.append(nc)

    return out_cues, stats


def clean_ocr_subtitle_text(text: str) -> str:
    """
    Strip UI/status-panel overlays, watermark tokens, pure-ASCII/numeric noise,
    and fix common Chinese OCR near-glyph misreads while preserving dialogue.
    If multi-line OCR captured UI text above the subtitle baseline, keeps the
    cleanest dialogue baseline line(s).
    """
    raw = str(text or "").strip()
    if not raw:
        return ""

    raw_lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    cleaned_lines: List[str] = []
    for ln in raw_lines:
        s = _OCR_UI_STATUS_RE.sub(" ", ln)
        s = _OCR_WATERMARK_TOKEN_RE.sub(" ", s)
        # Strip stray leading/trailing ASCII watermark fragments glued to CJK (e.g. "StaR幽暗生物...")
        s = re.sub(r"^(?:Sta[l1]?R|Stag|Sto|taR|HP|UW|L\d+)\s*", "", s)
        s = re.sub(r"\s*(?:Sta[l1]?R|Stag|Stu|LDI|L\d+)/?$", "", s)
        for bad, good in _OCR_COMMON_TYPOS:
            if bad in s:
                s = s.replace(bad, good)
        s = _strip_unmatched_brackets(re.sub(r"\s+", " ", s).strip(" /|"))
        if not s:
            continue
        if _OCR_PURE_ASCII_NUM_RE.match(s) and not _CJK_CHAR_RE.search(s):
            continue
        cleaned_lines.append(s)

    if not cleaned_lines:
        return ""
    # If multiple lines remain and the last line (baseline) is dialogue while upper line looks like stat/UI
    if len(cleaned_lines) >= 2:
        bottom = cleaned_lines[-1]
        if len(_CJK_CHAR_RE.findall(bottom)) >= 3:
            kept_lines = [
                ln for ln in cleaned_lines[:-1]
                if not re.search(r"(?:精神|魅力|力量|敏捷|灵性值|属性值|超凡技|使用次数)\s*[:：]", ln)
            ]
            kept_lines.append(bottom)
            cleaned_lines = kept_lines
    return "\n".join(cleaned_lines).strip()


def merge_adjacent_similar_cues(
    cues: List[Dict[str, Any]],
    sim_threshold: float = 0.85,
    max_gap_ms: int = 1800,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Merge consecutive cues when:
      - Normalized text similarity >= sim_threshold and gap <= max_gap_ms
        (guarding against merging distinct short <=2-char exclamations separated by >700ms).
      - Fade-in / fade-out containment: short fragment is a prefix/suffix/substring (>=40% length)
        of the adjacent longer cue within gap <= 450ms (when shorter cue <= 750ms or gap <= 100ms),
        always keeping the longer text.
    """
    if not cues:
        return [], 0

    ordered = sorted(cues, key=lambda c: (int(c["start_ms"]), int(c["end_ms"])))
    merged: List[Dict[str, Any]] = [dict(ordered[0])]
    merge_count = 0

    for cur in ordered[1:]:
        prev = merged[-1]
        gap = int(cur["start_ms"]) - int(prev["end_ms"])
        a = _norm_text_for_match(prev.get("source_text", ""))
        b = _norm_text_for_match(cur.get("source_text", ""))
        sim = 1.0 if (a and a == b) else (SequenceMatcher(None, a, b).ratio() if a and b else 0.0)

        short_excl_block = len(a) <= 2 and len(b) <= 2 and gap > 700
        sim_merge = (not short_excl_block) and gap <= max_gap_ms and sim >= sim_threshold

        containment_merge = False
        prefer_longer = False
        if (not sim_merge) and a and b and gap <= 450:
            prev_dur = max(0, int(prev["end_ms"]) - int(prev["start_ms"]))
            cur_dur = max(0, int(cur["end_ms"]) - int(cur["start_ms"]))
            if len(a) <= len(b):
                short_s, long_s, shorter_dur = a, b, prev_dur
            else:
                short_s, long_s, shorter_dur = b, a, cur_dur
            if (
                len(short_s) >= 2
                and (len(short_s) / float(max(1, len(long_s)))) >= 0.40
                and (long_s.startswith(short_s) or long_s.endswith(short_s) or (len(short_s) >= 3 and short_s in long_s))
                and (shorter_dur <= 750 or gap <= 100)
            ):
                containment_merge = True
                prefer_longer = True

        if sim_merge or containment_merge:
            prev["end_ms"] = max(int(prev["end_ms"]), int(cur["end_ms"]))
            p_conf = float(prev.get("ocr_confidence", 0.8))
            c_conf = float(cur.get("ocr_confidence", 0.8))
            if prefer_longer:
                if (len(b), c_conf) > (len(a), p_conf):
                    prev["source_text"] = cur["source_text"]
                    prev["ocr_confidence"] = c_conf
            elif (c_conf, len(b)) > (p_conf, len(a)):
                prev["source_text"] = cur["source_text"]
                prev["ocr_confidence"] = c_conf
            # Keep representative box (union)
            pb = prev.get("box_pct")
            cb = cur.get("box_pct")
            if pb and cb:
                x1 = min(pb["x_pct"], cb["x_pct"])
                y1 = min(pb["y_pct"], cb["y_pct"])
                x2 = max(pb["x_pct"] + pb["w_pct"], cb["x_pct"] + cb["w_pct"])
                y2 = max(pb["y_pct"] + pb["h_pct"], cb["y_pct"] + cb["h_pct"])
                prev["box_pct"] = {
                    "x_pct": round(x1, 2),
                    "y_pct": round(y1, 2),
                    "w_pct": round(x2 - x1, 2),
                    "h_pct": round(y2 - y1, 2),
                }
            merge_count += 1
        else:
            merged.append(dict(cur))

    return merged, merge_count


def is_garbage_subtitle(text: str, duration_ms: int, min_dur_ms: int = 250) -> bool:
    """Return True for garbage cues (<250ms, punctuation-only, pure short ASCII/digits, or repeated char noise)."""
    if duration_ms < min_dur_ms:
        return True
    cleaned = str(text or "").strip()
    if not cleaned:
        return True
    if _PUNCT_ONLY_RE.match(cleaned):
        return True
    norm = _norm_text_for_match(cleaned)
    if not norm:
        return True
    if _REPEAT_CHAR_RE.match(norm):
        return True
    # Pure digits or tiny ASCII watermark tokens (e.g. "01", "110", "HP", "StaR", "QWERTYUIOP")
    if _OCR_PURE_ASCII_NUM_RE.match(cleaned) and not _CJK_CHAR_RE.search(cleaned):
        if norm.isdigit() or len(norm) <= 4 or re.search(r"qwerty|asdfgh|zxcvbn|star|stal", norm):
            return True
    return False


def postprocess_cues(
    cues: List[Dict[str, Any]],
    min_dur_ms: int = 250,
    default_voice: str = "BV074_streaming",
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Shared post-processing for both Mode 1 (Hardsub OCR) and Mode 2 (Audio ASR):
      1. Drop garbage cues (<250ms, repeated single char, punctuation-only).
      2. Enforce strictly non-overlapping timestamps.
      3. Normalize standard CineWeave cue schema while preserving optional `box_pct` & `ocr_confidence`.
    """
    ordered = sorted(cues, key=lambda c: (int(c.get("start_ms", 0)), int(c.get("end_ms", 0))))
    filtered: List[Dict[str, Any]] = []
    dropped_garbage = 0
    overlaps_fixed = 0

    for c in ordered:
        st = max(0, int(c.get("start_ms", 0)))
        en = max(st, int(c.get("end_ms", st)))
        txt = str(c.get("source_text", "")).strip()
        if is_garbage_subtitle(txt, en - st, min_dur_ms=min_dur_ms):
            dropped_garbage += 1
            continue
        item = dict(c)
        item["start_ms"] = st
        item["end_ms"] = en
        item["source_text"] = txt
        filtered.append(item)

    # Enforce strict non-overlapping timestamps
    cleaned: List[Dict[str, Any]] = []
    for item in filtered:
        if cleaned:
            prev = cleaned[-1]
            if item["start_ms"] < prev["end_ms"]:
                overlaps_fixed += 1
                if item["start_ms"] - prev["start_ms"] >= min_dur_ms:
                    prev["end_ms"] = item["start_ms"]
                else:
                    item["start_ms"] = prev["end_ms"]
                    if item["end_ms"] - item["start_ms"] < min_dur_ms:
                        item["end_ms"] = item["start_ms"] + min_dur_ms
        cleaned.append(item)

    out: List[Dict[str, Any]] = []
    for idx, c in enumerate(cleaned, 1):
        entry: Dict[str, Any] = {
            "id": c.get("id") or f"cue-{idx:05d}",
            "index": idx,
            "start_ms": int(c["start_ms"]),
            "end_ms": int(c["end_ms"]),
            "source_text": c["source_text"],
            "translated_text": str(c.get("translated_text") or "").strip(),
            "speaker": str(c.get("speaker") or ""),
            "voice_type": str(c.get("voice_type") or default_voice),
            "tts_audio_url": c.get("tts_audio_url"),
            "tts_duration_ms": int(c.get("tts_duration_ms") or 0),
            "tts_speed": float(c.get("tts_speed") or 1.0),
            "volume": float(c.get("volume") or 1.0),
        }
        if c.get("box_pct") is not None:
            entry["box_pct"] = c["box_pct"]
        if c.get("ocr_confidence") is not None:
            entry["ocr_confidence"] = c["ocr_confidence"]
        out.append(entry)

    return out, {"dropped_garbage": dropped_garbage, "overlaps_fixed": overlaps_fixed}


def build_qa_report(
    cues: Sequence[Dict[str, Any]],
    total_dur_ms: int = 0,
    long_gap_ms: int = 10_000,
    max_cps: float = 25.0,
) -> Dict[str, Any]:
    """
    Build QA report flagging:
      - Long gaps (>= 10s by default) suspected of dropped lines.
      - Fast cues (> 25 chars/sec reading speed).
    """
    long_gaps: List[Dict[str, Any]] = []
    fast_cues: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    cps_values: List[float] = []
    prev_end = 0

    for c in cues:
        st = int(c.get("start_ms", 0))
        en = max(st + 1, int(c.get("end_ms", st + 1)))
        txt = str(c.get("translated_text") or c.get("source_text") or "").strip()
        gap = st - prev_end
        if prev_end > 0 and gap >= long_gap_ms:
            gap_item = {
                "start_ms": prev_end,
                "end_ms": st,
                "gap_sec": round(gap / 1000.0, 1),
                "before_index": c.get("index"),
            }
            long_gaps.append(gap_item)
            issues.append(
                {
                    "ms": prev_end,
                    "reason": f"Khoảng trống {gap_item['gap_sec']}s trước câu #{c.get('index')} (nghi rớt lời)",
                }
            )
        dur_s = max(0.05, (en - st) / 1000.0)
        char_len = len(re.sub(r"\s+", "", txt))
        cps = char_len / dur_s
        cps_values.append(cps)
        if cps > max_cps:
            fast_item = {
                "index": c.get("index"),
                "ms": st,
                "cps": round(cps, 1),
                "chars": char_len,
                "dur_sec": round(dur_s, 2),
            }
            fast_cues.append(fast_item)
            if len(fast_cues) <= 50:
                issues.append(
                    {
                        "ms": st,
                        "reason": f"Câu #{c.get('index')} quá nhanh ({fast_item['cps']} ký tự/giây > {int(max_cps)})",
                    }
                )
        prev_end = max(prev_end, en)

    if total_dur_ms > 0 and prev_end > 0 and (total_dur_ms - prev_end) >= long_gap_ms:
        tail_sec = round((total_dur_ms - prev_end) / 1000.0, 1)
        long_gaps.append({"start_ms": prev_end, "end_ms": total_dur_ms, "gap_sec": tail_sec, "before_index": None})

    low_conf_count = sum(
        1
        for c in cues
        if c.get("ocr_confidence") is not None and float(c.get("ocr_confidence", 1.0)) < 0.72
    )

    return {
        "total_cues": len(cues),
        "long_gaps": long_gaps[:50],
        "long_gap_count": len(long_gaps),
        "fast_cues": fast_cues[:50],
        "fast_cue_count": len(fast_cues),
        "low_conf_count": low_conf_count,
        "max_cps": round(max(cps_values), 1) if cps_values else 0.0,
        "avg_cps": round(float(np.mean(cps_values)), 1) if cps_values else 0.0,
        "issues": issues[:100],
    }


def cues_to_srt(cues: Sequence[Dict[str, Any]]) -> str:
    """Serialize normalized cues to standard SRT format."""
    def _fmt(ms: int) -> str:
        ms = max(0, int(ms))
        hh = ms // 3_600_000
        mm = (ms % 3_600_000) // 60_000
        ss = (ms % 60_000) // 1_000
        rem = ms % 1_000
        return f"{hh:02d}:{mm:02d}:{ss:02d},{rem:03d}"

    blocks: List[str] = []
    for idx, c in enumerate(cues, 1):
        txt = str(c.get("source_text") or "").strip()
        blocks.append(f"{idx}\n{_fmt(int(c['start_ms']))} --> {_fmt(int(c['end_ms']))}\n{txt}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


# ---------------------------------------------------------------------------
# FFmpeg Chunk Pipe + Per-Chunk Checkpoint Pipeline
# ---------------------------------------------------------------------------


_HWACCEL_STATE: Dict[str, Any] = {"checked": False, "method": None, "disabled": False}
_HWACCEL_LOCK = threading.Lock()


def _detect_ffmpeg_hwaccel() -> Optional[str]:
    """Detect a fast FFmpeg hardware decode backend (Windows d3d11va) once per process."""
    with _HWACCEL_LOCK:
        if _HWACCEL_STATE["disabled"]:
            return None
        if _HWACCEL_STATE["checked"]:
            return _HWACCEL_STATE["method"]
        _HWACCEL_STATE["checked"] = True
        if os.name == "nt":
            try:
                res = subprocess.run(
                    [FFMPEG_EXE, "-hide_banner", "-hwaccels"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=_CREATE_NO_WINDOW,
                )
                hw_out = (res.stdout or "").lower()
                if "d3d11va" in hw_out:
                    _HWACCEL_STATE["method"] = "d3d11va"
                elif "dxva2" in hw_out:
                    _HWACCEL_STATE["method"] = "dxva2"
            except Exception:
                _HWACCEL_STATE["method"] = None
        return _HWACCEL_STATE["method"]


def _stream_roi_gray_frames(
    video_path: Path,
    start_sec: float,
    duration_sec: float,
    roi_px: Tuple[int, int, int, int],
    out_wh: Tuple[int, int],
    fps: float = 4.0,
    accurate_seek: bool = False,
    allow_hwaccel: bool = True,
    ffmpeg_threads: int = 2,
    process_priority: str = "normal",
) -> Iterable[Tuple[int, np.ndarray]]:
    """
    Stream grayscale ROI frames directly from FFmpeg pipe without temp images on disk.
    Uses Windows GPU hardware decode (d3d11va) when available with instant CPU fallback,
    drains stderr in a background daemon thread, checks exit code on normal EOF, and
    supports hybrid accurate seeking as a retry fallback.
    """
    hw_method = _detect_ffmpeg_hwaccel() if allow_hwaccel else None
    if hw_method:
        yielded_any = False
        try:
            for item in _stream_roi_gray_frames_impl(
                video_path, start_sec, duration_sec, roi_px, out_wh,
                fps=fps, accurate_seek=accurate_seek, hwaccel=hw_method,
                ffmpeg_threads=ffmpeg_threads, process_priority=process_priority,
            ):
                yielded_any = True
                yield item
            if yielded_any:
                return
        except cancellation.TaskCancelled:
            raise
        except Exception as hw_err:
            if yielded_any:
                raise
            print(f"[HardsubOCR] FFmpeg hwaccel ({hw_method}) failed, falling back to CPU: {hw_err}")
        with _HWACCEL_LOCK:
            _HWACCEL_STATE["disabled"] = True

    yield from _stream_roi_gray_frames_impl(
        video_path, start_sec, duration_sec, roi_px, out_wh,
        fps=fps, accurate_seek=accurate_seek, hwaccel=None,
        ffmpeg_threads=ffmpeg_threads, process_priority=process_priority,
    )


def _stream_roi_gray_frames_impl(
    video_path: Path,
    start_sec: float,
    duration_sec: float,
    roi_px: Tuple[int, int, int, int],
    out_wh: Tuple[int, int],
    fps: float = 4.0,
    accurate_seek: bool = False,
    hwaccel: Optional[str] = None,
    ffmpeg_threads: int = 2,
    process_priority: str = "normal",
) -> Iterable[Tuple[int, np.ndarray]]:
    from backend.hardware_profile import get_subprocess_creation_flags

    cx, cy, cw, ch = roi_px
    out_w, out_h = out_wh
    eff_start = max(0.0, float(start_sec))
    eff_dur = max(0.2, float(duration_sec))
    vf = f"fps={fps},crop={cw}:{ch}:{cx}:{cy},scale={out_w}:{out_h}:flags=fast_bilinear"

    cmd = [
        FFMPEG_EXE,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(max(1, int(ffmpeg_threads))),
    ]
    if hwaccel:
        cmd.extend(["-hwaccel", hwaccel])
    else:
        cmd.extend(["-flags2", "fast"])
    if accurate_seek and eff_start > 0.0:
        pre_ss = max(0.0, eff_start - 5.0)
        post_ss = max(0.0, eff_start - pre_ss)
        cmd.extend([
            "-ss", f"{pre_ss:.3f}",
            "-i", str(video_path),
            "-ss", f"{post_ss:.3f}",
            "-t", f"{eff_dur:.3f}",
        ])
    else:
        cmd.extend([
            "-ss", f"{eff_start:.3f}",
            "-t", f"{eff_dur:.3f}",
            "-i", str(video_path),
        ])
    cmd.extend([
        "-an", "-sn", "-dn",
        "-vf", vf,
        "-f", "rawvideo",
        "-pix_fmt", "gray",
        "-",
    ])

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=get_subprocess_creation_flags(process_priority, no_window=True),
    )
    stderr_buf = bytearray()

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                chunk = proc.stderr.read(4096)
                if not chunk:
                    break
                stderr_buf.extend(chunk)
                if len(stderr_buf) > 8192:
                    del stderr_buf[:-8192]
        except Exception:
            pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    frame_bytes = out_w * out_h
    idx = 0
    stopped_early = False
    try:
        assert proc.stdout is not None
        while True:
            cancellation.check_cancelled()
            buf = proc.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            arr = np.frombuffer(buf, dtype=np.uint8).reshape((out_h, out_w)).copy()
            yield idx, arr
            idx += 1
    except BaseException:
        stopped_early = True
        raise
    finally:
        if proc.stdout:
            try:
                proc.stdout.close()
            except Exception:
                pass
        rc: Optional[int] = None
        if stopped_early:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
            except Exception:
                pass
        else:
            try:
                rc = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    rc = proc.wait(timeout=2)
                except Exception:
                    rc = -1
        err_thread.join(timeout=2)
        if proc.stderr:
            try:
                proc.stderr.close()
            except Exception:
                pass
        if (not stopped_early) and rc is not None and rc != 0:
            stderr_tail = bytes(stderr_buf).decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"FFmpeg hardsub pipe failed (rc={rc}): {stderr_tail}")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def extract_hardsub_cues(
    video_path: Path,
    roi: Optional[Dict[str, Any]] = None,
    fps: float = 4.0,
    chunk_sec: int = 180,
    batch_size: int = 8,
    iou_threshold: float = 0.82,
    conf_threshold: float = 0.55,
    max_workers: Optional[int] = None,
    resume: bool = True,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ocr_engine: Optional[Any] = None,
    max_duration_sec: Optional[float] = None,
    chunk_overlap_sec: float = 1.5,
    enable_ocr_roi_calibration: bool = True,
    retry_low_conf: bool = True,
    retry_threshold: float = 0.75,
    max_chunk_retries: int = 2,
) -> Dict[str, Any]:
    """
    Full Mode-1 offline Hardsub OCR extractor (v4.4+) with GPU auto-detect (FFmpeg d3d11va +
    RapidOCR CUDA/DirectML), parallel CPU ONNX pool, static-frame fast-path event detection,
    OCR-verified Auto-ROI calibration, bounded-canvas Concat-Batch OCR, and atomic checkpoints.
    """
    from backend.hardsub_detector import _probe_video_info

    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video: {video_path}")

    # Verify OCR dependency early and apply 5-tier Hardware Profile settings.
    from backend.hardware_profile import get_active_hardware_profile
    hw_cfg = get_active_hardware_profile()["config"]
    hw_allow_gpu = bool(hw_cfg.get("ocr_allow_gpu", True))
    hw_allow_decode = bool(hw_cfg.get("ocr_hwaccel_decode", True))
    hw_ffmpeg_threads = int(hw_cfg.get("ocr_ffmpeg_threads") or 2)
    hw_priority = str(hw_cfg.get("process_priority") or "normal")
    hw_cpu_engines = max(1, int(hw_cfg.get("ocr_cpu_engines") or 2))
    hw_intra_threads = max(1, int(hw_cfg.get("ocr_intra_threads") or 4))

    gpu_provider = (_detect_ocr_gpu_provider() if hw_allow_gpu else None) if ocr_engine is None else None
    cpu_cnt = os.cpu_count() or 2
    use_cpu_pool = (
        ocr_engine is None
        and gpu_provider is None
        and hw_cpu_engines >= 2
        and cpu_cnt >= 4
        and (max_workers is None or int(max_workers) >= 2)
    )
    if use_cpu_pool:
        per_engine_threads = max(1, min(hw_intra_threads, max(2, cpu_cnt // hw_cpu_engines)))
        ocr_pool: "queue.Queue[Any]" = queue.Queue()
        for _ in range(hw_cpu_engines):
            ocr_pool.put(_create_rapid_ocr(intra_threads=per_engine_threads, allow_gpu=False))

        def _run_ocr(img: np.ndarray):
            eng = ocr_pool.get()
            try:
                return eng(img)
            finally:
                ocr_pool.put(eng)
    else:
        engine_inst = (
            ocr_engine
            if ocr_engine is not None
            else _create_rapid_ocr(intra_threads=hw_intra_threads, allow_gpu=hw_allow_gpu)
        )
        ocr_lock = threading.Lock()

        def _run_ocr(img: np.ndarray):
            with ocr_lock:
                return engine_inst(img)

    vw, vh, total_dur_ms = _probe_video_info(video_path)
    if max_duration_sec is not None and max_duration_sec > 0:
        total_dur_ms = min(total_dur_ms or int(max_duration_sec * 1000), int(max_duration_sec * 1000))
    total_dur_sec = max(1.0, total_dur_ms / 1000.0)

    if progress_callback:
        progress_callback(5, 100, "🔍 Đang xác định vùng hardsub (Auto-ROI)...")

    roi_info = None
    baseline_info: Optional[Dict[str, Any]] = None
    if roi is None:
        roi_info = suggest_hardsub_roi(video_path, duration_ms=total_dur_ms, num_samples=16)
        roi = roi_info["roi"]
        if enable_ocr_roi_calibration:
            try:
                cal = _calibrate_roi_with_ocr(video_path, total_dur_ms, vw, vh, _run_ocr, num_samples=12)
                if cal is not None:
                    baseline_info = cal
                    roi = cal["roi"]
                    roi_info["roi"] = cal["roi"]
                    roi_info["ocr_calibration"] = cal
            except cancellation.TaskCancelled:
                raise
            except Exception:
                baseline_info = None

    clean_roi, roi_px = _normalize_roi(roi, vw, vh)
    _, _, cw, ch = roi_px

    # Target width <= 1024 keeps crisp CJK strokes (~40-55px tall on 1080p) while cutting pipe/mask pixels by 36%
    target_w = min(cw, 1024)
    target_w = max(32, (target_w // 2) * 2)
    target_h = max(32, (int(round(ch * (target_w / float(max(1, cw))))) // 2) * 2)
    out_wh = (target_w, target_h)

    # Checkpoint setup
    sid = compute_source_id(video_path)
    ckpt_dir = video_path.parent / ".stt_ocr" / sid
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = ckpt_dir / "manifest.json"

    # Build or reload chunk plan (v4.4 algorithm lock prevents mixing stale v4.3 caches)
    algo_version = "v4.4"
    chunks: List[Tuple[int, float, float]] = []
    roi_sig = [clean_roi["x_pct"], clean_roi["y_pct"], clean_roi["w_pct"], clean_roi["h_pct"]]
    if resume and manifest_path.exists():
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
            if (
                mdata.get("algo_version") == algo_version
                and mdata.get("source_id") == sid
                and mdata.get("roi_sig") == roi_sig
                and float(mdata.get("fps", 0)) == float(fps)
                and int(mdata.get("total_dur_ms", 0)) == int(total_dur_ms)
                and isinstance(mdata.get("chunks"), list)
                and mdata["chunks"]
            ):
                chunks = [(int(c[0]), float(c[1]), float(c[2])) for c in mdata["chunks"]]
        except (ValueError, TypeError, KeyError, OSError):
            chunks = []

    if not chunks:
        if not resume or manifest_path.exists():
            for p in ckpt_dir.glob("chunk_*.json"):
                try:
                    p.unlink()
                except OSError:
                    pass
        idx = 0
        cur_s = 0.0
        eff_chunk = max(30, int(chunk_sec))
        while cur_s < total_dur_sec:
            dur = min(float(eff_chunk), total_dur_sec - cur_s)
            if dur < 0.3 and idx > 0:
                break
            chunks.append((idx, cur_s, dur))
            cur_s += eff_chunk
            idx += 1

    completed_ids: set[int] = set()
    manifest_lock = threading.Lock()

    def _save_manifest() -> None:
        with manifest_lock:
            _atomic_write_json(
                manifest_path,
                {
                    "algo_version": algo_version,
                    "source_id": sid,
                    "roi": clean_roi,
                    "roi_sig": roi_sig,
                    "fps": fps,
                    "total_dur_ms": total_dur_ms,
                    "total_chunks": len(chunks),
                    "chunks": [list(c) for c in chunks],
                    "completed": sorted(completed_ids),
                    "updated_at": int(time.time()),
                },
            )

    _save_manifest()

    cached_count = 0
    recovered_total = 0
    chunk_results: Dict[int, List[Dict[str, Any]]] = {}
    pending_chunks: List[Tuple[int, float, float]] = []

    for ch_info in chunks:
        c_idx = ch_info[0]
        c_path = ckpt_dir / f"chunk_{c_idx:04d}.json"
        if resume and c_path.exists():
            try:
                loaded = json.loads(c_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("cues"), list):
                    chunk_results[c_idx] = loaded["cues"]
                    recovered_total += int(loaded.get("recovered") or 0)
                    completed_ids.add(c_idx)
                    cached_count += 1
                    continue
            except (ValueError, TypeError, OSError):
                pass
        pending_chunks.append(ch_info)

    done_cnt = len(chunk_results)
    if progress_callback:
        progress_callback(
            10 + int(round((done_cnt / max(1, len(chunks))) * 78)),
            100,
            f"🎞️ Đang quét Hardsub OCR offline ({done_cnt}/{len(chunks)} đoạn, {fps:g} FPS)...",
        )

    eff_overlap = max(0.0, float(chunk_overlap_sec)) if len(chunks) > 1 else 0.0
    retries_limit = max(0, int(max_chunk_retries))

    def _process_chunk(ch_info: Tuple[int, float, float]) -> Tuple[int, List[Dict[str, Any]], int]:
        c_idx, start_s, dur_s = ch_info
        is_last = c_idx == len(chunks) - 1
        read_start_s = max(0.0, start_s - (eff_overlap if c_idx > 0 else 0.0))
        read_end_s = min(total_dur_sec, start_s + dur_s + (eff_overlap if not is_last else 0.0))
        read_dur_s = max(0.2, read_end_s - read_start_s)
        own_start_ms = int(round(start_s * 1000.0))
        own_end_ms = int(round((start_s + dur_s) * 1000.0))

        last_err: Optional[Exception] = None
        for attempt in range(retries_limit + 1):
            cancellation.check_cancelled()
            if attempt == 1:
                time.sleep(0.5)
            elif attempt >= 2:
                time.sleep(1.0)
            use_accurate_seek = attempt >= 2

            try:
                frames_read = 0

                def _counting_frames():
                    nonlocal frames_read
                    stream = _stream_roi_gray_frames(
                        video_path,
                        start_sec=read_start_s,
                        duration_sec=read_dur_s,
                        roi_px=roi_px,
                        out_wh=out_wh,
                        fps=fps,
                        accurate_seek=use_accurate_seek,
                        allow_hwaccel=hw_allow_decode,
                        ffmpeg_threads=hw_ffmpeg_threads,
                        process_priority=hw_priority,
                    )
                    for item in stream:
                        frames_read += 1
                        yield item

                events = detect_subtitle_events(
                    _counting_frames(),
                    fps=fps,
                    start_offset_ms=int(round(read_start_s * 1000.0)),
                    iou_threshold=iou_threshold,
                    min_confirm_frames=2,
                )
                if (not is_last) and read_dur_s >= 5.0:
                    min_expected = max(3, int(read_dur_s * fps * 0.35))
                    if frames_read < min_expected:
                        raise RuntimeError(
                            f"Chunk {c_idx} decoded too few frames ({frames_read} < {min_expected})"
                        )

                chunk_stats: Dict[str, int] = {"recovered": 0}
                raw_cues = ocr_events_concat_batch(
                    events,
                    ocr_fn=_run_ocr,
                    roi_px=roi_px,
                    video_wh=(vw, vh),
                    batch_size=batch_size,
                    min_text_height=28,
                    conf_threshold=conf_threshold,
                    max_canvas_height=1080,
                    retry_low_conf=retry_low_conf,
                    retry_threshold=retry_threshold,
                    stats_out=chunk_stats,
                )

                # Deterministic seam ownership: each cue belongs to the chunk holding its midpoint
                owned_cues: List[Dict[str, Any]] = []
                for cue in raw_cues:
                    mid_ms = (int(cue["start_ms"]) + int(cue["end_ms"])) * 0.5
                    if is_last:
                        if own_start_ms <= mid_ms <= own_end_ms:
                            owned_cues.append(cue)
                    elif own_start_ms <= mid_ms < own_end_ms:
                        owned_cues.append(cue)

                c_path = ckpt_dir / f"chunk_{c_idx:04d}.json"
                _atomic_write_json(
                    c_path,
                    {
                        "chunk_index": c_idx,
                        "start_sec": start_s,
                        "duration_sec": dur_s,
                        "frames_read": frames_read,
                        "events_detected": len(events),
                        "recovered": int(chunk_stats.get("recovered", 0)),
                        "cues": owned_cues,
                    },
                )
                return c_idx, owned_cues, int(chunk_stats.get("recovered", 0))
            except cancellation.TaskCancelled:
                raise
            except Exception as exc:
                last_err = exc
                if attempt >= retries_limit:
                    raise
        assert last_err is not None
        raise last_err

    hw_chunk_w = max(1, int(hw_cfg.get("ocr_chunk_workers") or 2))
    eff_workers = (
        max(1, min(6, int(max_workers)))
        if max_workers is not None
        else max(1, min(6, hw_chunk_w))
    )

    if pending_chunks:
        if eff_workers == 1 or len(pending_chunks) == 1:
            for ch_info in pending_chunks:
                c_idx, raw_cues, rec_cnt = _process_chunk(ch_info)
                chunk_results[c_idx] = raw_cues
                recovered_total += rec_cnt
                completed_ids.add(c_idx)
                done_cnt += 1
                _save_manifest()
                if progress_callback:
                    pct = 10 + int(round((done_cnt / max(1, len(chunks))) * 78))
                    progress_callback(
                        pct,
                        100,
                        f"🎞️ Hardsub OCR {done_cnt}/{len(chunks)} đoạn ({len(raw_cues)} câu)...",
                    )
        else:
            with ThreadPoolExecutor(max_workers=eff_workers) as pool:
                futs = {pool.submit(_process_chunk, ch): ch[0] for ch in pending_chunks}
                for fut in as_completed(futs):
                    c_idx, raw_cues, rec_cnt = fut.result()
                    chunk_results[c_idx] = raw_cues
                    recovered_total += rec_cnt
                    completed_ids.add(c_idx)
                    done_cnt += 1
                    _save_manifest()
                    if progress_callback:
                        pct = 10 + int(round((done_cnt / max(1, len(chunks))) * 78))
                        progress_callback(
                            pct,
                            100,
                            f"🎞️ Hardsub OCR {done_cnt}/{len(chunks)} đoạn...",
                        )

    if progress_callback:
        progress_callback(92, 100, "🧹 Đang lọc logo tĩnh, gộp câu trùng & kiểm tra QA...")

    all_raw: List[Dict[str, Any]] = []
    for c_idx in sorted(chunk_results.keys()):
        all_raw.extend(chunk_results[c_idx])

    box_cleaned, box_stats = filter_boxes_and_rebuild_text(
        all_raw,
        total_dur_ms=total_dur_ms,
        baseline_info=baseline_info,
    )
    no_wm, wm_removed = filter_static_watermarks(box_cleaned, total_dur_ms=total_dur_ms, max_persist_ratio=0.40)
    cleaned_ocr: List[Dict[str, Any]] = []
    for c in no_wm:
        txt = clean_ocr_subtitle_text(c.get("source_text", ""))
        if not txt:
            continue
        c_copy = dict(c)
        c_copy["source_text"] = txt
        cleaned_ocr.append(c_copy)
    merged, dup_merged = merge_adjacent_similar_cues(cleaned_ocr, sim_threshold=0.85, max_gap_ms=1800)
    final_cues, pp_stats = postprocess_cues(merged)
    qa = build_qa_report(final_cues, total_dur_ms=total_dur_ms)

    quality = {
        "mode": "hardsub",
        "cached": cached_count,
        "duplicates": dup_merged,
        "watermarks_removed": wm_removed,
        "box_watermarks_removed": box_stats["box_watermarks_removed"],
        "spatial_outliers_removed": box_stats["spatial_outliers_removed"],
        "recovered_cues": recovered_total,
        "ocr_calibrated": bool(baseline_info is not None),
        "dropped_garbage": pp_stats["dropped_garbage"],
        "overlaps_fixed": pp_stats["overlaps_fixed"],
        "qa": qa,
        "issues": qa["issues"],
    }

    return {
        "mode": "hardsub",
        "cues": final_cues,
        "srt_content": cues_to_srt(final_cues),
        "total": len(final_cues),
        "chunks_processed": len(chunks),
        "roi": clean_roi,
        "roi_auto": roi_info,
        "video_dimensions": {"width": vw, "height": vh},
        "duration_ms": total_dur_ms,
        "quality": quality,
    }
