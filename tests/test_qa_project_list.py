import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import workspace_api, workspace_store
from backend.tab_context import ProjectRoots


class ProjectListQA(unittest.TestCase):
    def test_one_corrupt_project_does_not_hide_healthy_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / 'good/project.json'
            bad = root / 'bad/project.json'
            for item in (good, bad):
                item.parent.mkdir()
            good.write_text('{"id":"good","name":"Good project"}')
            bad.write_text('{"id":')
            with patch.object(workspace_api, 'PROJECTS_DIR', ProjectRoots(root)), \
                 patch.object(workspace_store, 'ROOT', root / 'workspace'):
                with self.assertLogs('backend.workspace_api', level='WARNING') as logged:
                    records = workspace_api.projects()
            self.assertIn('Unreadable project record', logged.output[0])
            self.assertEqual([row['id'] for row in records], ['good'])
            self.assertEqual(bad.read_text(), '{"id":')
