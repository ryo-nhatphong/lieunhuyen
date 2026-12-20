"""Regression tests for CineWeave Studio v3.3 audit fixes."""
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests
import uvicorn

from backend import key_vault, main, pacing_engine, render_service, tab_context, workspace_api, workspace_store
from backend.config import FFMPEG_EXE


def _make_sample_mp4(path: Path, duration_sec: float = 2.0, with_audio: bool = True) -> None:
    cmd = [
        FFMPEG_EXE, "-y", "-f", "lavfi", "-i", f"color=blue:s=160x120:r=25:d={duration_sec}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_sec}", "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, capture_output=True, check=True)


class RegressionV33Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.projects_root = cls.root / "projects"
        cls.projects_root.mkdir()
        cls.patches = [
            patch.object(main, "PROJECTS_DIR", tab_context.ProjectRoots(cls.projects_root)),
            patch.object(workspace_store, "PROJECTS_DIR", tab_context.ProjectRoots(cls.projects_root)),
            patch.object(workspace_api, "PROJECTS_DIR", tab_context.ProjectRoots(cls.projects_root)),
            patch.object(workspace_store, "ROOT", cls.root / "workspace"),
            patch.object(tab_context, "DATA_DIR", cls.root / "data"),
            patch.object(main.knowledge_tm, "get_stats", return_value={"total_entries": 5}),
        ]
        for p in cls.patches:
            p.start()
        cls.sock = socket.socket()
        cls.sock.bind(("127.0.0.1", 0))
        cls.port = cls.sock.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(main.app, log_level="error", lifespan="off"))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={"sockets": [cls.sock]}, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(0.05)
        assert cls.server.started
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(10)
        for p in reversed(cls.patches):
            p.stop()
        cls.tmp.cleanup()

    def _create_project(self, pid: str = "proj-reg-1", duration_sec: float = 2.0) -> Path:
        pdir = self.projects_root / pid
        pdir.mkdir(parents=True, exist_ok=True)
        vid = pdir / "source.mp4"
        _make_sample_mp4(vid, duration_sec=duration_sec)
        proj = {
            "id": pid,
            "name": "Sample",
            "video_file": "source.mp4",
            "duration_ms": int(duration_sec * 1000),
            "cues": [
                {"id": "cue-0001", "index": 1, "start_ms": 0, "end_ms": 800, "source_text": "你好", "translated_text": "Xin chào", "speaker": "A"},
                {"id": "cue-0002", "index": 2, "start_ms": 900, "end_ms": 1700, "source_text": "世界", "translated_text": "Thế giới", "speaker": "A"},
            ],
            "tracks_state": {"sub_muted": False, "tts_muted": False, "blur_muted": False, "video_muted": False},
            "subtitle_style": {"display_mode": "vi"},
            "audio_settings": {"original_volume": 0.5, "tts_volume": 1.0, "bgm_volume": 0.2},
            "pacing_plan": {"enabled": True, "segments": [{"orig_start_ms": 0, "orig_end_ms": 1000, "render_start_ms": 0, "render_end_ms": 1200, "video_speed": 0.8}]},
            "exports": [],
        }
        (pdir / "project.json").write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
        return pdir

    def test_01_path_traversal_blocked_and_health_check(self):
        h = requests.get(f"{self.base}/api/health", timeout=10)
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.json().get("app"), "cineweave")
        self._create_project("p-sec")
        secret = self.root / "secret.txt"
        secret.write_text("TOP_SECRET", encoding="utf-8")
        r = requests.get(f"{self.base}/api/projects/p-sec/media/%2e%2e/%2e%2e/secret.txt", timeout=10)
        self.assertIn(r.status_code, (400, 403, 404))
        self.assertNotIn("TOP_SECRET", r.text)

    def test_08_cancel_export_preserves_existing_custom_mp4(self):
        pdir = self._create_project("p-cancel", duration_sec=1.5)
        custom_dst = self.root / "existing_good.mp4"
        good_bytes = b"GOOD_MP4_HEADER_BYTES" * 100
        custom_dst.write_bytes(good_bytes)
        proj = main.load_project("p-cancel")

        def _fake_ffmpeg(*args, **kwargs):
            cmd = args[0]
            Path(cmd[-1]).write_bytes(b"CORRUPT_PARTIAL")
            raise render_service.cancellation.TaskCancelled("cancelled")

        with patch.object(render_service, "_run_ffmpeg_with_progress", side_effect=_fake_ffmpeg):
            with self.assertRaises(render_service.cancellation.TaskCancelled):
                render_service.export_project_video(
                    project=proj,
                    project_dir=pdir,
                    output_mp4=pdir / "exports" / "out.mp4",
                    custom_output_path=str(custom_dst),
                    use_gpu=False,
                )
        self.assertEqual(custom_dst.read_bytes(), good_bytes)

    def test_09_and_12_render_preserves_concurrent_edits_and_custom_download(self):
        self._create_project("p-conc", duration_sec=1.2)
        out_file = self.root / "custom_out.mp4"
        out_file.write_bytes(b"0" * 1024)

        def _fake_export(**kwargs):
            main.mutate_project("p-conc", lambda p: p.__setitem__("name", "Edited During Render"))
            return {"output_path": str(out_file), "size_bytes": 1024, "duration_sec": 1.2}

        with patch.object(main, "export_project_video", side_effect=_fake_export):
            res = requests.post(f"{self.base}/api/projects/p-conc/render", json={"quality_mode": "original_crf16"}, timeout=10)
        self.assertEqual(res.status_code, 200, res.text)
        fresh = main.load_project("p-conc")
        self.assertEqual(fresh["name"], "Edited During Render")
        self.assertEqual(len(fresh["exports"]), 1)
        exp_url = fresh["exports"][0]["url"]
        dl = requests.get(f"{self.base}{exp_url}?download=1", timeout=10)
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(len(dl.content), 1024)

    def test_10_vault_unlock_isolates_cookie_per_tab(self):
        vault_file = self.root / "api_keys.vault"
        global_cookie = self.root / "cookies" / "bilibili.txt"
        global_cookie.parent.mkdir(parents=True, exist_ok=True)
        global_cookie.write_text("SESSDATA=vault_secret\n", encoding="utf-8")

        with patch.object(key_vault, "VAULT_FILE", vault_file), patch.object(key_vault, "BILIBILI_COOKIE_FILE", global_cookie):
            key_vault.lock_keys_to_vault(["AIzaTestKey123"], "pass123", vault_path=vault_file)
            global_cookie.write_text("SESSDATA=old_global\n", encoding="utf-8")

            tab_id = "11111111-1111-4111-8111-111111111111"
            r1 = requests.post(f"{self.base}/api/tabs/{tab_id}", headers={"X-Cineweave": "workspace"}, timeout=10)
            self.assertEqual(r1.status_code, 200, r1.text)
            u = requests.post(
                f"{self.base}/api/settings/vault/unlock",
                json={"passphrase": "pass123"},
                headers={"X-Workspace-Tab": tab_id, "X-Cineweave": "workspace"},
                timeout=10,
            )
            self.assertEqual(u.status_code, 200, u.text)
            self.assertEqual(global_cookie.read_text(encoding="utf-8").strip(), "SESSDATA=old_global")
            tab_a_cookie = self.root / "data" / "workspace" / "tabs" / tab_id / "cookies" / "bilibili.txt"
            self.assertTrue(tab_a_cookie.is_file())
            if sys.platform == "win32":
                self.assertNotIn(b"vault_secret", tab_a_cookie.read_bytes())
            else:
                self.assertEqual(tab_a_cookie.stat().st_mode & 0o777, 0o600)
            self.assertEqual(key_vault.read_local_secret(tab_a_cookie).strip(), "SESSDATA=vault_secret")

    def test_13_and_14_fast_softsub_respects_sub_muted_and_subsecond_clip(self):
        pdir = self._create_project("p-fast", duration_sec=2.0)
        proj = main.load_project("p-fast")
        proj["tracks_state"]["sub_muted"] = True
        out_mp4 = pdir / "exports" / "short_muted.mp4"
        res = render_service.export_project_video(
            project=proj,
            project_dir=pdir,
            output_mp4=out_mp4,
            start_sec=0.0,
            end_sec=0.4,
            fast_softsub=True,
            use_gpu=False,
        )
        self.assertLess(res["duration_sec"], 0.6)
        probe = subprocess.run([FFMPEG_EXE, "-hide_banner", "-i", str(out_mp4)], capture_output=True, text=True)
        self.assertNotIn("Subtitle:", probe.stderr)

    def test_15_failed_render_sets_failed_status_not_100_percent(self):
        self._create_project("p-fail", duration_sec=1.0)
        with patch.object(main, "export_project_video", side_effect=RuntimeError("boom ffmpeg")):
            res = requests.post(f"{self.base}/api/projects/p-fail/render", json={"quality_mode": "original_crf16"}, timeout=10)
        self.assertEqual(res.status_code, 500)
        prog = requests.get(f"{self.base}/api/projects/p-fail/progress", timeout=10).json()
        self.assertFalse(prog["active"])
        self.assertEqual(prog["status"], "failed")
        self.assertLess(prog["percent"], 100.0)

    def test_16_pacing_plan_invalidated_on_merge(self):
        self._create_project("p-pace", duration_sec=2.0)
        res = requests.post(f"{self.base}/api/projects/p-pace/merge-speaker-cues", timeout=10)
        self.assertEqual(res.status_code, 200)
        proj = main.load_project("p-pace")
        self.assertFalse(proj["pacing_plan"]["enabled"])
        self.assertEqual(proj["pacing_plan"]["segments"], [])

    def test_workspace_download_accepts_raw_input(self):
        with patch.object(workspace_api, "enqueue"):
            job = workspace_api.download(workspace_api.DownloadInput(raw_input="https://example.com/v1\nhttps://example.com/v2"))
        saved = workspace_store.get_task(job["id"])
        self.assertEqual(saved["payload"]["urls"], ["https://example.com/v1", "https://example.com/v2"])

    def test_pacing_engine_sorts_unsorted_cues_and_bounds_duration(self):
        cues = [
            {"index": 2, "start_ms": 2000, "end_ms": 5000, "tts_duration_ms": 1000},
            {"index": 1, "start_ms": 500, "end_ms": 1500, "tts_duration_ms": 900},
        ]
        plan = pacing_engine.solve_pacing(cues, total_video_ms=3000)
        self.assertLessEqual(plan["segments"][-1]["orig_end_ms"], 3000)


if __name__ == "__main__":
    unittest.main()
