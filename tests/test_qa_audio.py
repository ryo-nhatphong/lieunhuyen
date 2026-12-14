import subprocess
import tempfile
import unittest
from pathlib import Path

from backend.config import FFMPEG_EXE
from backend.render_service import export_project_video


class AudioQA(unittest.TestCase):
    def test_export_keeps_late_narration_after_short_source_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def ffmpeg(*args):
                return subprocess.run([FFMPEG_EXE, '-v', 'error', '-y', *args],
                                      capture_output=True, check=True, timeout=20).stdout

            ffmpeg('-f', 'lavfi', '-i', 'color=c=blue:s=160x120:r=25:d=3',
                   '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.5',
                   '-c:v', 'libx264', '-c:a', 'aac', str(root / 'source.mp4'))
            ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=660:duration=0.8',
                   '-ar', '24000', str(root / 'narration.wav'))
            out = root / 'output.mp4'
            export_project_video(
                project={'video_file': 'source.mp4', 'subtitle_style': {'display_mode': 'hidden'},
                         'cues': [{'id': 'late', 'start_ms': 1800, 'end_ms': 2600,
                                   'tts_file': 'narration.wav', 'tts_duration_ms': 800}]},
                project_dir=root, output_mp4=out, use_gpu=False)
            decoded = ffmpeg('-ss', '2.0', '-i', str(out), '-t', '0.4', '-vn',
                             '-ar', '8000', '-ac', '1', '-f', 's16le', '-')
            self.assertGreaterEqual(len(decoded), 6000, 'late audio is missing from export')
            samples = [abs(int.from_bytes(decoded[i:i + 2], 'little', signed=True))
                       for i in range(0, len(decoded), 2)]
            self.assertGreater(max(samples), 300, 'late narration was replaced by silence')
