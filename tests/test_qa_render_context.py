import tempfile
import unittest
from pathlib import Path

from backend import cancellation, render_service


class RenderContextQA(unittest.TestCase):
    def test_render_setup_failure_does_not_cancel_later_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unavailable = root / 'not-a-directory'
            unavailable.touch()
            previous_check = lambda: False
            token = cancellation.CHECK.set(previous_check)
            try:
                with self.assertRaises(OSError):
                    render_service.export_project_video(
                        {}, unavailable, root / 'out.mp4', cancel_check=lambda: True)
                self.assertIs(cancellation.CHECK.get(), previous_check,
                              'failed render left its cancellation callback active')
                cancellation.check_cancelled()
            finally:
                cancellation.CHECK.reset(token)
