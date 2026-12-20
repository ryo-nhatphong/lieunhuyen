import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main
from backend.knowledge_tm import KnowledgeTM
from backend.tab_context import ProjectRoots


class BatchTTSRegression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.tm = KnowledgeTM(root / "fixture.db")
        self.projects = ProjectRoots(root / "projects")
        for p in (patch.object(main, "PROJECTS_DIR", self.projects), patch.object(main, "knowledge_tm", self.tm),
                  patch.object(main, "PROJECT_JOBS", {})):
            p.start()
            self.addCleanup(p.stop)

    def episode(self, cues):
        return main.save_project("batch-qa", {"id":"batch-qa","name":"Tập mẫu","cues":cues,"duration_ms":3000})

    def row(self, i, **kwargs):
        return {"id":f"c{i}", "index":i, "source_text":f"我们到了{i}", "translated_text":f"Chúng ta tới nơi {i} rồi.",
                "start_ms":(i-1)*1000,"end_ms":i*1000} | kwargs

    @staticmethod
    def success_audio(**kwargs):
        path = kwargs["output_path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic audio")
        return {"duration_ms":500,"raw_duration_ms":500,"applied_speed":1.0}

    def test_auto_resume_after_first_twenty_and_retry_only_missing(self):
        from backend import cancellation
        self.episode([self.row(i) for i in range(1, 32)])
        calls = []
        def submit(texts, voice, resource_id, **kw):
            calls.append((texts, voice))
            if len(calls) == 2:
                raise cancellation.TaskCancelled()
            return [{"text": t, "url": t} for j, t in enumerate(texts)
                    if len(texts) != 11 or j != 3]

        def download(art, out_path, **kw):
            return self.success_audio(output_path=out_path)

        args = main.BatchTTSPayload(only_needed=True, auto_speed_fit=False)
        with patch("backend.sami.is_configured", return_value=False), \
             patch("backend.capcut_tts_native.submit_and_query_multicue", side_effect=submit), \
             patch.object(main.capcut_svc, "process_multicue_artifact", side_effect=download), \
             patch.object(main.capcut_svc, "_resolve_voice_cached", return_value=("BV074_streaming","RID")):
            first = main.synthesize_batch_cues("batch-qa", args)
            self.assertTrue(first["cancelled"])
            self.assertEqual(first["generated_count"], 20)
            second = main.synthesize_batch_cues("batch-qa", args)
            self.assertEqual(second["generated_count"], 11)
            job = main.get_project_progress("batch-qa")
            self.assertEqual(job["eta_sec"], 0)
            self.assertIn("lồng tiếng 11 câu", job["detail"])
            self.assertEqual(second["skipped_existing_count"], 20)
            self.assertEqual(second["failed_count"], 0)
            self.assertEqual([len(t) for t,v in calls], [20,11,11,1])
            self.assertEqual({v for t,v in calls}, {"BV074_streaming"})
            self.assertEqual(calls[-1][0], [calls[2][0][3]])
            again = main.synthesize_batch_cues("batch-qa", args)
            self.assertEqual(again["skipped_existing_count"], 31)
            self.assertEqual(len(calls),4)

    def test_batch_never_changes_narrator(self):
        self.episode([self.row(1)])
        with patch("backend.capcut_service.TTSWorkerPool.submit", side_effect=self.success_audio) as submit:
            main.synthesize_batch_cues("batch-qa", main.BatchTTSPayload(auto_speed_fit=False))
            self.assertFalse(submit.call_args.kwargs["allow_edge_fallback"])

    def test_concurrent_subtitle_edit_is_not_replaced_by_batch_checkpoint(self):
        self.episode([self.row(1, tts_file="tts/old.mp3")])
        original = self.projects / "batch-qa" / "tts/old.mp3"
        original.parent.mkdir()
        original.write_bytes(b"older usable audio")
        generated = []

        def finish_and_edit(**kwargs):
            result = self.success_audio(**kwargs)
            generated.append(kwargs["output_path"])
            main.mutate_project("batch-qa", lambda p: p["cues"][0].update(translated_text="Câu đã sửa.",
                                                                          tts_file=None))
            return result

        with patch("backend.capcut_service.TTSWorkerPool") as pool:
            pool.return_value.__enter__.return_value.submit.side_effect = finish_and_edit
            with self.assertRaises(main.HTTPException) as conflict:
                main.synthesize_batch_cues("batch-qa", main.BatchTTSPayload(auto_speed_fit=False))
        self.assertEqual(conflict.exception.status_code, 409)
        row = main.load_project("batch-qa")["cues"][0]
        self.assertEqual(row["translated_text"], "Câu đã sửa.")
        self.assertIsNone(row["tts_file"])
        self.assertTrue(original.exists())
        self.assertFalse(generated[0].exists())

    def test_identical_words_by_different_speakers_stay_separate(self):
        cues = [self.row(1, source_text="不行", translated_text="Không được.", speaker="A"),
                self.row(2, source_text="不行", translated_text="Không được.", speaker="B")]
        self.episode(cues)
        with patch("backend.capcut_service.TTSWorkerPool") as pool:
            pool.return_value.__enter__.return_value.submit.side_effect = self.success_audio
            result = main.synthesize_batch_cues("batch-qa", main.BatchTTSPayload(auto_speed_fit=False))
        self.assertEqual([row["id"] for row in result["project"]["cues"]], ["c1", "c2"])
        self.assertEqual(result["generated_count"], 2)

    def test_overlap_repair_preserves_different_translations_of_same_source(self):
        cues = [self.row(1, source_text="师尊来了", translated_text="Sư tôn đã đến."),
                self.row(2, source_text="师尊来了", translated_text="Sư phụ đã đến.")]
        project = self.episode(cues)
        self.assertEqual(main._fix_tts_overlaps_inplace("batch-qa", project), 0)
        self.assertEqual([row["id"] for row in project["cues"]], ["c1", "c2"])

    def test_name_correction_invalidates_old_pacing_and_audio_measurements(self):
        self.episode([self.row(1, tts_file="tts/old.mp3", tts_engine="capcut",
                              tts_duration_ms=1200, tts_raw_trimmed_ms=2300,
                              tts_baked_speed=1.33, tts_baked_duration_ms=1200,
                              tts_playback_rate=1.18, over_speed=True, tts_locked=True)])
        main.mutate_project("batch-qa", lambda p: p.update(pacing_plan={
            "enabled": True, "segments":[{"orig_start_ms":0,"orig_end_ms":1000,"video_speed":.8}]}))
        saved = main.approve_name_review("batch-qa", main.NameReviewInput(
            cue_id="c1", previous="Chúng ta tới nơi 1 rồi.", text="Chúng ta đến nơi rồi."))
        self.assertEqual(saved["pacing_plan"], {"enabled":False,"segments":[],"stale":True})
        cue = saved["cues"][0]
        for key in ("tts_file","tts_duration_ms","tts_raw_trimmed_ms","tts_baked_speed",
                    "tts_baked_duration_ms","tts_playback_rate","tts_engine","over_speed"):
            self.assertNotIn(key, cue)
        self.assertTrue(cue["tts_locked"])
        self.assertEqual(cue["start_ms"], 0)

    def test_batch_cache_does_not_reuse_audio_when_case_changes_roman_pronunciation(self):
        from backend.capcut_service import sanitize_vietnamese_tts_text
        from backend.tab_context import ContextPool
        vis = ["Vua Henry VI đến rồi.", "Vua Henry vi đến rồi."]
        self.episode([self.row(i+1, translated_text=text) for i,text in enumerate(vis)])
        spoken = []

        def synthesize(**kwargs):
            spoken.append(sanitize_vietnamese_tts_text(kwargs["text"]))
            return self.success_audio(**kwargs)

        with patch("backend.capcut_service.TTSWorkerPool") as worker, patch(
            "backend.tab_context.ContextPool", side_effect=lambda **_kwargs: ContextPool(max_workers=1)
        ), patch("backend.pacing_engine.solve_pacing", return_value={"cue_plans":{},"segments":[],"enabled":False}):
            worker.return_value.__enter__.return_value.submit.side_effect = synthesize
            output = main.synthesize_batch_cues("batch-qa", main.BatchTTSPayload(auto_speed_fit=True))
        self.assertEqual(output["generated_count"], 2)
        self.assertEqual(spoken, ["Vua Henry VI đến rồi.", "Vua Henry vy đến rồi."])
