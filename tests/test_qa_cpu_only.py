import unittest
from unittest.mock import patch

from backend import render_service


class CPUOnlyQA(unittest.TestCase):
    def test_cpu_only_excludes_gpu_even_on_gpu_capable_host(self):
        with patch.object(render_service, '_ensure_encoder_discovery',
                          return_value=['h264_nvenc', 'h264_qsv', 'libx264']) as probe:
            self.assertEqual(render_service.get_encoder_fallback_chain('libx264'), ['libx264'])
        probe.assert_not_called()

    def test_gpu_mode_still_falls_back_to_other_encoders_and_cpu(self):
        with patch.object(render_service, '_ensure_encoder_discovery',
                          return_value=['h264_nvenc', 'h264_qsv', 'libx264']):
            self.assertEqual(render_service.get_encoder_fallback_chain('h264_qsv'),
                             ['h264_qsv', 'h264_nvenc', 'libx264'])
