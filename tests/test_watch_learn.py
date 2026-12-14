import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main, watch_learn as wl
from backend.gemini_service import GeminiService
from backend.knowledge_tm import KnowledgeTM
from backend.local_llm_service import local_llm_svc
from backend.tab_context import ProjectRoots

gemini_svc = GeminiService()


def cue(index=1, **kwargs):
    return dict(id=f"c{index}", index=index, source_text="师尊今日终于来了", speaker="Đệ tử",
                listener="Sư tôn", start_ms=0, end_ms=2600) | kwargs


class WatchLearnQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tm = KnowledgeTM(self.root / "memory.db")

    def test_exact_needs_film_roles_and_effective_scene(self):
        row = cue(scene_genre="cung_dau")
        self.assertEqual(wl.save_approved(self.tm, "film-a", "xuyen_khong", "auto:co_trang",
                                          row, "Sư tôn, người đến rồi."), 1)
        examples = [row, cue(2, scene_genre="hoc_duong"), cue(3, listener="Đồng môn", scene_genre="cung_dau"),
                    cue(4, listener="", scene_genre="cung_dau"), cue(5, speaker="Nhân vật", scene_genre="cung_dau"),
                    cue(6, source_text=row["source_text"]+"?", scene_genre="cung_dau")]
        hits, misses = wl.lookup(self.tm, "film-a", "xuyen_khong", "auto:co_trang", examples)
        self.assertEqual(hits, {1: "Sư tôn, người đến rồi."})
        self.assertEqual([c["index"] for c in misses], [2,3,4,5,6])
        self.assertFalse(wl.lookup(self.tm, "film-b", "xuyen_khong", "auto:co_trang", [row])[0])

    def test_fuzzy_does_not_cross_roles_films_negation_numbers_or_locked_names(self):
        old = cue(source_text="萧炎今天可以带三个人守住山门")
        wl.save_approved(self.tm, "film", "vo_hiep", "", old, "Tiêu Viêm có thể dẫn ba người giữ sơn môn.")
        variants = [cue(2, source_text="萧炎明天可以带三个人守住山门"),
                    cue(3, source_text="萧炎今天不可以带三个人守住山门"),
                    cue(4, source_text="萧炎今天可以带四个人守住山门"),
                    cue(5, source_text="韩立今天可以带三个人守住山门"),
                    cue(6, source_text="萧炎明天可以带三个人守住山门", listener="Đồng môn"),
                    cue(7, source_text="萧炎明天可以带三个人守住山门", scene_genre="hoc_duong")]
        args = ("film", "vo_hiep", "", variants, ("萧炎", "韩立"))
        self.assertEqual(set(wl.hints(self.tm, *args)), {2})
        self.assertEqual(wl.hints(self.tm, "other", *args[1:]), {})

    def test_conflict_keeps_both_approved_texts_and_blocks_auto_reuse_until_reviewed(self):
        other = KnowledgeTM(self.root / "incoming.db")
        row = cue()
        args = ("film", "tien_hiep", "", row)
        a, b = "Sư tôn, người đến rồi.", "Sư tôn đã tới."
        wl.save_approved(self.tm, *args, a)
        wl.save_approved(other, *args, b)
        self.tm.merge_from_sqlite(other.db_path)
        self.assertEqual(wl.lookup(self.tm, *args[:3], [row])[0], {})
        conflict = wl.conflicts(self.tm, "film")[0]
        self.assertEqual((conflict["current"], conflict["alternative"]), (a,b))
        wl.save_approved(self.tm, *args, a)  # Reviewer keeps first variant.
        self.tm.merge_from_sqlite(other.db_path)  # Same remote edit is idempotent.
        self.assertEqual(wl.lookup(self.tm, *args[:3], [row])[0], {1:a})
        self.assertEqual(wl.conflicts(self.tm, "film"), [])

    def test_terms_are_series_scoped_and_deletions_sync(self):
        other = KnowledgeTM(self.root / "terms.db")
        item = {"zh": "师尊", "vi": "Sư tôn", "kind": "address"}
        wl.save_terms(other, "film-a", [item])
        self.tm.merge_from_sqlite(other.db_path)
        self.assertEqual(wl.terms_for_film(self.tm, "film-a"), [item])
        self.assertEqual(wl.terms_for_film(self.tm, "film-b"), [])
        wl.save_terms(other, "film-a", [])
        self.tm.merge_from_sqlite(other.db_path)
        self.assertEqual(wl.terms_for_film(self.tm, "film-a"), [])

    def test_gemini_only_receives_misses_and_scene_instructions(self):
        stored = cue(scene_genre="tien_hiep")
        wl.save_approved(self.tm, "film", "xuyen_khong", "auto:co_trang",
                         stored, "Sư tôn, người đến rồi.")
        inputs = [stored, cue(2, scene_genre="hoc_duong", listener="Giáo viên")]
        bible = {"bucket": "auto:co_trang", "key_characters": [], "setting_summary": "Cổ trang"}
        with patch("backend.knowledge_tm.knowledge_tm", self.tm), patch(
            "backend.auto_context_service.build_auto_story_bible", return_value=bible
        ), patch.object(gemini_svc, "_call_gemini", return_value=json.dumps(
            [{"index": 2, "translated_text": "Thầy đến rồi ạ."}]
        )) as called:
            result = gemini_svc.translate_cues(inputs, [], ["fake"], genre="xuyen_khong", mode="gemini",
                name_scope="film", watch_learn_enabled=True, genre_tags=["hoc_duong"])
        self.assertEqual(called.call_count, 1)
        prompt = called.call_args.kwargs["prompt"]
        self.assertIn('"index": 2', prompt)
        self.assertNotIn('"index": 1', prompt.split("Danh sách câu thoại gốc cần xử lý:", 1)[1])
        self.assertNotIn("Sư tôn, người đến rồi.", prompt)
        self.assertIn('"nguoi_nghe": "Giáo viên"', prompt)
        self.assertIn("Học đường", prompt)
        self.assertIn("Xuyên không", prompt)
        self.assertEqual(result["cues"][0]["translated_text"], "Sư tôn, người đến rồi.")
        self.assertEqual(result["cues"][1]["translated_text"], "Thầy đến rồi ạ.")
        self.assertEqual(self.tm.get_stats()["scoped_entries"], 1)

    def test_local_provider_receives_scene_and_roles(self):
        with patch.object(local_llm_svc, "_call_ollama_json", return_value={"items":[]}) as called:
            local_llm_svc.translate_batch([cue(scene_genre="kinh_di")], model="fixture",
                cue_context_fn=lambda c: wl.cue_prompt_fields(c, "xuyen_khong", "auto:co_trang"))
        prompt = called.call_args.args[1]
        self.assertIn("Kinh dị", prompt)
        self.assertIn("Sư tôn", prompt)
        self.assertIn("Đệ tử", prompt)

    def test_save_api_persists_project_scope_and_uses_locked_terms(self):
        roots = ProjectRoots(self.root / "projects")
        with patch.object(main, "knowledge_tm", self.tm), patch.object(main, "PROJECTS_DIR", roots):
            main.save_project("p1", {"id":"p1","name_scope":"series","genre":"xuyen_khong",
                                     "style_profile":"auto:co_trang","cues":[cue(scene_genre="tien_hiep")]})
            main.save_project("p2", {"id":"p2","name_scope":"series","genre":"xuyen_khong"})
            main.set_tm_terms("p1", main.WatchLearnTermsPayload(revision=main.get_tm_terms("p1")["revision"], terms=[{"zh":"师尊","vi":"Sư tôn","kind":"address"}]))
            self.assertEqual(main.get_tm_terms("p2")["terms"][0]["vi"], "Sư tôn")
            base = dict(project_id="p1", cue_id="c1", source_text=cue()["source_text"])
            with self.assertRaises(main.HTTPException) as wrong:
                main.save_knowledge_cue(main.KnowledgeSaveCuePayload(**base, translated_text="Thầy đến rồi."))
            self.assertEqual(wrong.exception.status_code, 409)
            result = main.save_knowledge_cue(main.KnowledgeSaveCuePayload(**base, translated_text="Sư tôn đến rồi."))
            self.assertEqual(result["saved"], 1)
            self.assertEqual(self.tm.get_stats()["scoped_entries"], 1)

    def test_stale_series_term_editor_cannot_erase_another_tabs_changes(self):
        with patch.object(main, "knowledge_tm", self.tm), patch.object(main, "load_project", side_effect=
                          lambda pid: {"id": pid, "name_scope": "shared-series"}):
            a = main.get_tm_terms("episode-a")
            b = main.get_tm_terms("episode-b")
            self.assertEqual(a.get("revision"), b.get("revision"))
            main.set_tm_terms("episode-a", main.WatchLearnTermsPayload(
                revision=a.get("revision", "legacy"), terms=[{"zh":"师尊","vi":"Sư tôn"}]))
            with self.assertRaises(main.HTTPException) as conflict:
                main.set_tm_terms("episode-b", main.WatchLearnTermsPayload(
                    revision=b.get("revision", "legacy"), terms=[{"zh":"宗门","vi":"Tông môn"}]))
            self.assertEqual(conflict.exception.status_code, 409)
            self.assertEqual([t["zh"] for t in main.get_tm_terms("episode-a")["terms"]], ["师尊"])

    def test_term_override_can_be_approved_when_older_name_uses_same_source(self):
        with patch.object(main, "knowledge_tm", self.tm), patch.object(main, "load_project", return_value={
            "id":"p","name_scope":"series","genre":"tien_hiep","cues":[cue()]
        }):
            self.tm.lock_name("series", "师尊", "Sư phụ")
            wl.save_terms(self.tm, "series", [{"zh":"师尊","vi":"Sư tôn","kind":"address"}])
            result = main.save_knowledge_cue(main.KnowledgeSaveCuePayload(
                project_id="p", cue_id="c1", source_text=cue()["source_text"], translated_text="Sư tôn đã đến."))
            self.assertEqual(result["saved"], 1)

    def test_conflict_snapshot_does_not_reopen_review_but_new_alternative_blocks_reuse(self):
        conflict_copy = KnowledgeTM(self.root / "conflict-copy.db")
        variant = KnowledgeTM(self.root / "variant.db")
        row = cue()
        scope = ("film", "tien_hiep", "")
        approved = "Sư tôn, người đến rồi."
        wl.save_approved(self.tm, *scope, row, approved)
        conflict_copy.merge_from_sqlite(self.tm.db_path)
        wl.save_approved(variant, *scope, row, "Sư tôn đã tới.")
        conflict_copy.merge_from_sqlite(variant.db_path)
        self.tm.merge_from_sqlite(variant.db_path)
        wl.save_approved(self.tm, *scope, row, approved)
        self.tm.merge_from_sqlite(conflict_copy.db_path)
        self.assertEqual(wl.lookup(self.tm, *scope, [row])[0], {1:approved})
        wl.save_approved(variant, *scope, row, "Sư tôn vừa đến.")
        conflict_copy.merge_from_sqlite(variant.db_path)
        self.tm.merge_from_sqlite(conflict_copy.db_path)
        self.assertEqual(wl.lookup(self.tm, *scope, [row])[0], {})
        self.assertEqual([r["alternative"] for r in wl.conflicts(self.tm, "film")], ["Sư tôn vừa đến."])

    def test_fuzzy_hint_distinguishes_cannot_from_will_not(self):
        row = cue(source_text="萧炎今天不能带三个人守住山门")
        same_modality = cue(2, source_text="萧炎明天不能带三个人守住山门")
        different_modality = cue(3, source_text="萧炎今天不会带三个人守住山门")
        wl.save_approved(self.tm, "film", "vo_hiep", "", row, "Tiêu Viêm không thể dẫn ba người giữ sơn môn.")
        self.assertEqual(set(wl.hints(self.tm, "film", "vo_hiep", "", [same_modality, different_modality])), {2})

    def test_term_revision_cannot_be_used_for_another_series(self):
        original = wl.terms_snapshot(self.tm, "old-series")
        with self.assertRaises(wl.TermRevisionConflict):
            wl.save_terms_snapshot(self.tm, "new-series", [{"zh":"师尊","vi":"Sư tôn"}],
                                   expected_revision=original["revision"])
