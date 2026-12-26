"""
CineWeave Studio — Hardsub → Blur → Subtitle Auto Layout Linker (v4.3.0).

Links detected hardsub bounding boxes (`box_pct`) directly to:
  - `blur_regions` (Dynamic multi-segment with start_ms/end_ms via 1D change-point
    detection on y_center, or Unified Band mode).
  - `subtitle_style` (posX/posY centered on primary blur, fontSize clamped 3.2-3.8%,
    auto blur sigma 18-28).
Also supports Mode 2 (Audio) auto-layout via `backend.hardsub_detector` without OCR.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _auto_sigma(median_box_h_pct: float) -> int:
    """Compute adaptive blur sigma clamped to [18, 28] based on subtitle height %."""
    raw = 18.0 + max(0.0, median_box_h_pct - 3.0) * 1.8
    return int(round(_clamp(raw, 18.0, 28.0)))


def _auto_font_size(blur_h_pct: float, median_box_h_pct: float) -> float:
    """Compute subtitle fontSize (% of frame height), strictly clamped to [3.2, 3.8]."""
    ref = max(blur_h_pct * 0.42, median_box_h_pct * 0.62)
    return round(_clamp(ref, 3.2, 3.8), 2)


def _filter_valid_boxes(
    cues: Sequence[Dict[str, Any]],
    total_dur_ms: int = 0,
    static_ratio_thresh: float = 0.40,
) -> List[Dict[str, Any]]:
    """
    Extract chronological box observations from cues while rejecting:
      - Missing/degenerate boxes.
      - Static outlier boxes persisting across >40% of total video duration.
      - Gross height anomalies (<1.0% or >28.0%).
    """
    raw_obs: List[Dict[str, Any]] = []
    for idx, c in enumerate(cues):
        box = c.get("box_pct")
        if not isinstance(box, dict):
            continue
        try:
            x = float(box["x_pct"])
            y = float(box["y_pct"])
            w = float(box["w_pct"])
            h = float(box["h_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        if w <= 0.5 or h < 1.0 or h > 28.0 or x < 0 or y < 0 or x >= 100 or y >= 100:
            continue
        st = max(0, int(c.get("start_ms", 0)))
        en = max(st + 100, int(c.get("end_ms", st + 100)))
        raw_obs.append(
            {
                "idx": idx,
                "start_ms": st,
                "end_ms": en,
                "x1": x,
                "y1": y,
                "x2": min(100.0, x + w),
                "y2": min(100.0, y + h),
                "w": w,
                "h": h,
                "yc": y + h * 0.5,
                "xc": x + w * 0.5,
                "text": str(c.get("source_text") or "").strip(),
            }
        )

    if not raw_obs:
        return []

    raw_obs.sort(key=lambda o: (o["start_ms"], o["end_ms"]))
    eff_dur = total_dur_ms if total_dur_ms > 0 else max(o["end_ms"] for o in raw_obs)

    # Filter static watermark boxes persisting >40% of duration with identical position & identical text
    if len(raw_obs) >= 6 and eff_dur > 0:
        buckets: Dict[Tuple[int, int, int, str], List[int]] = {}
        for i, o in enumerate(raw_obs):
            if not o["text"]:
                continue
            key = (int(round(o["x1"] / 3.0)), int(round(o["y1"] / 3.0)), int(round(o["w"] / 4.0)), o["text"])
            buckets.setdefault(key, []).append(i)
        drop_set = set()
        for idxs in buckets.values():
            dur_sum = sum(raw_obs[i]["end_ms"] - raw_obs[i]["start_ms"] for i in idxs)
            if dur_sum / float(eff_dur) > static_ratio_thresh:
                drop_set.update(idxs)
        if drop_set and len(drop_set) < len(raw_obs):
            raw_obs = [o for i, o in enumerate(raw_obs) if i not in drop_set]

    return raw_obs


def detect_y_changepoints(
    obs: Sequence[Dict[str, Any]],
    delta_y_pct: float = 3.0,
    min_run: int = 5,
) -> List[List[Dict[str, Any]]]:
    """
    1D change-point detector on `y_center` (`yc`).
    Splits into a new segment whenever `|Δ y_center| >= delta_y_pct` (3.0%)
    and the shifted vertical level persists for `>= min_run` (5) consecutive cues.
    """
    if not obs:
        return []
    if len(obs) < min_run * 2:
        return [list(obs)]

    segments: List[List[Dict[str, Any]]] = []
    cur_seg: List[Dict[str, Any]] = [obs[0]]
    cur_y = float(obs[0]["yc"])

    i = 1
    n = len(obs)
    while i < n:
        item = obs[i]
        if abs(item["yc"] - cur_y) < delta_y_pct:
            cur_seg.append(item)
            # Track robust median of the recent 15 observations in current segment
            tail = cur_seg[-15:]
            cur_y = float(np.median([t["yc"] for t in tail]))
            i += 1
            continue

        # Candidate shift: verify whether >= min_run consecutive observations stay at the new level
        j = i
        shifted_run: List[Dict[str, Any]] = []
        cand_y = float(item["yc"])
        while j < n and len(shifted_run) < min_run:
            # Must remain >= delta_y_pct away from cur_y and consistent with the new level
            if abs(obs[j]["yc"] - cur_y) >= delta_y_pct and abs(obs[j]["yc"] - cand_y) <= max(2.8, delta_y_pct):
                shifted_run.append(obs[j])
                cand_y = float(np.median([s["yc"] for s in shifted_run]))
                j += 1
            else:
                break

        if len(shifted_run) >= min_run:
            # Confirmed change-point!
            if len(cur_seg) >= min_run:
                segments.append(cur_seg)
                cur_seg = list(shifted_run)
            else:
                # Tiny leading transient: keep as its own only if >=2 cues, otherwise merge into new segment
                if len(cur_seg) >= 2:
                    segments.append(cur_seg)
                    cur_seg = list(shifted_run)
                else:
                    cur_seg.extend(shifted_run)
            cur_y = float(np.median([t["yc"] for t in cur_seg]))
            i = j
        else:
            # Transient outlier (< min_run cues) -> ignore for baseline, keep inside current segment
            cur_seg.append(item)
            i += 1

    if cur_seg:
        segments.append(cur_seg)

    # Hygiene merge: collapse adjacent segments whose final median y_centers are < delta_y_pct apart
    merged: List[List[Dict[str, Any]]] = []
    for seg in segments:
        if not merged:
            merged.append(seg)
            continue
        prev_y = float(np.median([o["yc"] for o in merged[-1]]))
        seg_y = float(np.median([o["yc"] for o in seg]))
        if abs(seg_y - prev_y) < delta_y_pct:
            merged[-1].extend(seg)
        else:
            merged.append(seg)

    return merged


def _compute_segment_blur(
    seg_obs: Sequence[Dict[str, Any]],
    seg_idx: int,
    start_ms: int,
    end_ms: int,
    pad_x: float = 1.5,
    pad_y: float = 1.2,
    filter_vertical_outliers: bool = True,
) -> Dict[str, Any]:
    """Compute a blur region dict from segment box observations using p02-p98 + pad_x/pad_y."""
    # Reject occasional stray title/sign boxes far from the segment's main subtitle Y band
    if filter_vertical_outliers and len(seg_obs) >= 5:
        med_yc = float(np.median([o["yc"] for o in seg_obs]))
        inliers = [o for o in seg_obs if abs(o["yc"] - med_yc) <= 4.5]
        if len(inliers) >= max(3, int(len(seg_obs) * 0.6)):
            seg_obs = inliers

    x1s = np.array([o["x1"] for o in seg_obs], dtype=np.float32)
    x2s = np.array([o["x2"] for o in seg_obs], dtype=np.float32)
    y1s = np.array([o["y1"] for o in seg_obs], dtype=np.float32)
    y2s = np.array([o["y2"] for o in seg_obs], dtype=np.float32)
    hs = np.array([o["h"] for o in seg_obs], dtype=np.float32)

    bx1 = _clamp(float(np.percentile(x1s, 2)) - pad_x, 0.0, 95.0)
    bx2 = _clamp(float(np.percentile(x2s, 98)) + pad_x, bx1 + 5.0, 100.0)
    by1 = _clamp(float(np.percentile(y1s, 2)) - pad_y, 0.0, 96.0)
    by2 = _clamp(float(np.percentile(y2s, 98)) + pad_y, by1 + 3.0, 100.0)

    bw = round(bx2 - bx1, 2)
    bh = round(by2 - by1, 2)
    med_h = float(np.median(hs))
    sigma = _auto_sigma(med_h)

    return {
        "id": f"blur-auto-{seg_idx + 1}",
        "name": f"Hardsub đoạn {seg_idx + 1}",
        "x_pct": round(bx1, 2),
        "y_pct": round(by1, 2),
        "w_pct": bw,
        "h_pct": bh,
        "sigma": sigma,
        "mode": "gaussian",
        "enabled": True,
        "start_ms": int(max(0, start_ms)),
        "end_ms": int(max(start_ms + 100, end_ms)),
        "auto_linked": True,
        "cue_count": len(seg_obs),
        "median_box_h_pct": round(med_h, 2),
    }


def build_layout_from_boxes(
    cues: Sequence[Dict[str, Any]],
    total_dur_ms: int = 0,
    layout_mode: str = "dynamic",
    pad_x: float = 1.5,
    pad_y: float = 1.2,
    delta_y_pct: float = 3.0,
    min_run: int = 5,
) -> Dict[str, Any]:
    """
    Build linked `blur_regions` and `subtitle_style` from cue `box_pct` observations.

    layout_mode:
      - "dynamic" (default): 1D change-point on y_center (|Δ|>=3%, >=5 cues) -> multi-segment blur_regions.
      - "unified": single band covering p02-p98 across the entire video.
    """
    obs = _filter_valid_boxes(cues, total_dur_ms=total_dur_ms)
    if not obs:
        return {
            "linked": False,
            "layout_mode": layout_mode,
            "blur_regions": [],
            "subtitle_style": {},
            "segment_count": 0,
            "message": "Không đủ tọa độ hardsub để tự động đặt Blur và Phụ đề.",
        }

    eff_dur_ms = int(total_dur_ms) if total_dur_ms > 0 else max(o["end_ms"] for o in obs)
    mode = "unified" if str(layout_mode).lower() == "unified" else "dynamic"

    if mode == "unified":
        segments = [obs]
    else:
        segments = detect_y_changepoints(obs, delta_y_pct=delta_y_pct, min_run=min_run)

    blur_regions: List[Dict[str, Any]] = []
    n_seg = len(segments)
    for idx, seg in enumerate(segments):
        if idx == 0:
            seg_start = 0
        else:
            prev_end = segments[idx - 1][-1]["end_ms"]
            cur_start = seg[0]["start_ms"]
            seg_start = (prev_end + cur_start) // 2 if cur_start >= prev_end else cur_start

        if idx == n_seg - 1:
            seg_end = max(eff_dur_ms, seg[-1]["end_ms"])
        else:
            cur_end = seg[-1]["end_ms"]
            next_start = segments[idx + 1][0]["start_ms"]
            seg_end = (cur_end + next_start) // 2 if next_start >= cur_end else next_start

        blur_regions.append(
            _compute_segment_blur(
                seg,
                seg_idx=idx,
                start_ms=seg_start,
                end_ms=seg_end,
                pad_x=pad_x,
                pad_y=pad_y,
                filter_vertical_outliers=(mode == "dynamic"),
            )
        )

    # Primary blur region = longest-duration segment (anchors default subtitle_style posX/posY)
    primary = max(blur_regions, key=lambda b: (b["end_ms"] - b["start_ms"], b["cue_count"]))
    pos_x = round(_clamp(primary["x_pct"] + primary["w_pct"] * 0.5, 10.0, 90.0), 1)
    pos_y = round(_clamp(primary["y_pct"] + primary["h_pct"] * 0.5, 5.0, 95.0), 1)
    font_size = _auto_font_size(primary["h_pct"], primary.get("median_box_h_pct", primary["h_pct"] * 0.6))

    subtitle_style = {
        "posX": pos_x,
        "posY": pos_y,
        "fontSize": font_size,
        "font_size": font_size,
        "bgEnabled": False,
        "bg_enabled": False,
        "bgOpacity": 0,
        "bg_opacity": 0.0,
    }

    return {
        "linked": True,
        "layout_mode": mode,
        "blur_regions": blur_regions,
        "subtitle_style": subtitle_style,
        "segment_count": len(blur_regions),
        "primary_blur_id": primary["id"],
        "message": (
            f"Đã tự động liên kết {len(blur_regions)} vùng Blur ({'động theo đoạn' if mode == 'dynamic' else '1 dải gộp'}) "
            f"và căn phụ đề ({pos_x}%, {pos_y}%, cỡ {font_size}%, σ={primary['sigma']})."
        ),
    }


def build_layout_from_detector(
    video_path: Path,
    duration_ms: int = 0,
    cues: Optional[Sequence[Dict[str, Any]]] = None,
    layout_mode: str = "dynamic",
    num_samples: int = 16,
) -> Dict[str, Any]:
    """
    Mode 2 (Audio) auto-layout: uses `backend.hardsub_detector` without running OCR.
    Returns the exact same schema as `build_layout_from_boxes`.
    """
    from backend.hardsub_detector import _probe_video_info, detect_hardsub_region

    video_path = Path(video_path)
    _, _, probed_dur = _probe_video_info(video_path)
    eff_dur = int(duration_ms) if duration_ms > 0 else probed_dur
    det = detect_hardsub_region(
        video_path,
        duration_ms=eff_dur,
        cues=list(cues) if cues else None,
        num_samples=num_samples,
    )
    if not det or not det.get("detected") or not det.get("hardsub_box"):
        return {
            "linked": False,
            "layout_mode": layout_mode,
            "blur_regions": [],
            "subtitle_style": {},
            "segment_count": 0,
            "detector": det,
            "message": "Không phát hiện vùng hardsub rõ ràng để tự động đặt Blur.",
        }

    hb = det["hardsub_box"]
    bx = float(hb.get("x_pct", 8.0))
    by = float(hb.get("y_pct", 82.0))
    bw = float(hb.get("w_pct", 84.0))
    bh = float(hb.get("h_pct", 8.0))

    pad_x, pad_y = 1.5, 1.2
    x1 = _clamp(bx - pad_x, 0.0, 95.0)
    x2 = _clamp(bx + bw + pad_x, x1 + 10.0, 100.0)
    vdims = det.get("video_dimensions") or {}
    is_landscape = int(vdims.get("width") or 1920) >= int(vdims.get("height") or 1080)
    if is_landscape and (x2 - x1) < 65.0:
        cx = (x1 + x2) * 0.5
        x1 = _clamp(cx - 32.5, 2.0, 33.0)
        x2 = _clamp(x1 + 65.0, x1 + 65.0, 98.0)
    y1 = _clamp(by - pad_y, 0.0, 96.0)
    y2 = _clamp(by + bh + pad_y, y1 + 3.0, 100.0)

    sigma = _auto_sigma(bh)
    blur_h = round(y2 - y1, 2)
    blur_w = round(x2 - x1, 2)
    blur = {
        "id": "blur-auto-1",
        "name": "Hardsub (Auto)",
        "x_pct": round(x1, 2),
        "y_pct": round(y1, 2),
        "w_pct": blur_w,
        "h_pct": blur_h,
        "sigma": sigma,
        "mode": "gaussian",
        "enabled": True,
        "start_ms": 0,
        "end_ms": max(1000, eff_dur),
        "auto_linked": True,
    }
    pos_x = round(_clamp(blur["x_pct"] + blur["w_pct"] * 0.5, 10.0, 90.0), 1)
    pos_y = round(_clamp(blur["y_pct"] + blur["h_pct"] * 0.5, 5.0, 95.0), 1)
    font_size = _auto_font_size(blur_h, bh)
    subtitle_style = {
        "posX": pos_x,
        "posY": pos_y,
        "fontSize": font_size,
        "font_size": font_size,
        "bgEnabled": False,
        "bg_enabled": False,
        "bgOpacity": 0,
        "bg_opacity": 0.0,
    }
    return {
        "linked": True,
        "layout_mode": layout_mode,
        "blur_regions": [blur],
        "subtitle_style": subtitle_style,
        "segment_count": 1,
        "primary_blur_id": blur["id"],
        "detector": det,
        "message": (
            f"Đã tự động liên kết Blur (Y={blur['y_pct']}% H={blur['h_pct']}%, σ={sigma}) "
            f"và phụ đề ({pos_x}%, {pos_y}%, cỡ {font_size}%)."
        ),
    }


def apply_layout_to_project(proj: Dict[str, Any], layout: Dict[str, Any]) -> Dict[str, Any]:
    """Apply a computed layout dict onto a project dict in-place (used inside mutate_project)."""
    if not layout or not layout.get("linked"):
        return proj

    blur_regions = layout.get("blur_regions") or []
    if blur_regions:
        proj["blur_regions"] = [dict(b) for b in blur_regions]

    sub_patch = layout.get("subtitle_style") or {}
    if sub_patch:
        cur_style = dict(proj.get("subtitle_style") or {})
        cur_style.update(sub_patch)
        proj["subtitle_style"] = cur_style

    proj["layout_link"] = {
        "linked": True,
        "mode": layout.get("layout_mode", "dynamic"),
        "segment_count": int(layout.get("segment_count", len(blur_regions))),
        "primary_blur_id": layout.get("primary_blur_id"),
    }
    return proj


def apply_layout_via_mutate(
    mutate_fn: Callable[[str, Callable[[Dict[str, Any]], None]], Dict[str, Any]],
    project_id: str,
    layout: Dict[str, Any],
) -> Dict[str, Any]:
    """Convenience wrapper to persist auto-layout through `mutate_project`."""
    def _mut(fresh: Dict[str, Any]) -> None:
        apply_layout_to_project(fresh, layout)

    return mutate_fn(project_id, _mut)
