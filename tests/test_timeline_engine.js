'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');

const eng = require('../frontend/timeline_engine.js');

const SAMPLE_SEGS = [
  { orig_start_ms: 0, orig_end_ms: 2000, video_speed: 1.0, render_start_ms: 0, render_end_ms: 2000 },
  { orig_start_ms: 2000, orig_end_ms: 4000, video_speed: 0.8, render_start_ms: 2000, render_end_ms: 4500 },
  { orig_start_ms: 4000, orig_end_ms: 6000, video_speed: 1.0, render_start_ms: 4500, render_end_ms: 6500 },
  { orig_start_ms: 6000, orig_end_ms: 9000, video_speed: 0.75, render_start_ms: 6500, render_end_ms: 10500 },
  { orig_start_ms: 9000, orig_end_ms: 12000, video_speed: 1.0, render_start_ms: 10500, render_end_ms: 13500 },
];

test('mapOrigToRenderMs and mapRenderToOrigMs round-trip accurately across paced segments', () => {
  assert.equal(eng.mapOrigToRenderMs(SAMPLE_SEGS, 0), 0);
  assert.equal(eng.mapOrigToRenderMs(SAMPLE_SEGS, 3000), 3250);
  assert.equal(eng.mapOrigToRenderMs(SAMPLE_SEGS, 4000), 4500);
  assert.equal(eng.mapOrigToRenderMs(SAMPLE_SEGS, 7500), 8500);
  assert.equal(eng.mapOrigToRenderMs(SAMPLE_SEGS, 12000), 13500);
  assert.equal(eng.mapOrigToRenderMs(SAMPLE_SEGS, 14000), 15500);

  for (let orig = 0; orig <= 13000; orig += 250) {
    const r = eng.mapOrigToRenderMs(SAMPLE_SEGS, orig);
    const back = eng.mapRenderToOrigMs(SAMPLE_SEGS, r);
    assert.ok(Math.abs(back - orig) <= 1, `round-trip mismatch at orig=${orig}: r=${r} back=${back}`);
  }
});

test('getPacingSpeedAtOrigMs switches immediately at half-open segment seams', () => {
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 0), 1.0);
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 1999), 1.0);
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 2000), 0.8);
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 3999), 0.8);
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 4000), 1.0);
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 6000), 0.75);
  assert.equal(eng.getPacingSpeedAtOrigMs(SAMPLE_SEGS, 9000), 1.0);
});

test('computeUnifiedSchedule locks video, subtitle, and TTS with 0ms start offset and caps drift at 350ms', () => {
  const cues = [
    // Voiced cue 1 overflows by 120ms past cue 2's mapped start (2000ms)
    { id: 'c1', start_ms: 0, end_ms: 1900, tts_audio_url: '/1.mp3', tts_duration_ms: 2120, tts_playback_rate: 1.0 },
    // Unvoiced placeholder cue inside gap must NOT disrupt voiced ripple chain
    { id: 'c1_unvoiced', start_ms: 1950, end_ms: 2150, tts_audio_url: null, tts_duration_ms: 0 },
    // Voiced cue 2: mapped start 2000 -> rippled to 2140 (2120 + 20ms gap), rate 1.25 -> ttsDurR = 1600
    { id: 'c2', start_ms: 2000, end_ms: 3000, tts_audio_url: '/2.mp3', tts_duration_ms: 2000, tts_playback_rate: 1.25 },
    // Voiced cue 3: extreme overflow test (drift capped at +350ms)
    { id: 'c3', start_ms: 2500, end_ms: 3200, tts_audio_url: '/3.mp3', tts_duration_ms: 800, tts_playback_rate: 1.0 },
    // Voiced cue 4: clean anchor after silence
    { id: 'c4', start_ms: 8000, end_ms: 9000, tts_audio_url: '/4.mp3', tts_duration_ms: 900, tts_playback_rate: 1.0 },
  ];
  const sched = eng.computeUnifiedSchedule(cues, null);
  const [s1, sUnv, s2, s3, s4] = sched.items;

  // Subtitle start == TTS start (0ms offset) for all voiced cues
  for (const s of [s1, s2, s3, s4]) {
    assert.equal(s.subStartR, s.ttsStartR);
  }
  assert.equal(s1.ttsStartR, 0);
  assert.equal(s1.ttsEndR, 2120);
  assert.equal(s1.overflow, true);

  // Unvoiced cue preserves mapped bounds and does not join voicedIndices
  assert.equal(sUnv.hasVoice, false);
  assert.equal(sched.voicedIndices.length, 4);

  // Cue 2 rippled to 2140; raw 2000ms at 1.25x (1600ms) bleeds past cue 3 (2850),
  // so anti-overflow pass bumps effPlaybackRate up to 1.55x -> dur 1290ms, end 3430ms
  assert.equal(s2.ttsStartR, 2140);
  assert.equal(s2.effPlaybackRate, 1.55);
  assert.equal(s2.ttsDurR, 1290);
  assert.equal(s2.ttsEndR, 3430);

  // Cue 3 mapped start = 2500, prev ends 3740 in pass 1, drift capped at 350 -> 2850
  assert.equal(s3.ttsStartR, 2850);
  assert.equal(s3.driftR, 350);
  assert.equal(s3.overflow, true);

  // Subtitles never overlap adjacent cues
  assert.ok(s1.subEndR <= sUnv.subStartR - 20 || sUnv.subStartR <= s1.subStartR + 80);
  assert.ok(s2.subEndR <= s3.subStartR - 20);

  // Cue 4 anchored cleanly after silence
  assert.equal(s4.ttsStartR, 8000);
  assert.equal(s4.driftR, 0);
  assert.equal(s4.overflow, false);
});

test('findActiveTtsCueAtRenderMs returns nextVoicedIdx and subtitle lookup returns null in silent gaps', () => {
  const cues = [
    { id: 'c1', start_ms: 0, end_ms: 1000, tts_audio_url: '/1.mp3', tts_duration_ms: 900 },
    { id: 'c2', start_ms: 3000, end_ms: 4000, tts_audio_url: null, tts_duration_ms: 0 },
    { id: 'c3', start_ms: 5000, end_ms: 6000, tts_audio_url: '/3.mp3', tts_duration_ms: 1000 },
  ];
  const sched = eng.computeUnifiedSchedule(cues, null);

  const ttsHit = eng.findActiveTtsCueAtRenderMs(cues, sched, 500);
  assert.ok(ttsHit);
  assert.equal(ttsHit.cue.id, 'c1');
  assert.equal(ttsHit.nextVoicedIdx, 2); // skips unvoiced c2

  // Silent gap [1500..2500]
  assert.equal(eng.findActiveTtsCueAtRenderMs(cues, sched, 2000), null);
  assert.equal(eng.findActiveSubtitleCueAtRenderMs(cues, sched, 2000), null);

  // Active subtitle during c3
  const subHit = eng.findActiveSubtitleCueAtRenderMs(cues, sched, 5200);
  assert.ok(subHit);
  assert.equal(subHit.cue.id, 'c3');
});

test('findVisibleCueRange and findVisibleSegmentRange stay accurate and fast on 6308 cues / 1957 segments', () => {
  const nCues = 6308;
  const nSegs = 1957;
  const cues = new Array(nCues);
  for (let i = 0; i < nCues; i++) {
    const st = i * 2500;
    cues[i] = { id: `c${i}`, start_ms: st, end_ms: st + 2000, tts_audio_url: `/a/${i}.mp3`, tts_duration_ms: 1900 };
  }
  const segs = new Array(nSegs);
  let rCur = 0;
  for (let i = 0; i < nSegs; i++) {
    const o0 = i * 8000;
    const o1 = o0 + 8000;
    const spd = i % 2 === 1 ? 0.85 : 1.0;
    const rDur = Math.round(8000 / spd);
    segs[i] = { orig_start_ms: o0, orig_end_ms: o1, video_speed: spd, render_start_ms: rCur, render_end_ms: rCur + rDur };
    rCur += rDur;
  }

  const sched = eng.computeUnifiedSchedule(cues, segs);

  const t0 = performance.now();
  let cRange;
  let sRange;
  for (let k = 0; k < 200; k++) {
    const winStart = (k * 60000) % (rCur - 20000);
    cRange = eng.findVisibleCueRange(sched, winStart, winStart + 15000);
    sRange = eng.findVisibleSegmentRange(segs, winStart, winStart + 15000);
  }
  const elapsedMs = performance.now() - t0;
  assert.ok(elapsedMs < 20, `Expected 200 viewport lookups < 20ms, got ${elapsedMs.toFixed(2)}ms`);

  // Verify exactness on one slice [500000..515000]
  cRange = eng.findVisibleCueRange(sched, 500000, 515000);
  assert.ok(cRange.endIdx >= cRange.startIdx);
  for (let i = cRange.startIdx; i <= cRange.endIdx; i++) {
    assert.ok(sched.items[i].subEndR >= 500000 || sched.items[i].ttsEndR >= 500000 || i === cRange.startIdx);
  }
  sRange = eng.findVisibleSegmentRange(segs, 500000, 515000);
  assert.ok(sRange.endIdx >= sRange.startIdx);
  assert.ok(segs[sRange.startIdx].render_end_ms > 500000);
  assert.ok(segs[sRange.endIdx].render_start_ms < 515000);
});

test('computeSlidingWindow and computeNextWindowStart work in renderSec on a 4h38m paced movie', () => {
  const totalRenderSec = 16695; // 4h38m15s
  const w0 = eng.computeSlidingWindow(120, totalRenderSec, null, 900);
  assert.equal(w0.isLongVideo, true);
  assert.equal(w0.winStartSec, 0);
  assert.equal(w0.winEndSec, 900);

  // Inside current window -> null
  assert.equal(eng.computeNextWindowStart(500, 0, totalRenderSec, 900), null);
  // Stepping past 880s triggers shift to 600s
  assert.equal(eng.computeNextWindowStart(890, 0, totalRenderSec, 900), 600);
  // Seeking deep into movie [15000s] aligns to 15000s
  assert.equal(eng.computeNextWindowStart(15000, 600, totalRenderSec, 900), 15000);
  // Tail clamp
  const wTail = eng.computeSlidingWindow(16690, totalRenderSec, 17000, 900);
  assert.equal(wTail.winStartSec, totalRenderSec - 60);
});

test('computePacedDragUpdate tracks 1:1 across 0.80x segments, snaps magnetically, and enforces 300ms min duration', () => {
  // Segment [2000..4000] orig plays at 0.80x -> [2000..4500] render (span 2500ms)
  const pxPerSec = 100; // 100px = 1000ms render time
  const dragMove = { type: 'cue-move', origStart: 2000, origEnd: 3200 };
  // Move +100px (+1000ms render) -> renderStart=3000 -> origStart=2800 (exact 0.8x * 1000ms = +800ms orig!)
  const moved = eng.computePacedDragUpdate(dragMove, 100, pxPerSec, SAMPLE_SEGS, { enabled: false });
  assert.equal(moved.render_start_ms, 3000);
  assert.equal(moved.start_ms, 2800);

  // Magnetic snap to playhead (3050ms within 100ms threshold)
  const snapped = eng.computePacedDragUpdate(dragMove, 100, pxPerSec, SAMPLE_SEGS, {
    enabled: true,
    playheadRenderMs: 3050,
    neighborRenderEdges: [4500],
  });
  assert.equal(snapped.render_start_ms, 3050);
  assert.equal(snapped.snappedTo, 3050);

  // Enforce minimum 300ms duration on aggressive trim-l
  const trimmed = eng.computePacedDragUpdate(
    { type: 'cue-trim-l', origStart: 2000, origEnd: 3000 },
    500,
    pxPerSec,
    SAMPLE_SEGS,
    { enabled: false, minDurMs: 300 }
  );
  assert.ok(trimmed.end_ms - trimmed.start_ms >= 300);
});

test('frontend/app.js defines seekToMs and index.html loads timeline_engine.js before app.js', () => {
  const appJs = fs.readFileSync(path.join(__dirname, '../frontend/app.js'), 'utf8');
  const indexHtml = fs.readFileSync(path.join(__dirname, '../frontend/index.html'), 'utf8');
  assert.ok(appJs.includes('function seekToMs('), 'seekToMs must be defined in frontend/app.js');
  const engPos = indexHtml.indexOf('timeline_engine.js');
  const appPos = indexHtml.indexOf('/app.js');
  assert.ok(engPos >= 0 && appPos > engPos, 'timeline_engine.js must load before app.js');
});
