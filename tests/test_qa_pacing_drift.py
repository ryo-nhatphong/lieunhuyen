import unittest

from backend.pacing_engine import PacingConfig, solve_pacing


class PacingDriftQA(unittest.TestCase):
    def test_dense_cues_do_not_exceed_configured_shift_limits(self):
        cfg = PacingConfig(enable_video_slowdown=False, max_drift_ms=300)
        cues = [{'index': i + 1, 'start_ms': 1000 + i * 20,
                 'end_ms': 1360 + i * 20, 'tts_duration_ms': 300}
                for i in range(8)]
        plan = solve_pacing(cues, total_video_ms=4000, config=cfg)['cue_plans']
        starts = [plan[cue['index']]['shifted_start_ms'] for cue in cues]
        drifts = [start - cue['start_ms'] for start, cue in zip(starts, cues)]
        self.assertEqual(starts, sorted(starts))
        self.assertLessEqual(max(drifts), min(cfg.max_lag_ms, cfg.max_drift_ms), drifts)
        self.assertGreaterEqual(min(drifts), -min(cfg.max_lead_ms, cfg.max_drift_ms))

    def test_balanced_slowdown_and_segment_metadata(self):
        cfg = PacingConfig(enable_video_slowdown=True)
        # Cue 2 has mild-moderate overflow (needed ~1.25x > balance_threshold 1.18x)
        cues = [
            {'index': 1, 'start_ms': 0, 'end_ms': 2000, 'tts_duration_ms': 1800},
            {'index': 2, 'start_ms': 2000, 'end_ms': 4000, 'tts_duration_ms': 2500},
            {'index': 3, 'start_ms': 4000, 'end_ms': 6000, 'tts_duration_ms': 1800},
        ]
        plan = solve_pacing(cues, total_video_ms=6000, config=cfg)
        self.assertTrue(plan['enabled'])
        self.assertGreater(plan['total_render_ms'], plan['total_orig_ms'])
        slow_segs = [s for s in plan['segments'] if s['video_speed'] < 0.995]
        self.assertEqual(len(slow_segs), 1)
        self.assertGreater(slow_segs[0]['delta_ms'], 0)
        self.assertIn(2, slow_segs[0]['cue_indices'])
        # Voice speed stays calmer than old 1.32x push because load is shared with gentle video slowdown
        self.assertLess(plan['cue_plans'][2]['voice_speed'], 1.25)
