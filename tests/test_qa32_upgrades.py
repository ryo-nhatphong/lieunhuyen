import contextlib
import hashlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from backend import knowledge_sync, main, project_recovery, tts_freshness, watch_learn
from backend.knowledge_tm import KnowledgeTM
from backend.tab_context import ProjectRoots

class Response:
    def __init__(self, json=None, body=None, status=200):
        self.meta, self.body, self.status_code = json, body, status
    def json(self):
        return self.meta
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def iter_content(self, chunk_size):
        yield self.body


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tm = KnowledgeTM(self.root / "local.db")
        self.projects = ProjectRoots(self.root / "projects")
        self.folder = self.projects / "test"
        self.folder.mkdir()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for m, k, v in ((main, "PROJECTS_DIR", self.projects), (main, "PROJECT_JOBS", {}),
                        (main, "knowledge_tm", self.tm), (knowledge_sync, "knowledge_tm", self.tm)):
            self.stack.enter_context(patch.object(m, k, v))

    def cue(self, i):
        return {"id":str(i), "index":i, "source_text": f"道友請留步{i}。",
                "translated_text":f"Đạo hữu số {i} xin dừng bước.",
                "start_ms": i * 1500, "end_ms": i * 1500 + 1000}

    def test_1000_cues_only_three_are_resynthesized_and_style_none(self):
        cues = [self.cue(i) for i in range(1, 1001)]
        (self.folder / "old.wav").write_bytes(b"previous")
        voice = "BV074_streaming"
        for cue, nxt in zip(cues, tts_freshness.next_active_starts(cues)):
            cue.update(tts_file="old.wav", voice_type=voice,
                       tts_content_key=tts_freshness.content_key(cue["translated_text"], voice),
                       tts_timing_key=tts_freshness.timing_key(cue, nxt, False))
        main.save_project("test", {"id":"test", "cues": cues})
        main.update_project("test", {"subtitle_style":{"color":"#717171"}})
        requested = []
        def worker(**kw):
            requested.append(kw["text"])
            p = kw["output_path"]
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"synthetic speech")
            return {"duration_ms": 500, "applied_speed": 1.0}
        with patch("backend.capcut_service.TTSWorkerPool.submit", side_effect=worker):
            result = main.synthesize_batch_cues("test", main.BatchTTSPayload(only_needed=True, auto_speed_fit=False))
            self.assertEqual(result["generated_count"], 0)
            for j in (50, 120, 630):
                cues[j]["translated_text"] += " Chờ ta."
            main.update_project("test", {"cues":cues})
            result = main.synthesize_batch_cues("test", main.BatchTTSPayload(only_needed=True, auto_speed_fit=False))
        self.assertEqual(result["generated_count"], 3)
        self.assertEqual(set(requested), {cues[j]["translated_text"] for j in (50,120,630)})

    def test_timing_edit_repaces_without_calling_provider(self):
        cue = self.cue(1) | {"tts_file":"voice.wav", "voice_type":"BV074_streaming", "tts_duration_ms":500}
        cue["tts_content_key"] = tts_freshness.content_key(cue["translated_text"], cue["voice_type"])
        cue["tts_timing_key"] = tts_freshness.timing_key(cue, None, True)
        (self.folder / "voice.wav").write_bytes(b"existing speech")
        main.save_project("test", {"id":"test", "duration_ms":6000, "cues":[cue]})
        cue["end_ms"] += 200
        main.update_project("test", {"cues":[cue]})
        plan = {"cue_plans":{1:{"orig_start_ms":cue["start_ms"], "orig_end_ms":cue["end_ms"],
                                "shifted_start_ms":cue["start_ms"], "voice_speed":1.0}}}
        with patch("backend.capcut_service.TTSWorkerPool.submit") as provider, patch(
             "backend.pacing_engine.solve_pacing", return_value=plan) as pacing:
            result = main.synthesize_batch_cues("test", main.BatchTTSPayload(only_needed=True))
        provider.assert_not_called()
        pacing.assert_called_once()
        self.assertEqual(result["generated_count"], 0)
        self.assertEqual(result["project"]["cues"][0]["tts_timing_key"],
                         tts_freshness.timing_key(cue, None, True))

    def test_legacy_audio_not_marked_current_and_edit_is_stale(self):
        cue = self.cue(1) | {"tts_file":"legacy.mp3", "voice_type":"voice"}
        (self.folder / "legacy.mp3").write_bytes(b"old")
        main.save_project("test", {"id":"test", "cues":[cue]})
        self.assertEqual(tts_freshness.status(cue, self.folder, cue["translated_text"], "voice"), "unverified")
        cue["translated_text"] += " Xin chờ."
        fresh = main.update_project("test", {"cues":[cue]})["cues"][0]
        self.assertEqual(tts_freshness.status(fresh, self.folder, fresh["translated_text"], "voice"), "stale")
        self.assertEqual((self.folder / "legacy.mp3").read_bytes(), b"old")

    def test_empty_tts_output_keeps_old_file_and_queues_retry(self):
        cue = self.cue(1) | {"tts_file":"legacy.mp3", "voice_type":"voice"}
        (self.folder / "legacy.mp3").write_bytes(b"old")
        main.save_project("test", {"id":"test", "cues":[cue]})
        with patch("backend.capcut_service.TTSWorkerPool.submit",
                   return_value={"duration_ms": 500, "applied_speed": 1.0}):
            res = main.synthesize_batch_cues("test", main.BatchTTSPayload(only_needed=True, auto_speed_fit=False))
        self.assertEqual(res["failed_cues"], [{"id":"1", "index":1}])
        self.assertEqual(res["project"]["cues"][0]["tts_file"], "legacy.mp3")
        self.assertEqual((self.folder / "legacy.mp3").read_bytes(), b"old")

    def test_project_snapshot_restores_as_copy_and_refuses_missing_media(self):
        video = self.folder / "source.mp4"
        video.write_bytes(b"fixture")
        main.save_project("test", {"id":"test", "name":"Sample", "video_file":video.name, "cues":[self.cue(1)]})
        point = project_recovery.snapshot(self.folder, main.load_project("test"))
        main.mutate_project("test", lambda p: p["cues"][0].update(translated_text="newer"))
        restored_id = main.restore_project_copy("test", point)["id"]
        self.assertEqual(main.load_project(restored_id)["cues"][0]["translated_text"], self.cue(1)["translated_text"])
        self.assertEqual((self.projects / restored_id / video.name).read_bytes(), b"fixture")
        self.assertEqual(main.load_project("test")["cues"][0]["translated_text"], "newer")
        video.unlink()
        with self.assertRaises(main.HTTPException) as err:
            main.restore_project_copy("test", point)
        self.assertEqual(err.exception.status_code, 409)

    def test_pull_snapshots_live_wal_before_merge(self):
        incoming = KnowledgeTM(self.root / "incoming.db")
        incoming.save_batch([self.cue(2)])
        incoming.export_clean_snapshot(self.root / "packet.db")
        pack = io.BytesIO()
        with zipfile.ZipFile(pack, "w") as z:
            z.write(self.root / "packet.db", "translation_memory.db")
        body = pack.getvalue()
        asset = {"id":1, "size":len(body), "digest":"sha256:" + hashlib.sha256(body).hexdigest(),
                 "name":"knowledge_pack.zip"}
        with contextlib.closing(sqlite3.connect(self.tm.db_path)) as keeper:
            keeper.execute("PRAGMA journal_mode=WAL")
            self.tm.save_batch([self.cue(1)])
            with patch.object(knowledge_sync.requests, "get", return_value=Response(body=body)):
                res = knowledge_sync.knowledge_sync._merge_release("owner/private", {"assets":[asset]}, {})
            backup = self.root / "snapshots" / res["backup_name"]
            with contextlib.closing(sqlite3.connect(backup)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM tm_entries").fetchone()[0], 1)
            self.assertEqual(self.tm.get_stats()["total_entries"], 2)
            self.assertEqual(backup.with_suffix(".db.sha256").read_text().split()[0],
                             hashlib.sha256(backup.read_bytes()).hexdigest())

    def test_remote_bad_upload_never_promotes_or_deletes_legacy_pack(self):
        self._try_push(corrupt=True)

    def test_remote_publish_only_after_verified_download(self):
        self._try_push(corrupt=False)

    def _try_push(self, corrupt):
        svc = knowledge_sync.KnowledgeSyncService()
        legacy = {"id":1, "name":"knowledge_pack.zip"}
        release = {"id":5, "assets":[legacy]}
        order = []
        payload = []
        def get(url, **kwargs):
            if url.endswith("/private"):
                return Response({"private":True})
            if url.endswith("/assets/2"):
                order.append("verify")
                body = payload[0]
                return Response(body=b"corrupt" if corrupt else body)
            return Response(release)
        def upload(url, **kwargs):
            self.assertTrue(kwargs["params"]["name"].startswith("knowledge_pending-"))
            order.append("upload")
            payload.append(kwargs["data"].read())
            return Response({"id":2})
        def promote(url, **kwargs):
            order.append("promote")
            return Response(kwargs["json"])
        with patch.object(svc, "_merge_release", return_value={}), patch.object(knowledge_sync, "_detect_repo_and_token",
             return_value=("owner/private", "fake")), patch.object(knowledge_sync.requests, "get",
             side_effect=get), patch.object(knowledge_sync.requests, "post", side_effect=upload), patch.object(
             knowledge_sync.requests, "patch", side_effect=promote), patch.object(knowledge_sync.requests, "delete") as delete:
            if corrupt:
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    svc.sync_push()
                self.assertEqual(order, ["upload", "verify"])
            else:
                result = svc.sync_push()
                self.assertRegex(result["asset"], svc._versioned_pack)
                self.assertEqual(order, ["upload", "verify", "promote"])
                self.assertEqual(svc._latest_asset({"assets":[legacy, {"id":2,"name":result["asset"]} ]})["id"], 2)
            delete.assert_not_called()

    def test_public_push_is_refused_before_upload(self):
        with patch.object(knowledge_sync, "_detect_repo_and_token", return_value=("owner/public","fake")), \
             patch.object(knowledge_sync.requests, "get", return_value=Response({"private":False})), \
             patch.object(knowledge_sync.requests, "post") as upload:
            with self.assertRaisesRegex(RuntimeError, "riêng tư"):
                knowledge_sync.knowledge_sync.sync_push()
            upload.assert_not_called()

    def test_preflight_missing_video_and_fast_mode_blur(self):
        self.assertTrue(main._export_preflight("test", {}, main.RenderPayload())[2]["errors"])
        (self.folder / "source.mp4").write_bytes(b"video")
        proj = {"video_file":"source.mp4", "duration_ms":60000, "cues":[self.cue(1)],
                "blur_regions":[{"enabled": True}]}
        result = main._export_preflight("test", proj, main.RenderPayload(fast_softsub=True))[2]
        self.assertFalse(result["errors"])
        self.assertTrue(any("vùng mờ" in s for s in result["warnings"]))
        self.assertEqual(result["cue_issues"][0]["status"], "missing")

    def test_real_export_sample_cpu_and_decode(self):
        src = self.folder / "source.mp4"
        subprocess.run([main.FFMPEG_EXE, "-y", "-v","error", "-f","lavfi", "-i",
                        "color=c=blue:s=160x120:r=24:d=2", "-f","lavfi","-i",
                        "sine=frequency=440:sample_rate=48000:duration=2",
                        "-c:v","libx264","-c:a","aac",str(src)], check=True)
        main.save_project("test", {"id":"test", "video_file":src.name, "duration_ms":2000,
                                  "cues":[{"id":"1","index":1,"start_ms":0,"end_ms":1000,
                                           "translated_text":"Đạo hữu.","source_text":"道友。"}],
                                  "video_settings":{"brightness":0.95}})
        with patch("backend.render_service.detect_best_encoder", side_effect=AssertionError("GPU not allowed")):
            data = main.render_project_endpoint("test", main.RenderPayload(start_sec=.25, sample=True, use_gpu=False))
        self.assertTrue(data["export"]["sample_decoded"])
        self.assertEqual(data["export"]["encoder"], "libx264")
        self.assertGreaterEqual(data["export"]["duration_sec"], 1.6)
        self.assertLess(data["export"]["duration_sec"], 1.9)

    def test_lookup_reasons_are_context_specific(self):
        base = self.cue(1) | {"speaker":"Đạo hữu", "listener":"Đạo trưởng"}
        watch_learn.save_approved(self.tm, "film", "tien_hiep", "", base, base["translated_text"])
        cues = [base, base | {"index":2, "listener":""}, base | {"index":3, "listener":"Người khác"}]
        reasons = {}
        hits, _ = watch_learn.lookup(self.tm, "film", "tien_hiep", "", cues, reasons)
        self.assertEqual(set(hits), {1})
        self.assertEqual(reasons, {2:"missing_roles",3:"no_approved_match"})
        with self.tm._connect() as c:
            c.execute("UPDATE tm_context_entries SET conflicted=1")
        hits, _ = watch_learn.lookup(self.tm, "film", "tien_hiep", "", cues, reasons)
        self.assertFalse(hits)
        self.assertEqual(reasons[1], "open_conflict")
