import subprocess
import tempfile
import unittest
from pathlib import Path

from backend.config import FFMPEG_EXE
from backend.render_service import export_project_video


class SoftsubDisplayQA(unittest.TestCase):
    def test_fast_export_respects_frontend_display_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run([FFMPEG_EXE, '-v', 'error', '-f', 'lavfi', '-i',
                            'color=blue:s=160x120:r=25:d=2', '-c:v', 'libx264',
                            str(root / 'source.mp4')], capture_output=True, check=True, timeout=15)
            for mode, expected in [('hidden', None), ('zh', '原文'), ('bilingual', 'Bản dịch\n原文')]:
                with self.subTest(mode=mode):
                    out = root / (mode + '.mp4')
                    export_project_video(
                        {'video_file': 'source.mp4', 'subtitle_style': {'displayMode': mode},
                         'cues': [{'start_ms': 200, 'end_ms': 1200,
                                   'source_text': '原文', 'translated_text': 'Bản dịch'}]},
                        root, out, fast_softsub=True, use_gpu=False)
                    probe = subprocess.run([FFMPEG_EXE, '-v', 'error', '-i', str(out),
                                            '-map', '0:s:0', '-f', 'srt', '-'],
                                           capture_output=True, text=True, encoding='utf-8',
                                           errors='replace', timeout=15)
                    if expected is None:
                        self.assertNotEqual(probe.returncode, 0, 'hidden still exported a subtitle track')
                        self.assertIn('matches no streams', probe.stderr)
                    else:
                        self.assertEqual(probe.returncode, 0, probe.stderr)
                        self.assertIn(expected, probe.stdout)
                        if mode == 'zh':
                            self.assertNotIn('Bản dịch', probe.stdout)
