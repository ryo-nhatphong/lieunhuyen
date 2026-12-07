import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.capcut_service import extract_audio_for_stt
from backend.config import FFMPEG_EXE
from backend.knowledge_tm import KnowledgeTM
from backend.pacing_engine import PacingConfig, map_time_ms, solve_pacing
from backend.render_service import _build_pacing_audio_filter, _build_pacing_video_filter, export_project_video
from backend.srt_refiner import (
    _reconcile_asr_and_ocr,
    clean_and_normalize_utterances,
    extract_all_pitches_single_pass,
    split_long_utterances,
)
from backend.video_merge import _probe_fps, _probe_start_seconds, compute_episode_markers
from capcut_tts_api.models import Utterance
from backend import cancellation


class V33OptimizationTests(unittest.TestCase):
    def test_pacing_engine_microshift_and_selective_slowdown(self):
        cues = [
            {"index": 1, "start_ms": 0, "end_ms": 2000, "tts_raw_trimmed_ms": 1800},
            # Cue 2 needs 3600 / 2000 = 1.80x -> should trigger selective slow-down (>= 0.80x)
            {"index": 2, "start_ms": 2000, "end_ms": 4000, "tts_raw_trimmed_ms": 3600},
            {"index": 3, "start_ms": 4000, "end_ms": 7000, "tts_raw_trimmed_ms": 2200},
        ]
        plan = solve_pacing(cues, total_video_ms=7000, config=PacingConfig(enable_video_slowdown=True))
        self.assertTrue(plan["enabled"])
        self.assertGreaterEqual(plan["slow_segment_count"], 1)
        self.assertGreater(plan["total_render_ms"], 7000)
        for seg in plan["segments"]:
            self.assertGreaterEqual(seg["video_speed"], 0.80)
        self.assertLessEqual(plan["cue_plans"][2]["voice_speed"], 1.38)
        # Monotonic time mapping
        self.assertLess(map_time_ms(plan["segments"], 2000), map_time_ms(plan["segments"], 4000))

    def test_knowledge_tm_bulk_merge_rag_filter_fuzzy_and_corrections(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tdir = Path(tmp)
            tm1 = KnowledgeTM(tdir / "tm1.db")
            tm2 = KnowledgeTM(tdir / "tm2.db")
            bulk = [
                {"source_text": f"诡异副本规则第{i}条绝对不能违反", "translated_text": f"Quy tắc phó bản quỷ dị điều {i} tuyệt đối không được vi phạm"}
                for i in range(250)
            ]
            tm2.save_batch(bulk, style_profile="auto:mat_the_quy_di", source_engine="gemini", quality_score=0.95)
            t0 = time.monotonic()
            merged = tm1.merge_from_sqlite(tdir / "tm2.db")
            elapsed = time.monotonic() - t0
            self.assertEqual(merged["added"], 250)
            self.assertLess(elapsed, 5.0)

            # Relevance-filtered RAG returns empty on unrelated query (no noise padding)
            unrelated = tm1.get_contextual_few_shot(
                [{"index": 1, "source_text": "今天天气真好我们去买水果"}],
                style_profile="auto:mat_the_quy_di",
                limit=3,
                min_overlap=2,
                allow_fallback=False,
            )
            self.assertEqual(unrelated, [])

            # Fuzzy hint catches 1-char ASR typo
            hints = tm1.lookup_fuzzy_hints(
                [{"index": 7, "source_text": "诡异副本规则第10条绝对不能违犯"}],
                style_profile="auto:mat_the_quy_di",
                min_similarity=0.75,
            )
            self.assertIn(7, hints)

            # Correction rules
            tm1.record_correction("auto:mat_the_quy_di", "副本", "bản sao", "phó bản")
            rules = tm1.get_correction_rules("auto:mat_the_quy_di", batch_text="进入诡异副本")
            self.assertEqual(rules[0]["good_vi"], "phó bản")

    def test_video_merge_probe_helpers_and_episode_markers(self):
        self.assertAlmostEqual(_probe_start_seconds("Duration: 00:00:05.00, start: 0.023220, bitrate: 1200 kb/s"), 0.02322)
        self.assertEqual(_probe_fps("Stream #0:0: Video: hevc, yuv420p, 1080x1920, 24 fps, 24 tbr"), "24")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            p1 = Path(tmp) / "ep01.mp4"
            p2 = Path(tmp) / "ep02.mp4"
            for p in (p1, p2):
                cancellation.run([
                    FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=1.5",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1.5",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(p),
                ], capture_output=True, check=True)
            markers = compute_episode_markers([p1, p2])
            self.assertEqual(len(markers), 2)
            self.assertEqual(markers[0]["start_ms"], 0)
            self.assertGreater(markers[0]["end_ms"], 1000)
            self.assertEqual(markers[1]["start_ms"], markers[0]["end_ms"])

    def test_render_service_pacing_slowdown_and_pcm_export(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            proj_dir = Path(tmp)
            vid = proj_dir / "source.mp4"
            tts = proj_dir / "tts" / "cue_0001.mp3"
            tts.parent.mkdir(parents=True, exist_ok=True)
            cancellation.run([
                FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=3.0",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=3.0",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(vid),
            ], capture_output=True, check=True)
            cancellation.run([
                FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "sine=frequency=660:duration=1.2",
                "-c:a", "libmp3lame", "-b:a", "128k", str(tts),
            ], capture_output=True, check=True)

            cues = [
                {"index": 1, "start_ms": 0, "end_ms": 1400, "source_text": "你好世界", "translated_text": "Xin chào thế giới", "tts_file": "tts/cue_0001.mp3", "tts_duration_ms": 1200, "tts_raw_trimmed_ms": 2400},
                {"index": 2, "start_ms": 1400, "end_ms": 2900, "source_text": "再见", "translated_text": "Tạm biệt", "tts_file": "tts/cue_0001.mp3", "tts_duration_ms": 1200, "tts_raw_trimmed_ms": 1400},
            ]
            plan = solve_pacing(cues, total_video_ms=3000, config=PacingConfig(enable_video_slowdown=True))
            self.assertIn("concat=", _build_pacing_video_filter(plan["segments"], "[0:v]", "[vo]"))
            self.assertIn("concat=", _build_pacing_audio_filter(plan["segments"], "[0:a]", "[ao]"))

            out_mp4 = proj_dir / "custom_out.mp4"
            res = export_project_video(
                project={
                    "video_file": "source.mp4",
                    "video_width": 320,
                    "video_height": 240,
                    "cues": cues,
                    "pacing_plan": plan,
                    "audio_settings": {"orig_volume": 0.3, "tts_volume": 1.0, "auto_ducking": True},
                    "subtitle_style": {"show_subs": False},
                    "blur_regions": [],
                },
                project_dir=proj_dir,
                output_mp4=proj_dir / "ignored.mp4",
                use_gpu=False,
                custom_output_path=str(out_mp4),
            )
            self.assertTrue(out_mp4.is_file())
            self.assertGreater(res["size_bytes"], 1000)
            self.assertTrue(res["pacing_applied"])

    def test_srt_refiner_split_clean_ocr_reconcile_and_voice_clean(self):
        # 1. Split overly long utterance at clause boundary
        long_u = Utterance(
            text="萧炎站在云岚宗山门前冷笑一声，今天你们谁也别想活着离开这里！",
            start_time=1000,
            end_time=6800,
        )
        split = split_long_utterances([long_u], max_chars_zh=18, max_duration_ms=4800)
        self.assertGreaterEqual(len(split), 2)
        self.assertEqual(split[0].start_time, 1000)
        self.assertEqual(split[-1].end_time, 6800)

        # 2. Clean garbage/hallucinations & prevent overlaps
        dirty = [
            Utterance(text="。。。", start_time=0, end_time=400),
            Utterance(text="啊啊啊啊啊啊", start_time=500, end_time=1000),
            Utterance(text="萧炎来了", start_time=1000, end_time=2500),
            Utterance(text="快跑吧", start_time=2300, end_time=3000),
        ]
        cleaned = clean_and_normalize_utterances(dirty)
        self.assertEqual(len(cleaned), 2)
        self.assertLessEqual(cleaned[0].end_time, cleaned[1].start_time)

        # 3. Hybrid OCR homophone fix vs unrelated rejection
        self.assertEqual(_reconcile_asr_and_ocr("小盐来到了云蓝宗", "萧炎来到了云岚宗"), "萧炎来到了云岚宗")
        self.assertEqual(_reconcile_asr_and_ocr("萧炎来了", "完全不相关的长广告字幕内容"), "萧炎来了")

        # 4. Real FFmpeg voice-clean audio extraction + single-pass F0 pitch
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tdir = Path(tmp)
            vid = tdir / "voice.mp4"
            out_mp3 = tdir / "clean.mp3"
            cancellation.run([
                FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "color=c=black:s=160x120:d=2.0",
                "-f", "lavfi", "-i", "sine=frequency=220:duration=2.0",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(vid),
            ], capture_output=True, check=True)
            extract_audio_for_stt(vid, out_mp3, clean_voice=True)
            self.assertTrue(out_mp3.is_file())
            self.assertGreater(out_mp3.stat().st_size, 500)
            pitches = extract_all_pitches_single_pass(vid, [Utterance(text="测试", start_time=100, end_time=1800)])
            self.assertIn(100, pitches)
            self.assertTrue(180.0 <= pitches[100] <= 260.0)


if __name__ == "__main__":
    unittest.main()
