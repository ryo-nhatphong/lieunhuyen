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
