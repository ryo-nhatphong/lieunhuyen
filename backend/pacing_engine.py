"""
Global Pacing Engine for CineWeave Studio (v3.3.1 — Upgraded).

Single source of truth for:
  1. Minimal-drift bidirectional micro-shift (borrows only exact deficit ms, 2-pass relaxation)
  2. Smooth joint Voice-Speed / Local-Video-Slowdown trade-off (>= 0.80x) with min-span padding
     and conservative coalescing (no visual jitter, no slowdown dilution)
  3. Gap-aware bidirectional voice speed smoothing (smooth ramp-up & ramp-down, never overlaps)
  4. O(log S) monotonic time mapping (orig_ms -> render_ms) shared by ASS subtitles, Blur, TTS PCM & NLE
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class PacingConfig:
    base_speed: float = 1.08
    balance_threshold: float = 1.18
    soft_cap: float = 1.28
    hard_cap: float = 1.38
    no_slowdown_cap: float = 1.42
    target_voice_on_slow: float = 1.18
    min_video_speed: float = 0.80
    max_lead_ms: int = 150
    max_lag_ms: int = 250
    max_drift_ms: int = 300
    min_cue_gap_ms: int = 40
    coalesce_gap_ms: int = 2200
    max_coalesce_speed_diff: float = 0.08
    mp3_padding_ms: int = 65
    min_slow_span_ms: int = 500
    max_smooth_jump: float = 0.14
    smooth_neighbor_gap_ms: int = 1200
    enable_video_slowdown: bool = True


def _coalesce_slow_intervals(
    intervals: List[Tuple[int, int, float]],
    coalesce_gap_ms: int,
    min_video_speed: float,
    min_slow_span_ms: int = 500,
    total_video_ms: int = 0,
    max_speed_diff: float = 0.08,
) -> List[Tuple[int, int, float]]:
    """
    Two-branch speed-aware coalescing for nearby slow intervals (<= coalesce_gap_ms apart):
      - Branch 1 (|spd1 - spd2| <= max_speed_diff): merge into a single smooth block with
        strictness-biased blending (45% avg + 55% strictest) so heavy cues never starve.
      - Branch 2 (|spd1 - spd2| > max_speed_diff): remove the short 1.0x spike between them
        by extending both adjacent slow blocks to meet at the gap midpoint — zero 1.0x jitter
        and zero slowdown dilution on the stricter side.
    Also gently pads micro-intervals (< min_slow_span_ms) to avoid perceptible video stutter.
    """
    if not intervals:
        return []

    # 1. Pad tiny micro-intervals symmetrically so video slowdown never stutters on sub-500ms blips
    padded: List[Tuple[int, int, float]] = []
    for s, e, spd in sorted(intervals, key=lambda x: (x[0], x[1])):
        if e <= s:
            continue
        spd = max(min_video_speed, min(0.97, float(spd)))
        span = e - s
        if min_slow_span_ms > 0 and span < min_slow_span_ms:
            extra = (min_slow_span_ms - span) // 2
            s = max(0, s - extra)
            e = e + extra
            if total_video_ms > 0:
                e = min(total_video_ms, e)
        padded.append((int(s), int(e), spd))

    if not padded:
        return []

    # 2. Two-branch coalescing: [s, e, stretched_sum, orig_sum, min_spd, max_spd]
    merged: List[List[Any]] = []
    diff_limit = max(0.01, float(max_speed_diff))
    for s, e, spd in padded:
        if not merged:
            merged.append([s, e, (e - s) / spd, e - s, spd, spd])
            continue

        prev_s, prev_e, prev_stretched, prev_orig, prev_min_spd, prev_max_spd = merged[-1]
        gap = s - prev_e
        if gap <= 0:
            # Overlapping intervals always merge while preserving strictest required slowdown
            ext = max(0, e - prev_e)
            merged[-1][1] = max(prev_e, e)
            if ext > 0:
                merged[-1][2] += ext / spd
                merged[-1][3] += ext
            merged[-1][4] = min(prev_min_spd, spd)
            merged[-1][5] = max(prev_max_spd, spd)
        elif gap <= coalesce_gap_ms:
            new_min = min(prev_min_spd, spd)
            new_max = max(prev_max_spd, spd)
            if (new_max - new_min) <= diff_limit:
                # Branch 1: similar speeds -> collapse into a single continuous slow segment
                merged[-1][1] = e
                merged[-1][2] += gap + (e - s) / spd
                merged[-1][3] += gap + (e - s)
                merged[-1][4] = new_min
                merged[-1][5] = new_max
            else:
                # Branch 2: dissimilar speeds -> bridge the 1.0x gap at its midpoint
                # so each side keeps its own required slowdown with no 1.0x spike.
                mid = prev_e + (gap // 2)
                if mid > prev_e:
                    merged[-1][1] = mid
                    merged[-1][2] += (mid - prev_e) / prev_min_spd
                    merged[-1][3] += (mid - prev_e)
                merged.append([mid, e, (e - mid) / spd, e - mid, spd, spd])
        else:
            merged.append([s, e, (e - s) / spd, e - s, spd, spd])

    quantized: List[List[Any]] = []
    for s, e, stretched_sum, orig_sum, strictest_spd, _max_spd in merged:
        if orig_sum <= 0 or stretched_sum <= orig_sum:
            continue
        avg_spd = orig_sum / stretched_sum
        # Strictness-biased blend (45% avg + 55% strictest) prevents starving heavy cues
        eff_speed = 0.45 * avg_spd + 0.55 * strictest_spd
        eff_speed = max(min_video_speed, min(0.97, eff_speed))
        # Quantize to 0.02 steps so contiguous near-identical blocks collapse cleanly
        eff_speed = round(round(eff_speed / 0.02) * 0.02, 4)
        eff_speed = max(min_video_speed, min(0.96, eff_speed))
        quantized.append([int(s), int(e), eff_speed])

    # 3. Collapse contiguous blocks that ended up with virtually identical speeds
    out: List[Tuple[int, int, float]] = []
    for s, e, spd in quantized:
        if out and out[-1][1] == s and abs(out[-1][2] - spd) <= 0.025:
            prev_s, _, prev_spd = out[-1]
            out[-1] = (prev_s, e, round(min(prev_spd, spd), 4))
        else:
            out.append((s, e, round(spd, 4)))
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
    """Monotonically map an original video timestamp (ms) to the rendered timeline (ms) in O(log S)."""
    if not segments:
        return max(0, int(orig_ms))
    t = max(0, int(orig_ms))
    # Binary search over segment orig_end_ms
    n = len(segments)
    if n <= 8:
        for seg in segments:
            oe_ms = int(seg["orig_end_ms"])
            if t <= oe_ms:
                os_ms = int(seg["orig_start_ms"])
                if t <= os_ms or oe_ms <= os_ms:
                    return int(seg["render_start_ms"])
                frac = (t - os_ms) / float(oe_ms - os_ms)
                r_span = int(seg["render_end_ms"]) - int(seg["render_start_ms"])
                return int(round(int(seg["render_start_ms"]) + frac * r_span))
    else:
        lo, hi = 0, n - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if t <= int(segments[mid]["orig_end_ms"]):
                hi = mid
            else:
                lo = mid + 1
        seg = segments[lo]
        oe_ms = int(seg["orig_end_ms"])
        if t <= oe_ms:
            os_ms = int(seg["orig_start_ms"])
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
    Compute globally smoothed TTS speeds, minimal-drift bounded micro-shifts, and selective
    video slow-down segments.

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
    # Include MP3 frame/encoder padding safety margin so actual encoded TTS files fit their render
    # slots without triggering downstream ripple drift between narration and burned subtitles.
    mp3_pad = max(0, int(cfg.mp3_padding_ms))
    eff_durs = [d + mp3_pad if d > 0 else 0 for d in raw_durs]

    # Pass 1: Minimal-drift 2-pass bidirectional micro-shift within +/- max_drift_ms
    shifted_starts = list(orig_starts)

    def _est_cue_dur(idx: int) -> int:
        nxt = shifted_starts[idx + 1] if idx + 1 < n else max(orig_ends[idx] + 800, total_video_ms)
        sl = max(350, nxt - shifted_starts[idx] - cfg.min_cue_gap_ms)
        eff_spd = min(cfg.soft_cap, max(cfg.base_speed, eff_durs[idx] / float(sl)))
        return int(eff_durs[idx] / eff_spd) + cfg.min_cue_gap_ms

    for _pass in range(2):
        for i in range(n):
            next_start = shifted_starts[i + 1] if i + 1 < n else max(orig_ends[i] + 800, total_video_ms)
            slot = max(350, next_start - shifted_starts[i] - cfg.min_cue_gap_ms)
            target_slot = int(round(eff_durs[i] / float(cfg.soft_cap)))
            deficit = target_slot - slot
            if deficit <= 10:
                continue

            # 1A. Borrow ONLY needed leading silence if previous cue finishes early
            if i > 0:
                prev_est_end = shifted_starts[i - 1] + _est_cue_dur(i - 1)
                lead_room = shifted_starts[i] - prev_est_end
                already_led = orig_starts[i] - shifted_starts[i]
                max_more_lead = max(0, min(cfg.max_lead_ms, cfg.max_drift_ms) - already_led)
                if lead_room > 25 and max_more_lead > 0:
                    lead = min(deficit, lead_room, max_more_lead)
                    shifted_starts[i] = max(0, shifted_starts[i] - lead)
                    deficit -= lead

            # 1B. Borrow ONLY needed trailing silence by nudging next cue forward if it has slack
            if deficit > 10 and i + 1 < n:
                after_next = shifted_starts[i + 2] if i + 2 < n else max(orig_ends[i + 1] + 800, total_video_ms)
                next_est = _est_cue_dur(i + 1)
                next_slack = (after_next - shifted_starts[i + 1]) - next_est
                already_pushed = shifted_starts[i + 1] - orig_starts[i + 1]
                max_more_push = max(0, min(cfg.max_lag_ms, cfg.max_drift_ms) - already_pushed)
                if next_slack > 25 and max_more_push > 0:
                    push = min(deficit, next_slack, max_more_push)
                    shifted_starts[i + 1] += push

    # Preserve cue order, relaxing the preferred gap when it would exceed the drift budget.
    max_lag = min(cfg.max_lag_ms, cfg.max_drift_ms)
    for i in range(1, n):
        min_next = min(shifted_starts[i - 1] + cfg.min_cue_gap_ms + 80,
                       orig_starts[i] + max_lag)
        if shifted_starts[i] < min_next:
            shifted_starts[i] = min_next

    # Pass 2: Balanced voice-video sharing for cues exceeding balance_threshold
    slow_raw: List[Tuple[int, int, float]] = []
    if cfg.enable_video_slowdown:
        trigger_cap = min(cfg.soft_cap, max(cfg.base_speed + 0.04, cfg.balance_threshold))
        for i in range(n):
            seg_start = shifted_starts[i]
            seg_end = (
                shifted_starts[i + 1]
                if i + 1 < n
                else min(total_video_ms, max(orig_ends[i] + 400, seg_start + eff_durs[i]))
            )
            slot = max(350, seg_end - seg_start - cfg.min_cue_gap_ms)
            needed = eff_durs[i] / float(slot)
            if needed > trigger_cap and seg_end > seg_start + 120:
                # Share overflow between gentle voice speed-up and subtle video slowdown
                # so mild overflows stay natural (~1.16x voice + ~0.92x video) instead of rushing.
                severity = min(1.0, max(0.0, (needed - trigger_cap) / 0.28))
                eff_voice_target = max(
                    cfg.base_speed,
                    cfg.soft_cap - severity * (cfg.soft_cap - cfg.target_voice_on_slow),
                )
                if needed <= cfg.soft_cap:
                    # Mild overflow: split excess 50/50 between voice speed and video slowdown
                    eff_voice_target = min(eff_voice_target, trigger_cap + (needed - trigger_cap) * 0.45)
                desired_slot = eff_durs[i] / float(eff_voice_target)
                v_speed = max(cfg.min_video_speed, min(0.96, slot / desired_slot))
                slow_raw.append((seg_start, seg_end, v_speed))

    bounded_end_ms = int(total_video_ms) if int(total_video_ms) > 0 else (orig_ends[-1] if orig_ends else 0)
    coalesced = _coalesce_slow_intervals(
        slow_raw,
        cfg.coalesce_gap_ms,
        cfg.min_video_speed,
        min_slow_span_ms=cfg.min_slow_span_ms,
        total_video_ms=bounded_end_ms,
        max_speed_diff=cfg.max_coalesce_speed_diff,
    )
    segments = build_timeline_segments(bounded_end_ms, coalesced)
    for seg in segments:
        o_dur = int(seg["orig_end_ms"]) - int(seg["orig_start_ms"])
        r_dur = int(seg["render_end_ms"]) - int(seg["render_start_ms"])
        seg["delta_ms"] = max(0, r_dur - o_dur)
        if float(seg.get("video_speed", 1.0)) < 0.995:
            s_a, s_b = int(seg["orig_start_ms"]), int(seg["orig_end_ms"])
            seg["cue_indices"] = [
                int(active[i]["index"])
                for i in range(n)
                if shifted_starts[i] < s_b and orig_ends[i] > s_a
            ]
        else:
            seg["cue_indices"] = []

    # Pass 3: Compute required voice speeds on the rendered timeline
    voice_speeds: List[float] = []
    min_required_speeds: List[float] = []
    render_starts: List[int] = []
    render_ends: List[int] = []
    over_speed_flags: List[bool] = []
    max_voice_cap = cfg.hard_cap if cfg.enable_video_slowdown else cfg.no_slowdown_cap

    for i in range(n):
        r_start = map_time_ms(segments, shifted_starts[i])
        r_next = map_time_ms(segments, shifted_starts[i + 1]) if i + 1 < n else int(segments[-1]["render_end_ms"]) + 800
        r_slot = max(350, r_next - r_start - cfg.min_cue_gap_ms)
        needed = eff_durs[i] / float(r_slot)
        v_spd = min(max_voice_cap, max(cfg.base_speed, needed))
        render_starts.append(r_start)
        render_ends.append(map_time_ms(segments, orig_ends[i]))
        voice_speeds.append(round(v_spd, 3))
        min_required_speeds.append(min(max_voice_cap, max(cfg.base_speed, needed)))
        over_speed_flags.append(needed > max_voice_cap + 0.02)

    # Pass 4: Bidirectional gap-aware speed smoothing (smooth ramp-up AND ramp-down, never reduces below needed)
    max_jump = max(0.05, float(cfg.max_smooth_jump))
    max_gap_smooth = int(cfg.smooth_neighbor_gap_ms)

    # Forward pass (smooth ramp-down after a fast cue when close in time)
    for i in range(1, n):
        prev_est_end = render_starts[i - 1] + int(eff_durs[i - 1] / max(0.5, voice_speeds[i - 1]))
        gap_ms = render_starts[i] - prev_est_end
        if gap_ms <= max_gap_smooth and voice_speeds[i - 1] - voice_speeds[i] > max_jump:
            floor_spd = voice_speeds[i - 1] - max_jump
            voice_speeds[i] = round(min(max_voice_cap, max(min_required_speeds[i], floor_spd)), 3)

    # Backward pass (smooth ramp-up entering a fast cue when close in time)
    for i in range(n - 2, -1, -1):
        curr_est_end = render_starts[i] + int(eff_durs[i] / max(0.5, voice_speeds[i]))
        gap_ms = render_starts[i + 1] - curr_est_end
        if gap_ms <= max_gap_smooth and voice_speeds[i + 1] - voice_speeds[i] > max_jump:
            floor_spd = voice_speeds[i + 1] - max_jump
            voice_speeds[i] = round(min(max_voice_cap, max(min_required_speeds[i], floor_spd)), 3)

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
