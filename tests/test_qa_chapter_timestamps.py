import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import render_service as render
from backend.config import FFMPEG_EXE


class ChapterTimestampQA(unittest.TestCase):
    def test_mask_is_visible_at_its_scheduled_time_in_second_chapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.mp4'
            out = root / 'out.mp4'

            def ffmpeg(*args):
                return subprocess.run([FFMPEG_EXE, '-v', 'error', '-y', *args],
                                      capture_output=True, check=True, timeout=25).stdout

            ffmpeg('-f', 'lavfi', '-i', 'color=white:s=160x120:r=25:d=6',
                   '-c:v', 'libx264', str(source))
            project = {'video_file': source.name, 'blur_regions': [
                {'mode': 'dark_bar', 'start_ms': 3000, 'end_ms': 3600,
                 'x_pct': 25, 'y_pct': 25, 'w_pct': 50, 'h_pct': 50}]}
            with patch.object(render, '_PARALLEL_CHAPTER_MIN_SEC', 1), \
                 patch.object(render, '_CHAPTER_DURATION_SEC', 3):
                result = render.export_project_video(project, root, out, use_gpu=False)
            self.assertEqual(result['chapters_total'], 2)

            def center_luma(at):
                pixels = ffmpeg('-ss', str(at), '-i', str(out), '-frames:v', '1',
                                '-vf', 'crop=8:8:76:56', '-pix_fmt', 'gray', '-f', 'rawvideo', '-')
                self.assertEqual(len(pixels), 64)
                return sum(pixels) / len(pixels)

            self.assertGreater(center_luma(2.8), 200)
            self.assertLess(center_luma(3.2), 120, 'scheduled mask missing from chapter two')
            self.assertGreater(center_luma(3.8), 200)
