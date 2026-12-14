"""Regression scenarios found in the isolated QA32 audit; never use real API credentials."""
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from backend import main
from backend.knowledge_tm import KnowledgeTM
from backend.tab_context import ProjectRoots


class QA33Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.projects = ProjectRoots(root / "projects")
        self.folder = self.projects / "episode"
        stack = ExitStack()
        self.addCleanup(stack.close)
        for name, value in {
            "PROJECTS_DIR": self.projects, "PROJECT_JOBS": {},
            "knowledge_tm": KnowledgeTM(root / "test.db"),
            "load_settings": lambda: {},
        }.items():
            stack.enter_context(patch.object(main, name, value))

    def put_episode(self, **extra):
        return main.save_project("episode", {
            "id": "episode", "name": "Tập mẫu", "duration_ms": 7000,
            "cues": [{"id": "a", "index": 1, "start_ms": 1000, "end_ms": 2300,
                      "source_text": "道友請留步", "translated_text": "Xin dừng bước."}],
            **extra,
        })

    def test_translation_does_not_override_an_edit_between_checkpoint_and_finish(self):
        self.put_episode()
        def fake_translate(**kw):
            kw["cues"][0]["translated_text"] = "Mốc do AI tạo."
            kw["checkpoint_callback"](kw["cues"])
            main.mutate_project("episode", lambda p: p["cues"][0].update(
                translated_text="Người dùng sửa trong tab khác."))
            kw["cues"][0]["translated_text"] = "Kết quả hoàn tất do AI tạo."
            return {"cues": kw["cues"], "engine": "test"}
        with patch.object(main.gemini_svc, "translate_cues", side_effect=fake_translate):
            with self.assertRaises(main.HTTPException) as error:
                main.translate_project_cues("episode", main.TranslatePayload(skip_translated=False))
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(main.load_project("episode")["cues"][0]["translated_text"],
                         "Người dùng sửa trong tab khác.")

    def test_translation_keeps_unrelated_style_edits_and_can_checkpoint(self):
        self.put_episode()
        def fake_translate(**kw):
            kw["bible_callback"]({"bucket":"ancient"}, "ancient")
            kw["cues"][0]["translated_text"] = "AI ghi bản dịch."
            kw["checkpoint_callback"](kw["cues"])
            main.update_project("episode", {"subtitle_style":{"color":"#21ffff"}})
            return {"cues": kw["cues"], "engine": "test"}
        with patch.object(main.gemini_svc, "translate_cues", side_effect=fake_translate):
            result = main.translate_project_cues("episode", main.TranslatePayload(skip_translated=False))
        self.assertEqual(result["project"]["cues"][0]["translated_text"], "AI ghi bản dịch.")
        self.assertEqual(result["project"]["subtitle_style"]["color"], "#21ffff")

    def test_pacing_does_not_move_a_manually_dragged_cue_back(self):
        from backend import tts_freshness
        import shutil
        import wave
        episode = self.put_episode(pacing_plan={"enabled":True,"segments":[]})
        cue = episode["cues"][0]
        voice = "BV074_streaming"
        cue.update(orig_start_ms=1000, orig_end_ms=2300, tts_file="voice.wav",
                   voice_type=voice, tts_duration_ms=500, tts_raw_trimmed_ms=500,
                   tts_content_key=tts_freshness.content_key(cue["translated_text"],voice),
                   tts_timing_key=tts_freshness.timing_key(cue, None, True))
        with wave.open(str(self.folder / "voice.wav"),"wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(bytes(24000))
        main.save_project("episode", episode)
        cue.update(start_ms=2600, end_ms=3900)
        main.update_project("episode", {"cues":[cue]})
        def normalize(**kw):
            kw["out_path"].parent.mkdir(exist_ok=True)
            shutil.copyfile(kw["in_path"],kw["out_path"])
        with patch.object(main.CapCutService, "_normalize_and_resample_audio", side_effect=normalize), patch(
             "backend.capcut_service.TTSWorkerPool.submit", side_effect=AssertionError("No fresh synthesis needed")):
            result = main.synthesize_batch_cues("episode", main.BatchTTSPayload(only_needed=True))
        final = result["project"]["cues"][0]
        self.assertEqual((final["start_ms"],final["orig_start_ms"],final["orig_end_ms"]),(2600,2600,3900))
        self.assertEqual(result["generated_count"], 0)

    def test_turning_off_slowdown_rebuilds_pacing_without_calling_tts(self):
        from backend import tts_freshness
        from backend.pacing_engine import solve_pacing
        import shutil
        episode = self.put_episode(pacing_plan={"enabled": True, "segments": []})
        cue = episode["cues"][0]
        voice = "BV074_streaming"
        cue.update(voice_type=voice, tts_file="tts/voice.wav", tts_duration_ms=800,
                   tts_raw_trimmed_ms=800, tts_baked_speed=1.08,
                   tts_content_key=tts_freshness.content_key(cue["translated_text"],voice),
                   tts_timing_key=tts_freshness.timing_key(cue, None, True))
        (self.folder / "tts").mkdir()
        (self.folder / cue["tts_file"]).write_bytes(b"existing audio placeholder")
        main.save_project("episode", episode)
        with patch("backend.pacing_engine.solve_pacing", wraps=solve_pacing) as pacing, patch(
             "backend.capcut_service.TTSWorkerPool.submit") as provider, patch.object(
             main.CapCutService,"_normalize_and_resample_audio",
             side_effect=lambda **kw: shutil.copyfile(kw["in_path"],kw["out_path"])):
            res = main.synthesize_batch_cues("episode", main.BatchTTSPayload(
                only_needed=True, enable_video_slowdown=False, base_speed=1.08))
        provider.assert_not_called()
        pacing.assert_called_once()
        self.assertFalse(res["project"]["pacing_plan"]["enabled"])

    def test_restoring_a_project_keeps_the_bgm_from_its_snapshot(self):
        import asyncio
        import io
        from backend import project_recovery
        self.put_episode(video_file="video.mp4")
        (self.folder / "video.mp4").write_bytes(b"synthetic video")
        def upload(content):
            return asyncio.run(main.upload_bgm_file("episode", main.UploadFile(
                file=io.BytesIO(content), filename="music.mp3")))
        first = upload(b"first audio")
        point = project_recovery.snapshot(self.folder, first)
        second = upload(b"second audio")
        result = main.restore_project_copy("episode", point)
        restored = main.load_project(result["id"])
        self.assertEqual((self.projects / result["id"] / restored["bgm_file"]).read_bytes(), b"first audio")
        self.assertEqual((self.folder / second["bgm_file"]).read_bytes(), b"second audio")
