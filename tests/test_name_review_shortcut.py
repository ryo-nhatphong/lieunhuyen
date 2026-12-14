import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import main
from backend.knowledge_tm import KnowledgeTM
from backend.tab_context import ProjectRoots


class NameReviewShortcutTests(unittest.TestCase):
    def test_tts_block_identifies_unapproved_cues_and_review_clears_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tm = KnowledgeTM(root / "fixture.db")
            tm.lock_name("fixture-series", "萧炎", "Tiêu Viêm")
            cues = [
                {"id":"wrong","index":1,"start_ms":0,"end_ms":800,
                 "source_text":"萧炎来了","translated_text":"Tiêu Diễm tới rồi."},
                {"id":"right","index":2,"start_ms":1200,"end_ms":1800,
                 "source_text":"萧炎笑了","translated_text":"Tiêu Viêm bật cười."},
            ]
            with patch.object(main, "PROJECTS_DIR", ProjectRoots(root / "projects")), patch.object(main, "knowledge_tm", tm):
                main.save_project("episode", {"id":"episode","name":"Tập thử",
                                              "name_scope":"fixture-series","cues":cues})
                for handler, payload in [(main.synthesize_single_cue, main.SingleTTSPayload(cue_id="wrong")),
                                         (main.synthesize_batch_cues, main.BatchTTSPayload())]:
                    with self.assertRaises(main.HTTPException) as err:
                        handler("episode", payload)
                    self.assertEqual(err.exception.status_code, 409)
                    detail = err.exception.detail
                    self.assertEqual(detail["code"], "NAME_REVIEW_REQUIRED")
                    self.assertEqual(detail["cue_ids"], ["wrong"])
                    self.assertEqual(detail["cue_indices"], [1])
                    self.assertEqual(detail["pending_count"], 1)
                self.assertEqual([c["cue_id"] for c in main.review_names("episode")["affected"]], ["wrong"])
                main.approve_name_review("episode", main.NameReviewInput(
                    cue_id="wrong", previous="Tiêu Diễm tới rồi.", text="Tiêu Viêm tới rồi."))
                self.assertEqual(main.review_names("episode")["affected"], [])
