import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend.capcut_service import CapCutService, sanitize_vietnamese_tts_text


class ViPronunciationQA(unittest.TestCase):
    def test_lowercase_words_and_proper_names_are_not_roman_numerals(self):
        original = "Trong phạm vi này, Tường Vi sẽ tu vi; hành vi phải đúng mực."
        self.assertEqual(sanitize_vietnamese_tts_text(original),
                         "Trong phạm vy này, Tường Vy sẽ tu vy; hành vy phải đúng mực.")
        self.assertEqual(sanitize_vietnamese_tts_text("Hoàng đế Vi dùng vị thuốc việt quất."),
                         "Hoàng đế Vy dùng vị thuốc việt quất.")

    def test_explicit_roman_markers_keep_numeral_and_do_not_affect_next_word(self):
        original = "Chương VI: Tu vi. Tập số VI. Phần (VI). Chương vi; Vua Henry VI."
        expected = "Chương VI: Tu vy. Tập số VI. Phần (VI). Chương VI; Vua Henry VI."
        self.assertEqual(sanitize_vietnamese_tts_text(original), expected)

    def test_prepared_text_reaches_primary_and_fallback_engines(self):
        service = CapCutService()
        original = "Tu vi của Tường Vi tăng từ Chương VI."
        expected = "Tu vy của Tường Vy tăng từ Chương VI."
        for fail in (False, True):
            with self.subTest(fallback=fail), tempfile.TemporaryDirectory() as tmp:
                client = Mock()
                if fail:
                    client.generate_speech.side_effect = RuntimeError("fixture fallback")
                output = Path(tmp) / "cue.mp3"
                with patch.object(service, "_get_thread_client", return_value=client), \
                     patch.object(service, "_resolve_voice_cached", return_value=("voice", "id")), \
                     patch.object(service, "_run_edge_tts_fallback") as fallback, \
                     patch.object(service, "_normalize_and_resample_audio"), \
                     patch("backend.capcut_service.get_media_duration_ms", return_value=1000), \
                     patch("backend.capcut_service.time.sleep"):
                    service.generate_tts_file(original, "voice", output, auto_speed_fit=False)
                self.assertEqual(client.generate_speech.call_args.args[0], expected)
                if fail:
                    self.assertEqual(fallback.call_args.args[0], expected)
                else:
                    fallback.assert_not_called()

    def test_ordinal_words_do_not_turn_vietnamese_word_groups_into_numbers(self):
        original = "Loại vi khuẩn này sống ở cấp vi mô. Phần vi phân rất khó. Loại VI đã được duyệt."
        expected = "Loại vy khuẩn này sống ở cấp vy mô. Phần vy phân rất khó. Loại VI đã được duyệt."
        self.assertEqual(sanitize_vietnamese_tts_text(original), expected)
        self.assertEqual(sanitize_vietnamese_tts_text("Chương vi bắt đầu sau đoạn nghỉ."),
                         "Chương VI bắt đầu sau đoạn nghỉ.")
