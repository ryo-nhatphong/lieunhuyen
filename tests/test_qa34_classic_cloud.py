"""Cloud classic settings must not read local providers or unapproved history."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main, watch_learn
from backend.gemini_service import GeminiService
from backend.knowledge_tm import KnowledgeTM
from backend.local_llm_service import local_llm_svc
from backend.tab_context import ProjectRoots


BIBLE = {"source": "ai", "bucket": "auto:co_trang", "key_characters": [],
         "setting_summary": "Cổ trang", "pronoun_rules": {"enemy": "Ta - ngươi"}}


def cue(i=1, text="师尊，请留步"):
    return {"id": str(i), "index": i, "source_text": text, "start_ms": 1500*i,
            "end_ms": 1500*i + 1200, "speaker": "Đệ tử",
            "listener": "Sư tôn", "scene_genre": "tien_hiep"}


class ClassicCloudTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tm = KnowledgeTM(self.root / "memory.db")

    def test_old_prompt_for_two_cloud_providers_no_local_or_unapproved_history(self):
        self.tm.save_batch([{**cue(), "translated_text": "Mẫu không được lấy."}],
                           "auto:co_trang", "local:ollama")
        for mode, provider in (("gemini", "_call_gemini"), ("hybrid_deepseek", "_call_openai_compat")):
            with self.subTest(mode=mode):
                svc = GeminiService()
                use_other = "_call_openai_compat" if provider == "_call_gemini" else "_call_gemini"
                prompts = []
                for condense in (False, True):
                    cached = dict(BIBLE, setting_summary="Ngữ cảnh local chưa rõ nguồn")
                    with patch("backend.knowledge_tm.knowledge_tm", self.tm), patch(
                        "backend.auto_context_service.build_auto_story_bible", return_value=BIBLE
                    ) as bible, patch.object(local_llm_svc, "is_available",
                        side_effect=AssertionError("Cloud cannot probe Ollama")), patch.object(
                        self.tm, "get_contextual_few_shot", side_effect=AssertionError("No legacy context")
                    ), patch.object(self.tm, "lookup_fuzzy_hints", side_effect=AssertionError("No legacy hints")), patch.object(
                        svc, provider, return_value=json.dumps([{"index":1,"translated_text":"Sư tôn, xin dừng bước."}])
                    ) as called, patch.object(svc, use_other) as other:
                        res = svc.translate_cues([cue()], [], ["fake-gemini"], mode=mode,
                            classic_cloud=True, name_scope="episode", watch_learn_enabled=True,
                            auto_context_bible=cached, condense_for_dubbing=condense,
                            deepseek_api_keys=["fake-ds"], genre_tags=["hien_dai"])
                    called.assert_called_once()
                    other.assert_not_called()
                    self.assertIsNone(bible.call_args.kwargs["existing_bible"])
                    p = called.call_args.kwargs["prompt"]
                    self.assertIn("Phong cách dịch & Xưng hô nền: Cổ trang", p)
                    self.assertIn('"speaker": "Đệ tử"', p)
                    self.assertNotIn("giong_canh", p)
                    self.assertNotIn("nguoi_nghe", p)
                    self.assertNotIn("Mẫu không được lấy.", p)
                    self.assertEqual(res["cues"][0]["translated_text"], "Sư tôn, xin dừng bước.")
                    prompts.append(p)
                self.assertEqual(*prompts)

    def test_keep_approved_reuse_and_locked_terms(self):
        c1, c2 = cue(), cue(2, "师尊，这是灵剑")
        watch_learn.save_approved(self.tm, "episode", "tien_hiep", "auto:co_trang", c1,
                                  "Sư tôn, xin người dừng bước.")
        watch_learn.save_terms(self.tm, "episode", [{"zh":"灵剑","vi":"Linh Kiếm","kind":"term"}])
        svc = GeminiService()
        with patch("backend.knowledge_tm.knowledge_tm", self.tm), patch(
            "backend.auto_context_service.build_auto_story_bible", return_value=BIBLE
        ), patch.object(svc, "_call_gemini", return_value=json.dumps(
                [{"index":2,"translated_text":"Sư tôn, đây là Linh Kiếm."}]
        )) as called:
            res = svc.translate_cues([c1, c2],[],["fake"],mode="gemini",
                classic_cloud=True, name_scope="episode", genre="tien_hiep")
        prompt = called.call_args.kwargs["prompt"].split("Danh sách câu thoại gốc cần xử lý:",1)
        self.assertIn("Linh Kiếm", prompt[0])
        self.assertIn('"index": 2', prompt[1])
        self.assertNotIn('"index": 1', prompt[1])
        self.assertEqual(res["cues"][0]["translation_origin"], "approved")
        self.assertEqual(res["cues"][0]["translated_text"], "Sư tôn, xin người dừng bước.")

    def test_route_defaults_to_keep_existing_and_old_hybrid_alias_keeps_provider(self):
        with patch.object(main, "PROJECTS_DIR", ProjectRoots(self.root / "projects")), patch.object(
                main, "knowledge_tm", self.tm), patch.object(main, "PROJECT_JOBS", {}), patch.object(
                main, "load_settings", return_value={}
        ):
            main.save_project("episode", {"id":"episode","name":"Film","cues":[
                dict(cue(),translated_text="Bản dịch đã có."), cue(2)]})
            for requested, expected in (("gemini","gemini"),("hybrid_deepseek","deepseek")):
                with patch.object(main.gemini_svc,"translate_cues",side_effect=lambda **kw: {
                    "cues":kw["cues"],"engine":"fake"
                }) as call:
                    out=main.translate_project_cues("episode",main.TranslatePayload(mode=requested))
                self.assertTrue(call.call_args.kwargs["classic_cloud"])
                self.assertTrue(call.call_args.kwargs["skip_translated"])
                self.assertEqual(call.call_args.kwargs["mode"], expected)
                self.assertEqual(out["project"]["cues"][0]["translated_text"],"Bản dịch đã có.")
            with patch.object(main.gemini_svc,"translate_cues") as call:
                with self.assertRaises(main.HTTPException) as err:
                    main.translate_project_cues("episode",main.TranslatePayload(mode="local"))
                self.assertEqual(err.exception.status_code,400)
                call.assert_not_called()

    def test_missing_keys_do_not_probe_local_for_context(self):
        with patch("backend.knowledge_tm.knowledge_tm", self.tm), patch.object(
            local_llm_svc, "is_available", side_effect=AssertionError("Must not probe AI Local")
        ):
            svc = GeminiService()
            with patch.object(svc, "_call_gemini", side_effect=ValueError("Chưa cấu hình Gemini")) as call:
                res = svc.translate_cues([cue()],[],[],mode="gemini",classic_cloud=True)
            call.assert_called_once()
            self.assertEqual(res["failed_batches"],1)


if __name__ == "__main__":
    unittest.main()
