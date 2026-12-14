import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from backend import main, tab_context


class SharedProjectLockQA(unittest.TestCase):
    def test_concurrent_tabs_preserve_both_mutations_of_shared_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = tab_context.ProjectRoots(Path(tmp))
            with patch.object(main, 'PROJECTS_DIR', roots), ThreadPoolExecutor(2) as pool:
                main.save_project('shared-qa', {'id': 'shared-qa'})
                first_loaded = threading.Event()
                second_attempting = threading.Event()
                second_saved = threading.Event()
                resume_first = threading.Event()

                def first(project):
                    project['name'] = 'first edit'
                    first_loaded.set()
                    if not resume_first.wait(5):
                        raise AssertionError('test did not release the first writer')

                def mutate(tab, edit, attempting=None, saved=None):
                    token = tab_context.CURRENT.set({'tab_id': tab, 'closed': False})
                    try:
                        if attempting:
                            attempting.set()
                        main.mutate_project('shared-qa', edit)
                        if saved:
                            saved.set()
                    finally:
                        tab_context.CURRENT.reset(token)

                a = pool.submit(mutate, 'tab-a', first)
                try:
                    self.assertTrue(first_loaded.wait(3))
                    b = pool.submit(mutate, 'tab-b', lambda p: p.update(genre='second edit'),
                                    second_attempting, second_saved)
                    self.assertTrue(second_attempting.wait(3))
                    second_saved.wait(0.5)
                finally:
                    resume_first.set()
                a.result(5)
                b.result(5)
                result = main.load_project('shared-qa')
                self.assertEqual(result.get('name'), 'first edit')
                self.assertEqual(result.get('genre'), 'second edit', 'shared project lost a concurrent edit')
