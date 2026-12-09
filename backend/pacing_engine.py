"""
Global Pacing Engine for CineWeave Studio (v3.3).

Single source of truth for:
  1. Bidirectional micro-shift (borrow small leading/trailing silence without visual drift)
  2. Smooth reading speed synchronization (base_speed -> soft_cap)
  3. Selective local video slow-down (>= 0.80x) with segment coalescing for extreme cues
  4. Monotonic time mapping (orig_ms -> render_ms) shared by ASS subtitles, Blur, TTS PCM, and NLE preview
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class PacingConfig:
    base_speed: float = 1.08
    soft_cap: float = 1.32
    hard_cap: float = 1.38
    no_slowdown_cap: float = 1.42
    target_voice_on_slow: float = 1.25
    min_video_speed: float = 0.80
    max_lead_ms: int = 150
    max_lag_ms: int = 250
    max_drift_ms: int = 300
    min_cue_gap_ms: int = 40
    coalesce_gap_ms: int = 1000
    enable_video_slowdown: bool = True


def _coalesce_slow_intervals(
    intervals: List[Tuple[int, int, float]],
    coalesce_gap_ms: int,
    min_video_speed: float,
) -> List[Tuple[int, int, float]]:
    """Merge nearby slow intervals (< coalesce_gap_ms apart) to avoid rapid slow->fast->slow visual jitter."""
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda x: (x[0], x[1]))
    merged: List[List[Any]] = []
    for s, e, spd in ordered:
        if e <= s:
            continue
        spd = max(min_video_speed, min(0.98, float(spd)))
        if not merged or s - merged[-1][1] > coalesce_gap_ms:
            merged.append([s, e, (e - s) / spd, e - s])
        else:
            prev_end = merged[-1][1]
            if s < prev_end:
                ext = max(0, e - prev_end)
                if ext > 0:
                    merged[-1][1] = e
                    merged[-1][2] += ext / spd
                    merged[-1][3] += ext
            else:
                gap = s - prev_end
                merged[-1][1] = e
                merged[-1][2] += gap + (e - s) / spd
                merged[-1][3] += gap + (e - s)

    out: List[Tuple[int, int, float]] = []
    for s, e, stretched_sum, orig_sum in merged:
        if orig_sum <= 0 or stretched_sum <= orig_sum:
            continue
        eff_speed = max(min_video_speed, min(0.98, orig_sum / stretched_sum))
        out.append((int(s), int(e), round(eff_speed, 4)))
    return out


def build_timeline_segments(
    total_video_ms: int,
    slow_intervals: List[Tuple[int, int, float]],
) -> List[Dict[str, Any]]:
    """Build a contiguous partition of [0, total_video_ms] with exact orig_ms <-> render_ms bounds."""
    total = max(0, int(total_video_ms))
    segments: List[Dict[str, Any]] = []
    orig_cursor = 0
    render_cursor = 0.0

    for s, e, spd in slow_intervals:
        s_clamped = max(orig_cursor, min(total, int(s)))
        e_clamped = max(s_clamped, min(total, int(e)))
        if s_clamped > orig_cursor:
            dur = s_clamped - orig_cursor
            segments.append({
                "orig_start_ms": orig_cursor,
                "orig_end_ms": s_clamped,
                "video_speed": 1.0,
                "render_start_ms": int(round(render_cursor)),
                "render_end_ms": int(round(render_cursor + dur)),
            })
            render_cursor += dur
            orig_cursor = s_clamped
        if e_clamped > s_clamped:
            dur = e_clamped - s_clamped
            r_dur = dur / float(spd)
            segments.append({
                "orig_start_ms": s_clamped,
                "orig_end_ms": e_clamped,
                "video_speed": round(float(spd), 4),
                "render_start_ms": int(round(render_cursor)),
                "render_end_ms": int(round(render_cursor + r_dur)),
            })
            render_cursor += r_dur
            orig_cursor = e_clamped

    if orig_cursor < total or not segments:
        dur = max(0, total - orig_cursor)
        segments.append({
            "orig_start_ms": orig_cursor,
            "orig_end_ms": total,
            "video_speed": 1.0,
            "render_start_ms": int(round(render_cursor)),
            "render_end_ms": int(round(render_cursor + dur)),
        })
    return segments


def map_time_ms(segments: List[Dict[str, Any]], orig_ms: int) -> int:
    """Monotonically map an original video timestamp (ms) to the rendered timeline (ms)."""
    if not segments:
        return max(0, int(orig_ms))
    t = max(0, int(orig_ms))
    for seg in segments:
        os_ms = int(seg["orig_start_ms"])
        oe_ms = int(seg["orig_end_ms"])
        if t <= oe_ms:
            if t <= os_ms or oe_ms <= os_ms:
                return int(seg["render_start_ms"])
            frac = (t - os_ms) / float(oe_ms - os_ms)
            r_span = int(seg["render_end_ms"]) - int(seg["render_start_ms"])
            return int(round(int(seg["render_start_ms"]) + frac * r_span))
    last = segments[-1]
    extra = t - int(last["orig_end_ms"])
    return int(last["render_end_ms"]) + max(0, extra)


def slice_pacing_segments(
    segments: List[Dict[str, Any]],
    start_ms: int,
    end_ms: int,
) -> List[Dict[str, Any]]:
    """Slice contiguous pacing segments to [start_ms, end_ms] and rebase render timeline to 0."""
    s_lim = max(0, int(start_ms))
    e_lim = max(s_lim, int(end_ms))
    if e_lim <= s_lim:
        return []
    if not segments:
        return [{
            "orig_start_ms": s_lim,
            "orig_end_ms": e_lim,
            "video_speed": 1.0,
            "render_start_ms": 0,
            "render_end_ms": e_lim - s_lim,
        }]

    sliced: List[Dict[str, Any]] = []
    render_cursor = 0.0
    for seg in segments:
        os_ms = int(seg["orig_start_ms"])
        oe_ms = int(seg["orig_end_ms"])
        if oe_ms <= s_lim:
            continue
        if os_ms >= e_lim:
            break
        cs = max(os_ms, s_lim)
        ce = min(oe_ms, e_lim)
        if ce <= cs:
            continue
        spd = float(seg.get("video_speed", 1.0))
        r_dur = (ce - cs) / max(0.5, spd)
        sliced.append({
            "orig_start_ms": cs,
            "orig_end_ms": ce,
            "video_speed": round(spd, 4),
            "render_start_ms": int(round(render_cursor)),
            "render_end_ms": int(round(render_cursor + r_dur)),
        })
        render_cursor += r_dur

    if not sliced:
        return [{
            "orig_start_ms": s_lim,
            "orig_end_ms": e_lim,
            "video_speed": 1.0,
            "render_start_ms": 0,
            "render_end_ms": e_lim - s_lim,
        }]
    return sliced


def solve_pacing(
    cues: List[Dict[str, Any]],
    total_video_ms: int,
    config: Optional[PacingConfig] = None,
) -> Dict[str, Any]:
    """
    Compute globally smoothed TTS speeds, bounded micro-shifts, and selective video slow-down segments.

    Expects each active cue to have `index`, `start_ms`, `end_ms`, and `tts_raw_trimmed_ms`
    (falls back to `tts_duration_ms`). Preserves `orig_start_ms` / `orig_end_ms` non-destructively.
    """
    cfg = config or PacingConfig()
    active = sorted(
        [
            c for c in cues
            if not c.get("is_merged_duplicate")
            and (int(c.get("tts_raw_trimmed_ms") or c.get("tts_duration_ms") or 0) > 0)
        ],
        key=lambda c: int(c.get("orig_start_ms") if c.get("orig_start_ms") is not None else c["start_ms"]),
    )
    if not active:
        segs = build_timeline_segments(total_video_ms, [])
        return {
            "enabled": bool(cfg.enable_video_slowdown),
            "segments": segs,
            "cue_plans": {},
            "total_orig_ms": int(total_video_ms),
            "total_render_ms": int(segs[-1]["render_end_ms"]) if segs else int(total_video_ms),
            "slow_segment_count": 0,
            "over_speed_count": 0,
        }

    n = len(active)
    orig_starts = [int(c.get("orig_start_ms") if c.get("orig_start_ms") is not None else c["start_ms"]) for c in active]
    orig_ends = [int(c.get("orig_end_ms") if c.get("orig_end_ms") is not None else c["end_ms"]) for c in active]
    raw_durs = [int(c.get("tts_raw_trimmed_ms") or c.get("tts_duration_ms") or 0) for c in active]

    # Pass 1: Bidirectional micro-shift within +/- max_drift_ms
    shifted_starts = list(orig_starts)
    for i in range(n):
        next_start = shifted_starts[i + 1] if i + 1 < n else max(orig_ends[i] + 800, total_video_ms)
        slot = max(350, next_start - shifted_starts[i] - cfg.min_cue_gap_ms)
        needed = raw_durs[i] / float(slot)
        if needed <= cfg.soft_cap:
            continue

        # Borrow leading silence if previous cue finishes early
        if i > 0:
            prev_est_end = shifted_starts[i - 1] + int(raw_durs[i - 1] / cfg.base_speed) + cfg.min_cue_gap_ms
            lead_room = shifted_starts[i] - prev_est_end
            if lead_room > 40:
                lead = min(cfg.max_lead_ms, lead_room, cfg.max_drift_ms)
                shifted_starts[i] = max(0, shifted_starts[i] - lead)

        # Borrow trailing silence by nudging next cue start slightly forward if next cue has slack
        if i + 1 < n:
            slot = max(350, shifted_starts[i + 1] - shifted_starts[i] - cfg.min_cue_gap_ms)
            if raw_durs[i] / float(slot) > cfg.soft_cap:
                after_next = shifted_starts[i + 2] if i + 2 < n else max(orig_ends[i + 1] + 800, total_video_ms)
                next_min_dur = int(raw_durs[i + 1] / cfg.base_speed) + cfg.min_cue_gap_ms
                next_slack = (after_next - shifted_starts[i + 1]) - next_min_dur
                already_shifted = shifted_starts[i + 1] - orig_starts[i + 1]
                max_push = max(0, min(cfg.max_lag_ms, cfg.max_drift_ms - already_shifted))
                if next_slack > 40 and max_push > 0:
                    push = min(max_push, next_slack)
                    shifted_starts[i + 1] += push

    # Pass 2: Identify cues still exceeding soft_cap -> selective video slow-down intervals
    slow_raw: List[Tuple[int, int, float]] = []
    if cfg.enable_video_slowdown:
        for i in range(n):
            seg_start = shifted_starts[i]
            seg_end = shifted_starts[i + 1] if i + 1 < n else min(total_video_ms, max(orig_ends[i] + 400, seg_start + raw_durs[i]))
            slot = max(350, seg_end - seg_start - cfg.min_cue_gap_ms)
            needed = raw_durs[i] / float(slot)
            if needed > cfg.soft_cap and seg_end > seg_start + 150:
                desired_slot = raw_durs[i] / float(cfg.target_voice_on_slow)
                v_speed = max(cfg.min_video_speed, min(0.96, slot / desired_slot))
                slow_raw.append((seg_start, seg_end, v_speed))

    coalesced = _coalesce_slow_intervals(slow_raw, cfg.coalesce_gap_ms, cfg.min_video_speed)
    bounded_end_ms = int(total_video_ms) if int(total_video_ms) > 0 else (orig_ends[-1] if orig_ends else 0)
    segments = build_timeline_segments(bounded_end_ms, coalesced)

    # Pass 3: Compute final voice speeds on the rendered timeline + neighbor smoothing
    voice_speeds: List[float] = []
    render_starts: List[int] = []
    render_ends: List[int] = []
    over_speed_flags: List[bool] = []
    max_voice_cap = cfg.hard_cap if cfg.enable_video_slowdown else cfg.no_slowdown_cap

    for i in range(n):
        r_start = map_time_ms(segments, shifted_starts[i])
        r_next = map_time_ms(segments, shifted_starts[i + 1]) if i + 1 < n else int(segments[-1]["render_end_ms"]) + 800
        r_slot = max(350, r_next - r_start - cfg.min_cue_gap_ms)
        needed = raw_durs[i] / float(r_slot)
        v_spd = min(max_voice_cap, max(cfg.base_speed, needed))
        render_starts.append(r_start)
        render_ends.append(map_time_ms(segments, orig_ends[i]))
        voice_speeds.append(round(v_spd, 3))
        over_speed_flags.append(needed > max_voice_cap + 0.02)

    # Tier 4: Gentle neighbor smoothing so speed never drops abruptly from ~1.28x to 1.00x
    for i in range(1, n):
        if voice_speeds[i - 1] >= 1.22 and voice_speeds[i] <= cfg.base_speed + 0.01:
            voice_speeds[i] = round(min(1.16, cfg.base_speed + 0.06), 3)

    cue_plans: Dict[int, Dict[str, Any]] = {}
    for i, c in enumerate(active):
        cid = int(c["index"])
        r_start = render_starts[i]
        r_next = render_starts[i + 1] if i + 1 < n else int(segments[-1]["render_end_ms"]) + 800
        r_slot = max(350, r_next - r_start - cfg.min_cue_gap_ms)
        cue_plans[cid] = {
            "orig_start_ms": orig_starts[i],
            "orig_end_ms": orig_ends[i],
            "shifted_start_ms": shifted_starts[i],
            "render_start_ms": r_start,
            "render_end_ms": max(r_start + 350, render_ends[i]),
            "render_slot_ms": r_slot,
            "voice_speed": round(voice_speeds[i], 2),
            "over_speed": over_speed_flags[i],
        }

    return {
        "enabled": bool(cfg.enable_video_slowdown and len(coalesced) > 0),
        "segments": segments,
        "cue_plans": cue_plans,
        "total_orig_ms": int(total_video_ms),
        "total_render_ms": int(segments[-1]["render_end_ms"]) if segments else int(total_video_ms),
        "slow_segment_count": len(coalesced),
        "over_speed_count": sum(1 for f in over_speed_flags if f),
    }
