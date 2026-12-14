import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import main, workspace_api as api, workspace_store as store
from backend.config import FFMPEG_EXE
from backend.video_merge import merge_videos


class MergeTests(unittest.TestCase):
    def setUp(self):
        maint_dir = Path(__file__).resolve().parents[1] / 'data' / 'maintenance'
        maint_dir.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=maint_dir)
        self.root = Path(self.temp.name).resolve()
        self.patches = [patch.object(store, 'PROJECTS_DIR', self.root), patch.object(api, 'PROJECTS_DIR', self.root),
                        patch.object(main, 'PROJECTS_DIR', self.root), patch.object(store, 'ROOT', self.root/'workspace')]
        for p in self.patches:
            p.start()
        self.paths = []
        for pid, color, size, audio in [('one', 'red', '320x240', True), ('two', 'blue', '160x120', False)]:
            folder = self.root/pid
            folder.mkdir()
            path = folder/'source.mp4'
            args = [FFMPEG_EXE, '-y', '-f', 'lavfi', '-i', f'color={color}:s={size}:r=25:d=0.6']
            if audio:
                args += ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.6', '-c:a', 'aac']
            subprocess.run(args+['-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)], capture_output=True, check=True)
            store.write_json(folder/'project.json', {'id': pid, 'name': pid, 'video_file': 'source.mp4', 'exports': []})
            self.paths.append(path)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def test_real_queue_merge_order_audio_dimensions_preserves_sources(self):
        hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in self.paths]
        with patch.object(api, 'enqueue'):
            job = api.merge_projects(api.MergeInput(project_ids=['two', 'one'], name='Combined'))
        api.execute(job['id'])
        saved = store.get_task(job['id'])
        self.assertEqual(saved['status'], 'completed', saved.get('error'))
        output = self.root/saved['project_ids'][0]/'source_video.mp4'
        dims = main.get_video_dimensions(output)
        self.assertEqual((dims['width'], dims['height']), (160, 120))
        self.assertTrue(1100 <= dims['duration_ms'] <= 1500, dims)
        for second, channel in [(.2, 2), (.9, 0)]:
            frame = subprocess.run([FFMPEG_EXE, '-ss', str(second), '-i', str(output), '-frames:v', '1', '-vf', 'scale=1:1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
            self.assertEqual(len(frame), 3)
            self.assertGreater(frame[channel], 180, frame)
        probe = subprocess.run([FFMPEG_EXE, '-i', str(output)], capture_output=True).stderr
        self.assertIn(b'Audio: aac', probe)
        self.assertTrue(all(p.is_file() and (p.parent / "project.json").is_file() for p in self.paths))
        self.assertEqual(store.get_task(job['id'])['project_ids'], saved['project_ids'])

    def test_resumed_merge_does_not_publish_a_nonempty_corrupt_mp4(self):
        with patch.object(api, "enqueue"):
            job = api.merge_projects(api.MergeInput(project_ids=["two", "one"], name="Interrupted"))
        saved_path = self.root / ("merge-" + job["id"][:16]) / "source_video.mp4"
        saved_path.parent.mkdir()
        saved_path.write_bytes(b"incomplete container left after interruption")
        before = [p.read_bytes() for p in self.paths]
        api.execute(job["id"])
        saved = store.get_task(job["id"])
        self.assertEqual(saved["status"], "failed")
        self.assertIn("video gộp", saved["error"])
        self.assertFalse((saved_path.parent / "project.json").exists())
        self.assertEqual([p.read_bytes() for p in self.paths], before)
        self.assertEqual(saved_path.read_bytes(), b"incomplete container left after interruption")

    def test_cancel_preserves_sources_and_leaves_no_output(self):
        calls = [0]
        def cancelled():
            calls[0] += 1
            return calls[0] > 4
        with self.assertRaises(InterruptedError):
            merge_videos(self.paths, self.root/'cancel.mp4', cancelled, lambda _: None)
        self.assertFalse((self.root/'cancel.mp4').exists())
        self.assertTrue(all(p.exists() for p in self.paths))

    def test_reject_missing_duplicate_and_traversal(self):
        for ids in [['one', 'one'], ['one', '../two'], ['one', 'missing']]:
            with self.assertRaises(Exception):
                api.merge_projects(api.MergeInput(project_ids=ids))
        self.assertEqual(store.task_list(), [])
        data = store.read_json(self.root/'one/project.json')
        data['video_file'] = '../two/source.mp4'
        store.write_json(self.root/'one/project.json', data)
        with self.assertRaises(Exception):
            api.merge_source('one')

    def test_existing_output_not_overwritten(self):
        with self.assertRaises(FileExistsError):
            merge_videos(self.paths, self.paths[0], lambda: False, lambda _: None)

    def test_download_auto_merge_creates_one_result(self):
        payload = {'urls': ['https://example.com/one', 'https://example.com/two'], 'quality': '720', 'fetch_subs': False, 'merge_episodes': True, 'auto_handoff': True}
        job = store.create_task('download', payload)
        self.assertFalse(api.public_job(job)['auto_handoff'])
        responses = [{'projects': [store.read_json(self.root/pid/'project.json')]} for pid in ['one', 'two']]
        with patch.object(main, 'import_media_batch', side_effect=responses), patch.object(api, 'metadata', return_value={'title': 'test'}), patch.object(api, 'import_metadata'):
            api.execute(job['id'])
        saved = store.get_task(job['id'])
        self.assertEqual(saved['status'], 'completed', saved.get('error'))
        self.assertEqual(saved['source_project_ids'], ['one', 'two'])
        self.assertEqual(len(saved['project_ids']), 1)
        self.assertTrue(api.public_job(saved)['auto_handoff'])

    def test_metadata_only_and_single_download_rejected(self):
        for options in [{'metadata_only': True}, {}]:
            with self.assertRaises(Exception):
                api.download(api.DownloadInput(urls=['https://example.com/one'], merge_episodes=True, **options))

    def test_partial_download_not_merged_then_retry_keeps_original_order(self):
        payload = {'urls': ['https://example.com/one', 'https://example.com/two'], 'quality': '720', 'fetch_subs': False, 'merge_episodes': True}
        job = store.create_task('download', payload)
        one = store.read_json(self.root/'one/project.json')
        two = store.read_json(self.root/'two/project.json')
        with patch.object(main, 'import_media_batch', side_effect=[RuntimeError('network'), {'projects': [two]}]), patch.object(api, 'metadata', return_value={'title': 'test'}), patch.object(api, 'import_metadata'), patch.object(api, 'run_merge') as merge:
            api.run_download(job['id'], payload)
            merge.assert_not_called()
        self.assertEqual(store.get_task(job['id'])['status'], 'partial')
        with patch.object(main, 'import_media_batch', return_value={'projects': [one]}) as download, patch.object(api, 'metadata', return_value={'title': 'test'}), patch.object(api, 'import_metadata'), patch.object(api, 'run_merge') as merge:
            api.run_download(job['id'], payload)
            self.assertEqual(download.call_count, 1)
            merge.assert_called_once_with(job['id'], ['one', 'two'])


if __name__ == '__main__':
    unittest.main()
