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

import json
import os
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


def _import_cv2():
    try:
        import cv2
        return cv2
    except ImportError as exc:
        raise OcrDependencyMissing(
            "Thiếu thư viện OpenCV (opencv-python). Cài đặt: pip install rapidocr-onnxruntime opencv-python"
        ) from exc


def _create_rapid_ocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise OcrDependencyMissing(
            "Thiếu thư viện RapidOCR (rapidocr-onnxruntime). Cài đặt: pip install rapidocr-onnxruntime"
        ) from exc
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
    try:
        det = detect_hardsub_region(
            video_path,
            duration_ms=eff_dur,
            num_samples=max(12, min(18, int(num_samples))),
            force_refresh=force_refresh,
        )
    except Exception:
        det = {"detected": False, "confidence": 0.0}

    if det.get("detected") and det.get("hardsub_box"):
        hb = det["hardsub_box"]
        by = float(hb.get("y_pct", 80.0))
        bh = float(hb.get("h_pct", 8.0))
        conf = float(det.get("confidence", 0.0))
        # Baseline Band Lock: keep vertical scan band tight (~9%–14% height) around the
        # subtitle baseline so upper status panels, chat boxes, and watermarks are excluded.
        if conf >= 0.45:
            pad_up = 2.2
            pad_down = 2.5
            raw_y0 = max(55.0 if is_portrait else 65.0, by - pad_up)
            raw_y1 = min(99.5, by + bh + pad_down)
            band_h = max(9.0, min(14.0, raw_y1 - raw_y0))
            center_y = by + bh / 2.0
            roi_y0 = max(55.0 if is_portrait else 65.0, round(center_y - band_h / 2.0, 1))
            roi_y1 = min(99.5, round(roi_y0 + band_h, 1))
            roi_y0 = max(55.0 if is_portrait else 65.0, round(roi_y1 - band_h, 1))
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


def compute_stroke_mask(
    gray: np.ndarray,
    morph_k: int = 9,
    th_thresh: float = 28.0,
    gx_thresh: float = 22.0,
) -> Tuple[np.ndarray, float]:
    """
    Compute binary text-stroke mask (uint8 {0, 1}) and contrast energy score from a grayscale ROI frame.
    Uses White + Black Morphological Top-Hat combined with horizontal gradient Gx so it isolates
    crisp text strokes and ignores smooth gradients, letterboxing, and slow lighting shifts.
    """
    if gray.ndim == 3:
        gray = gray[:, :, 0]
    img = gray.astype(np.uint8, copy=False)

    try:
        import cv2

        k = max(3, int(morph_k) | 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, 3))
        white_th = cv2.morphologyEx(img, cv2.MORPH_TOPHAT, kernel)
        black_th = cv2.morphologyEx(img, cv2.MORPH_BLACKHAT, kernel)
        tophat = np.maximum(white_th, black_th)
        # Horizontal gradient (vertical strokes of characters)
        gx = np.abs(cv2.Sobel(img, cv2.CV_16S, 1, 0, ksize=3))
        gx = np.clip(gx // 2, 0, 255).astype(np.uint8)
        mask = ((tophat >= th_thresh) & (gx >= gx_thresh)).astype(np.uint8)
        # Light horizontal closing connects stroke segments of the same character for stable IoU
        close_k = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, close_k)
        active = mask > 0
        score = float(tophat[active].mean()) if np.any(active) else 0.0
        return mask, score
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
        tophat = np.maximum(white_th, black_th)

        gx = np.zeros_like(f)
        gx[:, 1:-1] = np.maximum(np.abs(f[:, 1:-1] - f[:, :-2]), np.abs(f[:, 2:] - f[:, 1:-1]))
        mask = ((tophat >= th_thresh) & (gx >= gx_thresh)).astype(np.uint8)
        active = mask > 0
        score = float(tophat[active].mean()) if np.any(active) else 0.0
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
      - Stroke mask IoU >= iou_threshold (0.82) => same subtitle cue.
      - Differing mask (IoU < iou_threshold) for >= min_confirm_frames (2) consecutive frames
        => confirmed new subtitle cue (or disappearance if strokes drop below threshold).
      - Picks the best-contrast frame near the middle of each event to avoid fade-in/out blur.
    """
    frame_step_ms = 1000.0 / max(0.5, float(fps))
    events: List[SubtitleEvent] = []

    # Active event state
    active = False
    ev_start_idx = 0
    ev_end_idx = 0
    ev_ref_mask: Optional[np.ndarray] = None
    # Keep lightweight candidates: (frame_idx, score, gray_frame, bbox)
    # Bounded memory: keep up to 7 evenly/contrast-ranked snapshots per event
    ev_candidates: List[Tuple[int, float, np.ndarray, Optional[Tuple[int, int, int, int]]]] = []
    ev_frame_count = 0

    # Pending transition state
    pending_kind: Optional[str] = None  # "appear" | "change" | "disappear"
    pending_items: List[Tuple[int, np.ndarray, np.ndarray, float, Optional[Tuple[int, int, int, int]]]] = []

    def _to_ms(idx: int) -> int:
        return int(round(start_offset_ms + idx * frame_step_ms))

    def _finalize_active() -> None:
        nonlocal active, ev_ref_mask, ev_candidates, ev_frame_count
        if not active or not ev_candidates:
            active = False
            ev_ref_mask = None
            ev_candidates = []
            ev_frame_count = 0
            return
        mid_idx = 0.5 * (ev_start_idx + ev_end_idx)
        span = max(1.0, float(ev_end_idx - ev_start_idx))
        # Prefer frames near the middle with highest contrast score
        best = max(
            ev_candidates,
            key=lambda item: item[1] * (1.0 - 0.25 * min(1.0, abs(item[0] - mid_idx) / (span * 0.5 + 1.0))),
        )
        events.append(
            SubtitleEvent(
                start_ms=_to_ms(ev_start_idx),
                end_ms=_to_ms(ev_end_idx + 1),
                best_frame=best[2],
                best_score=best[1],
                stroke_bbox=best[3],
                frame_count=ev_frame_count,
            )
        )
        active = False
        ev_ref_mask = None
        ev_candidates = []
        ev_frame_count = 0

    def _add_candidate(idx: int, score: float, frame: np.ndarray, bbox: Optional[Tuple[int, int, int, int]]) -> None:
        ev_candidates.append((idx, score, frame, bbox))
        if len(ev_candidates) > 9:
            # Keep first, latest, middle, and top-contrast snapshots (bounded RAM)
            mid_pos = len(ev_candidates) // 2
            keep = {0, len(ev_candidates) - 1, mid_pos}
            ranked = sorted(range(len(ev_candidates)), key=lambda k: ev_candidates[k][1], reverse=True)
            for k in ranked:
                keep.add(k)
                if len(keep) >= 6:
                    break
            ev_candidates[:] = [ev_candidates[k] for k in sorted(keep)]

    def _open_from_pending() -> None:
        nonlocal active, ev_start_idx, ev_end_idx, ev_ref_mask, ev_candidates, ev_frame_count
        first = pending_items[0]
        last = pending_items[-1]
        active = True
        ev_start_idx = first[0]
        ev_end_idx = last[0]
        ev_ref_mask = last[1]
        ev_candidates = [(it[0], it[3], it[2], it[4]) for it in pending_items]
        ev_frame_count = len(pending_items)

    for frame_idx, gray in frames:
        h, w = gray.shape[:2]
        if downsample_for_mask and w >= 480 and h >= 80:
            small = gray[::2, ::2]
            scale_back = 2
        else:
            small = gray
            scale_back = 1

        mask, score = compute_stroke_mask(small, morph_k=7 if scale_back == 2 else 9)
        px_thresh = (
            min_stroke_pixels
            if min_stroke_pixels is not None
            else max(18, int(small.shape[0] * small.shape[1] * 0.00045))
        )
        stroke_px = int(np.count_nonzero(mask))
        has_text = stroke_px >= px_thresh
        raw_bb = _stroke_bbox(mask) if has_text else None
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
                pending_items.append((frame_idx, mask, gray, score, bb))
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
            pending_items.append((frame_idx, mask, gray, score, None))
            if len(pending_items) >= min_confirm_frames:
                _finalize_active()
                pending_kind = None
                pending_items = []
            continue

        # Active event AND current frame has text -> compare stroke IoU
        assert ev_ref_mask is not None
        iou = stroke_iou(ev_ref_mask, mask)
        if iou >= iou_threshold:
            # Same subtitle
            ev_end_idx = frame_idx
            ev_frame_count += 1
            _add_candidate(frame_idx, score, gray, bb)
            pending_kind = None
            pending_items = []
        else:
            # Different visual strokes: require min_confirm_frames consecutive differing frames
            if pending_kind != "change":
                pending_kind = "change"
                pending_items = []
            else:
                # Ensure pending frames are mutually consistent; if the pending frame itself jumped, restart streak
                if pending_items and stroke_iou(pending_items[-1][1], mask) < 0.45:
                    pending_items = []
            pending_items.append((frame_idx, mask, gray, score, bb))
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


def _prepare_event_strip(
    event: SubtitleEvent,
    min_text_height: int = 24,
    pad: Tuple[int, int, int, int] = (10, 10, 14, 14),
) -> Tuple[np.ndarray, Dict[str, float]]:
    """
    Crop around active stroke band (with vertical padding), upscale if text height < 24px,
    and apply padding_img. Returns (3-channel BGR strip, mapping metadata to recover ROI coords).
    """
    frame = event.best_frame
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


def ocr_events_concat_batch(
    events: Sequence[SubtitleEvent],
    ocr_fn: Callable[[np.ndarray], Tuple[Optional[List[Any]], Any]],
    roi_px: Tuple[int, int, int, int],
    video_wh: Tuple[int, int],
    batch_size: int = 10,
    sep_height: int = 32,
    min_text_height: int = 24,
    conf_threshold: float = 0.55,
) -> List[Dict[str, Any]]:
    """
    Run RapidVideOCR-style Concat-Batch OCR on subtitle events.
    Vertically concatenates up to `batch_size` (default 10) padded strips separated by dark bands,
    runs OCR once per batch, maps boxes back to each slot + full-frame `box_pct`.
    """
    if not events:
        return []

    cx, cy, cw, ch = roi_px
    vw, vh = max(1, int(video_wh[0])), max(1, int(video_wh[1]))
    bsize = max(1, int(batch_size))
    results: List[Dict[str, Any]] = []

    for b_start in range(0, len(events), bsize):
        cancellation.check_cancelled()
        batch_events = events[b_start : b_start + bsize]
        strips: List[np.ndarray] = []
        metas: List[Dict[str, float]] = []
        max_w = 0

        for ev in batch_events:
            strip, meta = _prepare_event_strip(ev, min_text_height=min_text_height)
            strips.append(strip)
            metas.append(meta)
            max_w = max(max_w, strip.shape[1])

        # Build vertically concatenated canvas with solid dark separator bands
        canvas_parts: List[np.ndarray] = []
        slot_bounds: List[Tuple[int, int]] = []
        cur_y = 0
        top_border = np.zeros((16, max_w, 3), dtype=np.uint8)
        canvas_parts.append(top_border)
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
                pts = np.asarray(poly, dtype=np.float32).copy()
                if pts.ndim == 1 and pts.size == 4:
                    pts = np.array(
                        [[pts[0], pts[1]], [pts[2], pts[1]], [pts[2], pts[3]], [pts[0], pts[3]]],
                        dtype=np.float32,
                    )
                # Translate back: canvas -> strip -> unpad -> unscale -> ROI frame px
                pts[:, 0] = (pts[:, 0] - m["pad_left"]) / m["scale"]
                pts[:, 1] = ((pts[:, 1] - sy0) - m["pad_top"]) / m["scale"] + m["crop_y0"]
                pts[:, 0] = np.clip(pts[:, 0], 0.0, m["frame_w"])
                pts[:, 1] = np.clip(pts[:, 1], 0.0, m["frame_h"])

                slot_boxes[matched_slot].append(pts)
                slot_texts[matched_slot].append(str(text))
                slot_scores[matched_slot].append(score)

        for s_idx, ev in enumerate(batch_events):
            if not slot_boxes[s_idx]:
                continue
            merged_text, avg_conf, union_roi = process_same_line(
                slot_boxes[s_idx], slot_texts[s_idx], slot_scores[s_idx]
            )
            if not merged_text or avg_conf < conf_threshold or union_roi is None:
                continue

            m = metas[s_idx]
            # Convert ROI frame px -> original ROI px -> full-frame percentages
            rx1, ry1, rx2, ry2 = union_roi
            sx_to_orig = cw / max(1.0, m["frame_w"])
            sy_to_orig = ch / max(1.0, m["frame_h"])
            fx1 = cx + rx1 * sx_to_orig
            fy1 = cy + ry1 * sy_to_orig
            fx2 = cx + rx2 * sx_to_orig
            fy2 = cy + ry2 * sy_to_orig

            box_pct = {
                "x_pct": round(max(0.0, min(100.0, fx1 * 100.0 / vw)), 2),
                "y_pct": round(max(0.0, min(100.0, fy1 * 100.0 / vh)), 2),
                "w_pct": round(max(0.5, min(100.0, (fx2 - fx1) * 100.0 / vw)), 2),
                "h_pct": round(max(0.5, min(100.0, (fy2 - fy1) * 100.0 / vh)), 2),
            }
            results.append(
                {
                    "start_ms": int(ev.start_ms),
                    "end_ms": int(ev.end_ms),
                    "source_text": merged_text,
                    "ocr_confidence": round(avg_conf, 3),
                    "box_pct": box_pct,
                }
            )

    return results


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
)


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
        s = re.sub(r"\s+", " ", s).strip(" /|")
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
    """Merge consecutive cues when normalized text similarity >= sim_threshold and gap <= max_gap_ms."""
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

        if gap <= max_gap_ms and sim >= sim_threshold:
            prev["end_ms"] = max(int(prev["end_ms"]), int(cur["end_ms"]))
            # Prefer higher-confidence or slightly cleaner longer text
            p_conf = float(prev.get("ocr_confidence", 0.8))
            c_conf = float(cur.get("ocr_confidence", 0.8))
            if (c_conf, len(b)) > (p_conf, len(a)):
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

    return {
        "total_cues": len(cues),
        "long_gaps": long_gaps[:50],
        "long_gap_count": len(long_gaps),
        "fast_cues": fast_cues[:50],
        "fast_cue_count": len(fast_cues),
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


def _stream_roi_gray_frames(
    video_path: Path,
    start_sec: float,
    duration_sec: float,
    roi_px: Tuple[int, int, int, int],
    out_wh: Tuple[int, int],
    fps: float = 5.0,
) -> Iterable[Tuple[int, np.ndarray]]:
    """Stream grayscale ROI frames directly from FFmpeg pipe without temp images on disk."""
    cx, cy, cw, ch = roi_px
    out_w, out_h = out_wh
    vf = f"fps={fps},crop={cw}:{ch}:{cx}:{cy},scale={out_w}:{out_h}:flags=fast_bilinear"
    cmd = [
        FFMPEG_EXE,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-ss",
        f"{max(0.0, start_sec):.3f}",
        "-t",
        f"{max(0.2, duration_sec):.3f}",
        "-i",
        str(video_path),
        "-an",
        "-sn",
        "-dn",
        "-vf",
        vf,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_CREATE_NO_WINDOW,
    )
    frame_bytes = out_w * out_h
    idx = 0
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
    finally:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass
        if proc.stdout:
            try:
                proc.stdout.close()
            except Exception:
                pass
        if proc.stderr:
            try:
                proc.stderr.close()
            except Exception:
                pass


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def extract_hardsub_cues(
    video_path: Path,
    roi: Optional[Dict[str, Any]] = None,
    fps: float = 5.0,
    chunk_sec: int = 180,
    batch_size: int = 10,
    iou_threshold: float = 0.82,
    conf_threshold: float = 0.55,
    max_workers: Optional[int] = None,
    resume: bool = True,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ocr_engine: Optional[Any] = None,
    max_duration_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Full Mode-1 offline Hardsub OCR extractor with per-chunk checkpoints in `.stt_ocr/<source_id>/`.
    """
    from backend.hardsub_detector import _probe_video_info

    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video: {video_path}")

    # Verify OCR dependency early so caller can surface HTTP 503 immediately
    engine_inst = ocr_engine if ocr_engine is not None else _create_rapid_ocr()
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
    if roi is None:
        roi_info = suggest_hardsub_roi(video_path, duration_ms=total_dur_ms, num_samples=16)
        roi = roi_info["roi"]

    clean_roi, roi_px = _normalize_roi(roi, vw, vh)
    _, _, cw, ch = roi_px

    # Target width <= 1280 preserves crisp CJK strokes while keeping pipe fast on 4K sources
    target_w = min(cw, 1280)
    target_w = max(32, (target_w // 2) * 2)
    target_h = max(32, (int(round(ch * (target_w / float(max(1, cw))))) // 2) * 2)
    out_wh = (target_w, target_h)

    # Checkpoint setup
    sid = compute_source_id(video_path)
    ckpt_dir = video_path.parent / ".stt_ocr" / sid
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = ckpt_dir / "manifest.json"

    # Build or reload chunk plan
    chunks: List[Tuple[int, float, float]] = []
    roi_sig = [clean_roi["x_pct"], clean_roi["y_pct"], clean_roi["w_pct"], clean_roi["h_pct"]]
    if resume and manifest_path.exists():
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
            if (
                mdata.get("source_id") == sid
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
        if not resume:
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

    def _process_chunk(ch_info: Tuple[int, float, float]) -> Tuple[int, List[Dict[str, Any]]]:
        c_idx, start_s, dur_s = ch_info
        cancellation.check_cancelled()
        frame_stream = _stream_roi_gray_frames(
            video_path,
            start_sec=start_s,
            duration_sec=dur_s,
            roi_px=roi_px,
            out_wh=out_wh,
            fps=fps,
        )
        events = detect_subtitle_events(
            frame_stream,
            fps=fps,
            start_offset_ms=int(round(start_s * 1000)),
            iou_threshold=iou_threshold,
            min_confirm_frames=2,
        )
        raw_cues = ocr_events_concat_batch(
            events,
            ocr_fn=_run_ocr,
            roi_px=roi_px,
            video_wh=(vw, vh),
            batch_size=batch_size,
            conf_threshold=conf_threshold,
        )
        c_path = ckpt_dir / f"chunk_{c_idx:04d}.json"
        _atomic_write_json(
            c_path,
            {
                "chunk_index": c_idx,
                "start_sec": start_s,
                "duration_sec": dur_s,
                "events_detected": len(events),
                "cues": raw_cues,
            },
        )
        return c_idx, raw_cues

    eff_workers = (
        max(1, min(4, int(max_workers)))
        if max_workers is not None
        else max(1, min(4, (os.cpu_count() or 2) // 2))
    )

    if pending_chunks:
        if eff_workers == 1 or len(pending_chunks) == 1:
            for ch_info in pending_chunks:
                c_idx, raw_cues = _process_chunk(ch_info)
                chunk_results[c_idx] = raw_cues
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
                    c_idx, raw_cues = fut.result()
                    chunk_results[c_idx] = raw_cues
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

    no_wm, wm_removed = filter_static_watermarks(all_raw, total_dur_ms=total_dur_ms, max_persist_ratio=0.40)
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
