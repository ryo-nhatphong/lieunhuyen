import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main
from backend.knowledge_tm import KnowledgeTM
from backend.tab_context import ProjectRoots


class NameTTSRegression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tm = KnowledgeTM(self.root / "tm.db")
        self.projects = ProjectRoots(self.root / "projects")
        for patcher in (patch.object(main, "PROJECTS_DIR", self.projects), patch.object(main, "knowledge_tm", self.tm)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def episode(self, pid="episode", scope="series", text="Tiêu Viêm đến rồi.", **cue_fields):
        cue = {"id":"c1", "index":1, "source_text":"萧炎来了", "translated_text":text,
               "start_ms":0, "end_ms":1600} | cue_fields
        return main.save_project(pid, {"id":pid, "name":"Tập mẫu", "name_scope":scope, "cues":[cue]})

    def test_completed_voice_cannot_overwrite_edits_made_during_synthesis(self):
        self.episode(tts_file="tts/old.mp3")
        old = self.projects / "episode" / "tts/old.mp3"
        old.parent.mkdir()
        old.write_bytes(b"previous audio")
        generated = []

        def fake_provider(**kwargs):
            path = kwargs["output_path"]
            path.write_bytes(b"stale audio")
            generated.append(path)
            main.mutate_project("episode", lambda project: project["cues"][0].update(
                translated_text="Tiêu Viêm vừa đến.", tts_file="tts/current.mp3"))
            return {"duration_ms":1000,"applied_speed":1.0}

        with patch.object(main.capcut_svc, "generate_tts_file", side_effect=fake_provider):
            with self.assertRaises(main.HTTPException) as error:
                main.synthesize_single_cue("episode", main.SingleTTSPayload(cue_id="c1"))
        self.assertEqual(error.exception.status_code, 409)
        result = main.load_project("episode")["cues"][0]
        self.assertEqual(result["translated_text"], "Tiêu Viêm vừa đến.")
        self.assertEqual(result["tts_file"], "tts/current.mp3")
        self.assertTrue(old.is_file())
        self.assertFalse(generated[0].exists())

    def test_review_and_voiceover_use_the_same_film_terms_as_watch_and_learn(self):
        main.watch_learn.save_terms(self.tm, "series", [
            {"zh":"萧炎", "vi":"Tiêu Viêm", "kind":"name"},
        ])
        self.episode(text="Tiêu Diễm đến rồi.")
        self.assertEqual([row["cue_id"] for row in main.review_names("episode")["affected"]], ["c1"])
        for handler,payload in [(main.synthesize_single_cue, main.SingleTTSPayload(cue_id="c1")),
                                (main.synthesize_batch_cues, main.BatchTTSPayload())]:
            with self.assertRaises(main.HTTPException) as error:
                handler("episode", payload)
            self.assertEqual(error.exception.detail["code"], "NAME_REVIEW_REQUIRED")
        # A previously locked legacy reading must not veto the new explicit film setting.
        self.tm.lock_name("series", "萧炎", "Tiêu Diễm")
        main.approve_name_review("episode", main.NameReviewInput(
            cue_id="c1", previous="Tiêu Diễm đến rồi.", text="Tiêu Viêm đến rồi."))
        def fake_voice(**kwargs):
            dest = kwargs["output_path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"test audio")
            return {"duration_ms": 1000, "applied_speed": 1.0}
        with patch.object(main.capcut_svc, "generate_tts_file", side_effect=fake_voice) as tts:
            result = main.synthesize_single_cue("episode", main.SingleTTSPayload(cue_id="c1"))
        self.assertEqual(result["cue"]["translated_text"], "Tiêu Viêm đến rồi.")
        self.assertEqual(tts.call_args.kwargs["text"], "Tiêu Viêm đến rồi.")

    def test_approving_a_name_preserves_another_tabs_concurrent_project_edit(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        self.episode(text="Tiêu Diễm đến rồi.")
        self.tm.lock_name("series", "萧炎", "Tiêu Viêm")
        checked = threading.Event()
        resume = threading.Event()
        editing = threading.Event()
        original = main.film_names.pending

        def slow_review(cue, rules):
            checked.set()
            if not resume.wait(5):
                raise RuntimeError("test did not release name review")
            return original(cue, rules)

        def edit_elsewhere():
            editing.set()
            return main.mutate_project("episode", lambda p: p.update(name="Tên tập đã chỉnh ở tab khác"))

        with patch.object(main.film_names, "pending", side_effect=slow_review), ThreadPoolExecutor(2) as workers:
            approval = workers.submit(main.approve_name_review, "episode", main.NameReviewInput(
                cue_id="c1", previous="Tiêu Diễm đến rồi.", text="Tiêu Viêm đến rồi."))
            try:
                self.assertTrue(checked.wait(3))
                edit = workers.submit(edit_elsewhere)
                self.assertTrue(editing.wait(3))
                from concurrent.futures import wait
                wait([edit], timeout=.5)
            finally:
                resume.set()
            approval.result(5)
            edit.result(5)
        data = main.load_project("episode")
        self.assertEqual(data["name"], "Tên tập đã chỉnh ở tab khác")
        self.assertEqual(data["cues"][0]["translated_text"], "Tiêu Viêm đến rồi.")

    def test_name_approval_does_not_follow_the_episode_to_a_different_series(self):
        self.episode(text="Vị thiếu hiệp vừa đến.")
        for scope in ("series", "other-series"):
            self.tm.lock_name(scope, "萧炎", "Tiêu Viêm")
        approved = main.approve_name_review("episode", main.NameReviewInput(
            cue_id="c1", previous="Vị thiếu hiệp vừa đến.", text="Vị thiếu hiệp vừa đến."))
        stamp = approved["cues"][0]["name_approval"]
        same = main.set_name_scope("episode", main.FilmScopeInput(scope="series"))
        self.assertEqual(same["cues"][0]["name_approval"], stamp)
        moved = main.set_name_scope("episode", main.FilmScopeInput(scope="other-series"))
        self.assertNotIn("name_approval", moved["cues"][0])
        self.assertEqual([r["cue_id"] for r in main.review_names("episode")["affected"]], ["c1"])

    def test_review_skips_unreadable_other_record_and_flags_incomplete_scan(self):
        self.tm.lock_name("series", "萧炎", "Tiêu Viêm")
        self.episode(text="Tiêu Diễm đến rồi.")
        self.episode("second-episode", text="Tiêu Diễm tới rồi.")
        damaged = self.projects / "damaged"
        damaged.mkdir()
        (damaged / "project.json").write_text('{"id":')
        result = main.review_names("episode")
        self.assertEqual({r["project_id"] for r in result["affected"]}, {"episode", "second-episode"})
        self.assertEqual(result["unreadable_projects"], 1)
