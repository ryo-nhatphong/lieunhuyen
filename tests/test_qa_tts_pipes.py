import subprocess
import sys
import unittest
from unittest.mock import patch

from backend.capcut_service import TTSWorkerPool


class TTSPipeQA(unittest.TestCase):
    def test_closing_pool_closes_all_owned_worker_pipes(self):
        spawn = subprocess.Popen
        with patch('backend.capcut_service.subprocess.Popen',
                   side_effect=lambda _cmd, **kw: spawn(
                       [sys.executable, '-c', 'import sys; sys.stdin.read()'], **kw)):
            with TTSWorkerPool(max_workers=1) as pool:
                proc = pool._spawn()
                self.assertIsNone(proc.poll())
        self.addCleanup(proc.stdin.close)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.stderr.close)
        self.assertIsNotNone(proc.poll())
        self.assertTrue(all(pipe.closed for pipe in (proc.stdin, proc.stdout, proc.stderr)),
                        'TTS worker exited but still owns open pipe handles')
