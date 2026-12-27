/* CineWeave Studio — Pure-Logic Timeline & Preview Engine (v4.4)
 * UMD module: exports `window.CineTimelineEngine` in browsers and `module.exports` in Node.js.
 * Zero DOM dependencies. Exact O(log S) / O(log N) parity with backend/pacing_engine.py
 * and backend/render_service.py (_compute_narration_schedule + _sync_render_cues_with_narration).
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (root && typeof root === "object") {
    root.CineTimelineEngine = api;
  }
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const MAX_DRIFT_MS = 350;
  const RIPPLE_GAP_MS = 20;
  const MIN_SUB_DUR_MS = 200;
  const MIN_CLAMP_GAP_MS = 80;
  const SUB_SEPARATION_MS = 20;
  const DEFAULT_MIN_EDIT_DUR_MS = 300;

  function _roundHalfToEven(val) {
    const f = Math.floor(val);
    const diff = val - f;
    if (diff < 0.5) return f;
    if (diff > 0.5) return f + 1;
    return Math.abs(f) % 2 === 0 ? f : f + 1;
  }

  function _clampSpeed(val) {
    const num = Number(val);
    if (!Number.isFinite(num) || num <= 0) return 1.0;
    return Math.max(0.5, Math.min(2.0, num));
  }

  function getActivePacingSegments(project) {
    const pPlan = project && project.pacing_plan;
    if (!pPlan || !pPlan.enabled || !Array.isArray(pPlan.segments) || !pPlan.segments.length) {
      return null;
    }
    return pPlan.segments;
  }

  /**
   * O(log S) monotonic mapping: original video ms -> rendered timeline ms.
   * Mirrors backend/pacing_engine.py::map_time_ms identically.
   */
  function mapOrigToRenderMs(segs, origMs) {
    const t = Math.max(0, Number(origMs) || 0);
    if (!Array.isArray(segs) || !segs.length) {
      return _roundHalfToEven(t);
    }
    const n = segs.length;
    let seg;
    if (n <= 8) {
      for (let i = 0; i < n; i++) {
        if (t <= (Number(segs[i].orig_end_ms) || 0)) {
          seg = segs[i];
          break;
        }
      }
    } else {
      let lo = 0;
      let hi = n - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (t <= (Number(segs[mid].orig_end_ms) || 0)) {
          hi = mid;
        } else {
          lo = mid + 1;
        }
      }
      if (t <= (Number(segs[lo].orig_end_ms) || 0)) {
        seg = segs[lo];
      }
    }

    if (seg) {
      const os = Number(seg.orig_start_ms) || 0;
      const oe = Number(seg.orig_end_ms) || 0;
      const rs = Number(seg.render_start_ms) || 0;
      const re = Number(seg.render_end_ms) || 0;
      if (t <= os || oe <= os) {
        return _roundHalfToEven(rs);
      }
      const frac = (t - os) / (oe - os);
      return _roundHalfToEven(rs + frac * (re - rs));
    }

    const last = segs[n - 1];
    const extra = t - (Number(last.orig_end_ms) || 0);
    return _roundHalfToEven((Number(last.render_end_ms) || 0) + Math.max(0, extra));
  }

  /**
   * O(log S) monotonic inverse mapping: rendered timeline ms -> original video ms.
   */
  function mapRenderToOrigMs(segs, renderMs) {
    const t = Math.max(0, Number(renderMs) || 0);
    if (!Array.isArray(segs) || !segs.length) {
      return _roundHalfToEven(t);
    }
    const n = segs.length;
    let seg;
    if (n <= 8) {
      for (let i = 0; i < n; i++) {
        if (t <= (Number(segs[i].render_end_ms) || 0)) {
          seg = segs[i];
          break;
        }
      }
    } else {
      let lo = 0;
      let hi = n - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (t <= (Number(segs[mid].render_end_ms) || 0)) {
          hi = mid;
        } else {
          lo = mid + 1;
        }
      }
      if (t <= (Number(segs[lo].render_end_ms) || 0)) {
        seg = segs[lo];
      }
    }

    if (seg) {
      const rs = Number(seg.render_start_ms) || 0;
      const re = Number(seg.render_end_ms) || 0;
      const os = Number(seg.orig_start_ms) || 0;
      const oe = Number(seg.orig_end_ms) || 0;
      if (t <= rs || re <= rs) {
        return _roundHalfToEven(os);
      }
      const frac = (t - rs) / (re - rs);
      return _roundHalfToEven(os + frac * (oe - os));
    }

    const last = segs[n - 1];
    const extra = t - (Number(last.render_end_ms) || 0);
    return _roundHalfToEven((Number(last.orig_end_ms) || 0) + Math.max(0, extra));
  }

  /**
   * O(log S) speed lookup using half-open [os, oe) on interior seams so transitions
   * immediately adopt the incoming segment's speed.
   */
  function getPacingSpeedAtOrigMs(segs, origMs) {
    if (!Array.isArray(segs) || !segs.length) return 1.0;
    const t = Math.max(0, Number(origMs) || 0);
    const n = segs.length;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (t < (Number(segs[mid].orig_end_ms) || 0)) {
        hi = mid;
      } else {
        lo = mid + 1;
      }
    }
    const seg = segs[lo];
    if (!seg) return 1.0;
    const os = Number(seg.orig_start_ms) || 0;
    const oe = Number(seg.orig_end_ms) || 0;
    if (t >= os && (t < oe || lo === n - 1)) {
      return _clampSpeed(seg.video_speed);
    }
    return 1.0;
  }

  /**
   * Build unified 3-way schedule (Video <-> Subtitles <-> TTS Narration) in render time (ms).
   * Mirrors backend/render_service.py::_compute_narration_schedule and
   * _sync_render_cues_with_narration.
   */
  function computeUnifiedSchedule(cues, segs) {
    const list = Array.isArray(cues) ? cues : [];
    const n = list.length;
    const items = new Array(n);
    const voicedIndices = [];
    const maxEndPrefix = new Array(n);

    let curPlayheadR = 0;
    for (let i = 0; i < n; i++) {
      const c = list[i] || {};
      const origStart = Math.max(0, Math.trunc(Number(c.start_ms) || 0));
      const rawOrigEnd = Math.trunc(Number(c.end_ms) || 0);
      const origEnd = Math.max(origStart + MIN_SUB_DUR_MS, rawOrigEnd);

      const mappedStartR = mapOrigToRenderMs(segs, origStart);
      const mappedEndR = Math.max(mappedStartR + MIN_SUB_DUR_MS, mapOrigToRenderMs(segs, origEnd));

      const isDup = Boolean(c.is_merged_duplicate);
      const ttsDurRaw = Math.trunc(Number(c.tts_duration_ms) || 0);
      const hasVoice = !isDup && Boolean(c.tts_audio_url || c.tts_file) && ttsDurRaw > 0;

      let ttsStartR = -1;
      let ttsEndR = -1;
      let ttsDurR = 0;
      let effPlaybackRate = 1.0;
      let driftR = 0;
      let subStartR = mappedStartR;
      let subEndR = mappedEndR;

      if (hasVoice) {
        const relRate = Math.max(0.25, Number(c.tts_playback_rate) || 1.0);
        effPlaybackRate = relRate;
        ttsDurR = Math.max(0, _roundHalfToEven(ttsDurRaw / relRate));
        ttsStartR =
          mappedStartR >= curPlayheadR
            ? mappedStartR
            : Math.min(mappedStartR + MAX_DRIFT_MS, curPlayheadR + RIPPLE_GAP_MS);
        ttsEndR = ttsStartR + ttsDurR;
        curPlayheadR = ttsEndR;
        driftR = ttsStartR - mappedStartR;
        // 0ms offset between burned subtitle start and TTS voice start
        subStartR = ttsStartR;
        subEndR = Math.max(subStartR + MIN_SUB_DUR_MS, mappedEndR, ttsEndR);
        voicedIndices.push(i);
      } else if (!isDup) {
        // Placeholder block for unvoiced cues on timeline (does not shift voiced ripple chain)
        ttsStartR = mappedStartR;
        ttsEndR = mappedEndR;
        ttsDurR = Math.max(350, mappedEndR - mappedStartR);
        driftR = 0;
        subStartR = mappedStartR;
        subEndR = mappedEndR;
      }

      items[i] = {
        idx: i,
        origStart,
        origEnd,
        mappedStartR,
        mappedEndR,
        hasVoice,
        isDup,
        ttsStartR,
        ttsEndR,
        ttsDurR,
        ttsDurRaw,
        effPlaybackRate,
        driftR,
        subStartR,
        subEndR,
        overflow: false,
      };
    }

    // Anti-overflow pass matching backend/render_service.py::_compute_narration_schedule_with_rates
    const MAX_OVERFLOW_RATE = 1.55;
    for (let k = 0; k < voicedIndices.length - 1; k++) {
      const cur = items[voicedIndices[k]];
      const nxt = items[voicedIndices[k + 1]];
      if (cur.ttsDurRaw > 0) {
        const deadline = nxt.ttsStartR - RIPPLE_GAP_MS;
        if (cur.ttsEndR > deadline && deadline > cur.ttsStartR + MIN_CLAMP_GAP_MS) {
          const availMs = deadline - cur.ttsStartR;
          const neededRate = cur.ttsDurRaw / availMs;
          const bumped = Math.min(MAX_OVERFLOW_RATE, Math.max(cur.effPlaybackRate, neededRate));
          const effRate = _roundHalfToEven(bumped * 10000) / 10000;
          const effDur = Math.max(0, _roundHalfToEven(cur.ttsDurRaw / effRate));
          cur.effPlaybackRate = effRate;
          cur.ttsEndR = bumped < MAX_OVERFLOW_RATE ? Math.min(cur.ttsStartR + effDur, deadline) : (cur.ttsStartR + effDur);
          cur.ttsDurR = Math.max(0, cur.ttsEndR - cur.ttsStartR);
          cur.subEndR = Math.max(cur.subStartR + MIN_SUB_DUR_MS, cur.mappedEndR, cur.ttsEndR);
        }
      }
    }

    // Clamp adjacent subtitles so consecutive lines never overlap on screen
    for (let i = 0; i < n - 1; i++) {
      const cur = items[i];
      const nxt = items[i + 1];
      if (nxt.subStartR > cur.subStartR + MIN_CLAMP_GAP_MS) {
        cur.subEndR = Math.min(cur.subEndR, nxt.subStartR - SUB_SEPARATION_MS);
        if (cur.subEndR <= cur.subStartR) {
          cur.subEndR = cur.subStartR + MIN_CLAMP_GAP_MS;
        }
      }
    }

    // Flag real TTS overflows (bleeding past next voiced cue's anchor or drifting >= 250ms)
    let nextVoicedMappedStartR = null;
    for (let i = n - 1; i >= 0; i--) {
      const it = items[i];
      if (!it.hasVoice) continue;
      const bleedsNext = nextVoicedMappedStartR !== null && it.ttsEndR > nextVoicedMappedStartR + 20;
      it.overflow = bleedsNext || it.driftR >= 250;
      nextVoicedMappedStartR = it.mappedStartR;
    }

    // Prefix maximum end timestamp in render space for O(log N) viewport culling
    let runningMax = 0;
    for (let i = 0; i < n; i++) {
      const it = items[i];
      const endHere = Math.max(it.subEndR, it.ttsEndR >= 0 ? it.ttsEndR : 0);
      if (i === 0 || endHere > runningMax) {
        runningMax = endHere;
      }
      maxEndPrefix[i] = runningMax;
    }

    return {
      items,
      voicedIndices,
      maxEndPrefix,
      length: n,
    };
  }

  /**
   * O(log N) lookup of active voiced TTS cue at `renderCurMs`, plus `nextVoicedIdx` for preloading.
   */
  function findActiveTtsCueAtRenderMs(cues, sched, renderCurMs) {
    if (!cues || !sched || !sched.voicedIndices || !sched.voicedIndices.length) {
      return null;
    }
    const vIdx = sched.voicedIndices;
    const items = sched.items;
    const t = Number(renderCurMs) || 0;

    let lo = 0;
    let hi = vIdx.length - 1;
    let pos = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const it = items[vIdx[mid]];
      if (it.ttsStartR <= t) {
        pos = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    if (pos < 0) return null;

    const minPos = Math.max(0, pos - 6);
    for (let p = pos; p >= minPos; p--) {
      const cueIdx = vIdx[p];
      const it = items[cueIdx];
      if (t - it.ttsStartR > 120000) break;
      if (t >= it.ttsStartR && t < it.ttsEndR) {
        const nextVoicedIdx = p + 1 < vIdx.length ? vIdx[p + 1] : -1;
        return {
          idx: cueIdx,
          cue: cues[cueIdx],
          sched: it,
          nextVoicedIdx,
        };
      }
    }
    return null;
  }

  /**
   * O(log N) lookup of active subtitle cue at `renderCurMs`. Returns null in silent gaps.
   */
  function findActiveSubtitleCueAtRenderMs(cues, sched, renderCurMs) {
    if (!cues || !sched || !sched.items || !sched.items.length) {
      return null;
    }
    const items = sched.items;
    const n = items.length;
    const t = Number(renderCurMs) || 0;

    let lo = 0;
    let hi = n - 1;
    let pivot = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (items[mid].subStartR <= t) {
        pivot = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    if (pivot < 0) return null;

    const hiScan = Math.min(n - 1, pivot + 1);
    const loScan = Math.max(0, pivot - 4);
    for (let i = hiScan; i >= loScan; i--) {
      const it = items[i];
      if (t >= it.subStartR && t < it.subEndR) {
        return {
          idx: i,
          cue: cues[i],
          sched: it,
        };
      }
    }
    return null;
  }

  /**
   * O(log N) viewport culling range over scheduled cues.
   */
  function findVisibleCueRange(sched, visStartR, visEndR) {
    if (!sched || !sched.length) {
      return { startIdx: 0, endIdx: -1 };
    }
    const items = sched.items;
    const prefix = sched.maxEndPrefix;
    const n = sched.length;

    // Smallest i such that prefix[i] >= visStartR
    let lo = 0;
    let hi = n - 1;
    let startIdx = n;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (prefix[mid] >= visStartR) {
        startIdx = mid;
        hi = mid - 1;
      } else {
        lo = mid + 1;
      }
    }
    if (startIdx >= n) {
      return { startIdx: 0, endIdx: -1 };
    }

    // Largest i such that earliest start of item i <= visEndR
    lo = startIdx;
    hi = n - 1;
    let endIdx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const it = items[mid];
      const earliest = it.ttsStartR >= 0 ? Math.min(it.subStartR, it.ttsStartR) : it.subStartR;
      if (earliest <= visEndR) {
        endIdx = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }

    if (endIdx < startIdx) {
      return { startIdx: 0, endIdx: -1 };
    }
    return { startIdx, endIdx };
  }

  /**
   * O(log S) viewport culling range over pacing segments in render time.
   */
  function findVisibleSegmentRange(segs, visStartR, visEndR) {
    if (!Array.isArray(segs) || !segs.length) {
      return { startIdx: 0, endIdx: -1 };
    }
    const n = segs.length;

    // First segment with render_end_ms > visStartR
    let lo = 0;
    let hi = n - 1;
    let startIdx = n;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if ((Number(segs[mid].render_end_ms) || 0) > visStartR) {
        startIdx = mid;
        hi = mid - 1;
      } else {
        lo = mid + 1;
      }
    }
    if (startIdx >= n) {
      return { startIdx: 0, endIdx: -1 };
    }

    // Last segment with render_start_ms < visEndR
    lo = startIdx;
    hi = n - 1;
    let endIdx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if ((Number(segs[mid].render_start_ms) || 0) < visEndR) {
        endIdx = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }

    if (endIdx < startIdx) {
      return { startIdx: 0, endIdx: -1 };
    }
    return { startIdx, endIdx };
  }

  function computeSlidingWindow(renderCurSec, totalRenderSec, customWindowStartSec, windowSpanSec = 900) {
    const total = Math.max(0, Number(totalRenderSec) || 0);
    const span = Math.max(60, Number(windowSpanSec) || 900);
    if (total <= span) {
      return {
        isLongVideo: false,
        winStartSec: 0,
        winEndSec: total,
        winSpanSec: Math.max(10, total),
      };
    }
    const cur = Math.max(0, Number(renderCurSec) || 0);
    const rawStart =
      customWindowStartSec !== null && customWindowStartSec !== undefined && Number.isFinite(Number(customWindowStartSec))
        ? Number(customWindowStartSec)
        : Math.floor(cur / 600) * 600;
    const winStartSec = Math.max(0, Math.min(Math.max(0, total - 60), rawStart));
    const winEndSec = Math.min(total, winStartSec + span);
    return {
      isLongVideo: true,
      winStartSec,
      winEndSec,
      winSpanSec: Math.max(10, winEndSec - winStartSec),
    };
  }

  function computeNextWindowStart(renderCurSec, curWinStartSec, totalRenderSec, windowSpanSec = 900) {
    const total = Math.max(0, Number(totalRenderSec) || 0);
    const span = Math.max(60, Number(windowSpanSec) || 900);
    if (total <= span) return null;
    const cur = Math.max(0, Number(renderCurSec) || 0);
    const winStart = Math.max(0, Number(curWinStartSec) || 0);
    if (cur < winStart || cur > winStart + span - 20) {
      const aligned = Math.floor(cur / 600) * 600;
      const clamped = Math.max(0, Math.min(Math.max(0, total - 60), aligned));
      return clamped !== winStart ? clamped : null;
    }
    return null;
  }

  /**
   * Drag & trim calculations performed in render space so pointer motion stays 1:1
   * across slowed video segments, then mapped back to original video timestamps.
   */
  function computePacedDragUpdate(drag, deltaPx, pxPerSec, segs, snapOpts) {
    const opts = snapOpts || {};
    const enabled = Boolean(opts.enabled);
    const minDurMs = Math.max(50, Math.trunc(Number(opts.minDurMs) || DEFAULT_MIN_EDIT_DUR_MS));
    const pps = Math.max(1, Number(pxPerSec) || 85);

    const origStart = Math.max(0, Math.trunc(Number(drag.origStart) || 0));
    const origEnd = Math.max(origStart + minDurMs, Math.trunc(Number(drag.origEnd) || origStart + minDurMs));
    const baseStartR = mapOrigToRenderMs(segs, origStart);
    const baseEndR = Math.max(baseStartR + minDurMs, mapOrigToRenderMs(segs, origEnd));
    const renderDeltaMs = Math.round(((Number(deltaPx) || 0) / pps) * 1000);

    const magThresh = Math.max(60, Math.min(180, Math.round((10 / pps) * 1000)));
    const targets = [];
    if (Number.isFinite(Number(opts.playheadRenderMs))) {
      targets.push(Math.round(Number(opts.playheadRenderMs)));
    }
    if (Array.isArray(opts.neighborRenderEdges)) {
      for (let i = 0; i < opts.neighborRenderEdges.length; i++) {
        const edge = Number(opts.neighborRenderEdges[i]);
        if (Number.isFinite(edge)) targets.push(Math.round(edge));
      }
    }

    let snappedTo = null;
    const snapRender = (val) => {
      const roundedVal = Math.round(val);
      if (!enabled) return roundedVal;
      let bestDist = magThresh + 1;
      let bestTarget = null;
      for (let i = 0; i < targets.length; i++) {
        const d = Math.abs(roundedVal - targets[i]);
        if (d < bestDist) {
          bestDist = d;
          bestTarget = targets[i];
        }
      }
      if (bestTarget !== null) {
        snappedTo = bestTarget;
        return bestTarget;
      }
      return Math.round(roundedVal / 50) * 50;
    };

    let renderStartMs = baseStartR;
    let renderEndMs = baseEndR;
    const dtype = String(drag.type || "");

    if (dtype === "cue-move" || dtype === "blur-move") {
      const spanR = Math.max(minDurMs, baseEndR - baseStartR);
      renderStartMs = Math.max(0, snapRender(baseStartR + renderDeltaMs));
      renderEndMs = renderStartMs + spanR;
    } else if (dtype === "cue-trim-l" || dtype === "blur-trim-l") {
      renderStartMs = Math.max(0, Math.min(baseEndR - minDurMs, snapRender(baseStartR + renderDeltaMs)));
      renderEndMs = baseEndR;
    } else if (dtype === "cue-trim-r" || dtype === "blur-trim-r") {
      renderStartMs = baseStartR;
      renderEndMs = Math.max(baseStartR + minDurMs, snapRender(baseEndR + renderDeltaMs));
    }

    const startMs = Math.max(0, mapRenderToOrigMs(segs, renderStartMs));
    let endMs = mapRenderToOrigMs(segs, renderEndMs);
    if (endMs < startMs + minDurMs) {
      endMs = startMs + minDurMs;
    }

    return {
      start_ms: startMs,
      end_ms: endMs,
      render_start_ms: renderStartMs,
      render_end_ms: renderEndMs,
      snappedTo,
    };
  }

  return {
    MAX_DRIFT_MS,
    RIPPLE_GAP_MS,
    MIN_SUB_DUR_MS,
    getActivePacingSegments,
    mapOrigToRenderMs,
    mapRenderToOrigMs,
    getPacingSpeedAtOrigMs,
    computeUnifiedSchedule,
    findActiveTtsCueAtRenderMs,
    findActiveSubtitleCueAtRenderMs,
    findVisibleCueRange,
    findVisibleSegmentRange,
    computeSlidingWindow,
    computeNextWindowStart,
    computePacedDragUpdate,
  };
});
