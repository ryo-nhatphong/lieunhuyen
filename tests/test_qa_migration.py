import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import tab_context


class MigrationQA(unittest.TestCase):
    def test_newer_legacy_collision_preserves_both_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            canonical = root / 'projects' / 'same'
            legacy = root / 'workspace/tabs/tab-one/projects/same'
            for folder, name, stamp in ((canonical, 'current', 100), (legacy, 'legacy', 200)):
                folder.mkdir(parents=True)
                (folder / 'project.json').write_text('{"id":"same"}')
                (folder / f'{name}.txt').write_text(name)
                os.utime(folder / 'project.json', (stamp, stamp))
            with patch.object(tab_context, 'DATA_DIR', root):
                tab_context.migrate_legacy_tab_projects()
            self.assertTrue((canonical / 'current.txt').is_file(), 'canonical edits were removed')
            copies = list((root / 'recovery').rglob('legacy.txt'))
            self.assertEqual(len(copies), 1)
            self.assertEqual(copies[0].read_text(), 'legacy')
            self.assertFalse(legacy.exists())
