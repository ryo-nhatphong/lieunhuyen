"""No provider calls or keys required. Exercise the real FFmpeg pipeline."""

import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend import audio_studio, font_manager, studio_clip
from backend import subtitle_engine as srt
from backend.capcut_service import CapCutService
from capcut_tts_api.models import SubtitleResult, Utterance, Word
from backend.capcut_tts_native import batches, fetch_batch_recursive
from backend.media_downloader import normalize_input_url
from backend.render_service import _compute_adaptive_bitrate
from backend.studio_api import Operation, Settings
from backend.text_normalizer import normalize, number


class Rules(unittest.TestCase):
    def test_count(self):
        self.assertEqual(
            [number(n) for n in [0, 14, 15, 21, 24, 105, 1001]],
            [
                "không",
                "mười bốn",
                "mười lăm",
                "hai mươi mốt",
                "hai mươi tư",
                "một trăm linh năm",
                "một nghìn không trăm linh một",
            ],
        )
        for n, label in [
            (10000, "một vạn"),
            (100000000, "một ức"),
            (1000000000, "mười ức"),
        ]:
            self.assertEqual(number(n, True), label)

    def test_scene_overrides_project(self):
        p = {
            "genre": "auto",
            "style_profile": "auto:co_trang",
            "studio": {"normalize": True},
            "genre_tags": ["game_he_thong"],
        }
        self.assertEqual(
            normalize("LV.10 nhận 10.000 EXP", p),
            "cấp mười nhận một vạn điểm kinh nghiệm",
        )
        self.assertEqual(
            normalize("10000", p, {"scene_genre": "hien_dai"}), "mười nghìn"
        )
        self.assertEqual(normalize("10000", p, {"scene_genre": "vo_hiep"}), "một vạn")
        self.assertEqual(normalize("10.000", {}), "10.000")

    def test_protect(self):
        p = {
            "genre": "tien_hiep",
            "glossary": [{"vi_name": "Boss 99"}],
            "studio": {
                "normalize": True,
                "game": True,
                "dictionary": {"ABC": "a bê xê"},
            },
        }
        self.assertEqual(
            normalize("Boss 99, mật mã 10000, ABC", p),
            "Boss 99, mật mã một không không không không, a bê xê",
        )
        self.assertEqual(
            normalize("Tường Vi, Chương VI, 0,01%, 1.000.000", p),
            "Tường Vi, Chương sáu, không phẩy không một phần trăm, một trăm vạn",
        )
        self.assertEqual(
            normalize("1/2 và 12:05", p), "một phần hai và mười hai giờ năm phút"
        )
        self.assertEqual(
            normalize("ngày 12/11 và 50kg", p),
            "ngày mười hai tháng mười một và năm mươi ki lô gam",
        )

    def test_boundary(self):
        plan = srt.plan(150, 60, 1.5, [(61, 62)])
        self.assertEqual(plan[0], (0, 0, 62.5))
        self.assertEqual(plan[1][1], 59.5)
        self.assertEqual(plan[-1][1] + plan[-1][2], 150)
        out, n = srt.reconcile(
            [
                [Utterance("ngươi đi", 100, 900)],
                [Utterance("Ngươi đi!", 110, 920), Utterance("Ngươi đi!", 940, 1600)],
            ]
        )
        self.assertEqual((len(out), n), (2, 1))
        self.assertEqual(out[-1].start_time, 940)

    def test_silent_video_highlight(self):
        req = Operation(action="analyze", mode="highlight", length=5, count=1)
        project = {
            "cues": [{"start_ms": 6000, "end_ms": 7000, "source_text": "bí mật!"}]
        }
        with (
            patch.object(studio_clip, "_video_has_audio_stream", return_value=False),
            patch.object(studio_clip, "ff") as audio,
        ):
            found = studio_clip.analyze(
                "mute.mp4", project, 12, req, {}, lambda *_: None
            )
            audio.assert_not_called()
            self.assertEqual(found[0]["title"], "bí mật!")

    def test_episode(self):
        result = studio_clip.episodes([(4, 5, "a"), (6, 7, "b")], 17, 5)
        self.assertEqual(result[0]["start"], 0)
        self.assertEqual(result[-1]["end"], 17)
        for a, b in zip(result, result[1:]):
            self.assertEqual(a["end"], b["start"])

    def test_fonts(self):
        names = {f["family"] for f in font_manager.catalog() if not f["missing"]}
        self.assertTrue(
            {
                "Baloo 2",
                "Be Vietnam Pro",
                "Lexend",
                "Montserrat",
                "Noto Serif",
                "Noto Sans",
                "Roboto",
            }
            <= names
        )
        self.assertIn("Bold", font_manager.pick("Be Vietnam Pro", True).name)

    def test_douyin(self):
        self.assertEqual(
            normalize_input_url("Chia sẻ https://www.douyin.com/video/123456789?foo=1"),
            "https://www.douyin.com/video/123456789",
        )
        self.assertEqual(
            normalize_input_url("https://v.douyin.com/abc/"),
            "https://v.douyin.com/abc/",
        )

    def test_validation(self):
        with self.assertRaises(ValueError):
            Settings(batch=6)
        with self.assertRaises(ValueError):
            Settings(layers=[{"image": "../project.json"}])
        with self.assertRaises(ValueError):
            Operation(action="export", regions=[{"start": 3, "end": 1}])
        self.assertEqual(
            _compute_adaptive_bitrate(5000, 1920, 1080, "custom_4000_20"),
            (4000, 5400, "20"),
        )

    def test_no_retry_amplification(self):
        calls = []

        def stop(*args, **kwargs):
            calls.append(1)
            raise RuntimeError("rate limit 3100")

        with self.assertRaises(RuntimeError):
            fetch_batch_recursive([{"clean_text": "a"}] * 20, "voice", submit_fn=stop)
        self.assertEqual(len(calls), 1)

    def test_batch_order(self):
        items = [{"clean_text": str(i)} for i in range(43)]
        with patch(
            "backend.capcut_tts_native.fetch_batch_recursive",
            side_effect=lambda group, *args, **kw: group,
        ):
            result = list(batches(items, 20, 2, "voice", None, lambda: False))
        self.assertEqual([len(x) for x, _ in result], [20, 20, 3])
        self.assertEqual([c for _, rows in result for c in rows], items)


class Media(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        self.source = self.folder / "song.wav"
        audio_studio.ff(
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=12",
            "-ar",
            44100,
            "-ac",
            2,
            self.source,
        )

    def test_music_and_duck(self):
        result = audio_studio.scan(
            self.source, self.folder, 12, False, "offline", lambda *a: None
        )
        self.assertEqual(len(result["regions"]), 1)
        self.assertEqual(len(result["levels"]), 24)
        audio_studio.apply(
            self.source,
            self.folder,
            12,
            [dict(start=2, end=8)],
            "duck",
            0,
            lambda *a: None,
        )
        with wave.open(str(self.folder / "cleaned_audio.wav")) as f:
            self.assertEqual(f.getnframes(), 12 * 44100)
            buf = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").reshape(
                12, -1
            )
            self.assertGreater(buf[0].max(), 0)
            self.assertEqual(buf[3].max(), 0)
            self.assertGreater(buf[-1].max(), 0)

    def test_stt_resume(self):
        with patch("backend.capcut_tts_native.make_fresh_capcut_client") as client:
            client.return_value.extract_subtitles.return_value = SubtitleResult(
                [Utterance("Hello", 10, 850, [Word("Hello", 10, 850)])]
            )
            service = CapCutService()
            opts = {"studio": {"stt": "balanced"}, "smart_merge": False}
            first = service.fast_transcribe_to_cues(self.source, **opts)
            second = service.fast_transcribe_to_cues(self.source, **opts)
            self.assertEqual(client.return_value.transcribe_file.call_count, 1)
            self.assertEqual(first["cues"], second["cues"])
            self.assertEqual(second["quality"]["cached"], 1)
            self.assertTrue((self.folder / ".stt").exists())

    def test_no_overwrite_empty(self):
        with patch("backend.capcut_tts_native.make_fresh_capcut_client") as client:
            client.return_value.extract_subtitles.return_value = SubtitleResult()
            with self.assertRaises(ValueError):
                CapCutService().fast_transcribe_to_cues(
                    self.source, studio={"stt": "fast"}
                )
