"""Unit tests for v3.4.2 real-world long-film upgrades (Hardsub OCR v2, ASR reconcile v2,
Smart Video Merge, Parallel Render & Dynamic Cache, Full-TTS Preflight Guard, Series Glossary)."""
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from backend import (
    export_preflight,
    gemini_service,
    hardsub_ocr,
    layout_linker,
    render_service,
    subtitle_engine,
    video_merge,
)
from capcut_tts_api.models import Utterance


def test_hardsub_ocr_baseline_band_lock(tmp_path):
    dummy_video = tmp_path / "demo.mp4"
    dummy_video.write_bytes(b"0" * 1024)
    fake_det = {
        "detected": True,
        "confidence": 0.95,
        "hardsub_box": {"x_pct": 20.0, "y_pct": 83.0, "w_pct": 60.0, "h_pct": 6.5},
    }
    with (
        patch("backend.hardsub_detector._probe_video_info", return_value=(1920, 1080, 60000)),
        patch("backend.hardsub_detector.detect_hardsub_region", return_value=fake_det),
    ):
        res = hardsub_ocr.suggest_hardsub_roi(dummy_video)
    roi = res["roi"]
    assert 9.0 <= roi["h_pct"] <= 14.0, f"Expected tight 9-14% band, got {roi}"
    assert roi["y_pct"] >= 75.0


def test_hardsub_ocr_ui_cleaner_and_merge():
    assert hardsub_ocr.clean_ocr_subtitle_text("【精神：10】灵性值：55』 除了魅力加了一点") == "除了魅力加了一点"
    assert hardsub_ocr.clean_ocr_subtitle_text("StaR 刚上车的小混混全吓傻了") == "刚上车的小混混全吓傻了"
    assert hardsub_ocr.clean_ocr_subtitle_text("地上躺着十几具诡异生物户体") == "地上躺着十几具诡异生物尸体"
    assert hardsub_ocr.clean_ocr_subtitle_text("韩贝塔选择全部允换30个属性点") == "韩贝塔选择全部兑换30个属性点"
    assert hardsub_ocr.clean_ocr_subtitle_text("王若子拿出了极月水晶") == "王若梓拿出了极越水晶"
    assert hardsub_ocr.clean_ocr_subtitle_text("QWERTYUIOP 110 01") == ""
    assert hardsub_ocr.is_garbage_subtitle("01", 1000) is True
    assert hardsub_ocr.is_garbage_subtitle("StaR", 1000) is True
    assert hardsub_ocr.is_garbage_subtitle("韩贝塔转身离开", 1000) is False

    cues = [
        {"start_ms": 1000, "end_ms": 2000, "source_text": "韩贝塔明白这是幽鬼散发的气息", "ocr_confidence": 0.8},
        {"start_ms": 3500, "end_ms": 4500, "source_text": "韩贝塔明白这是幽鬼散发的气息！", "ocr_confidence": 0.9},
    ]
    merged, cnt = hardsub_ocr.merge_adjacent_similar_cues(cues)
    assert cnt == 1
    assert len(merged) == 1
    assert merged[0]["end_ms"] == 4500


def test_asr_reconcile_head_tail_overlap_and_tiny_fragment():
    # Case A: Partial suffix-prefix overlap across chunk boundary
    g1 = [Utterance(text="可跟眼前这条走廊比起来简直像", start_time=1198960, end_time=1200480)]
    g2 = [Utterance(text="简直像开胃小菜", start_time=1200480, end_time=1203920)]
    out, _ = subtitle_engine.reconcile([g1, g2])
    assert len(out) == 2
    assert out[0].text == "可跟眼前这条走廊比起来"
    assert out[1].text == "简直像开胃小菜"

    # Case B: <250ms duplicate fragment before full cue (#5107 -> #5108 pattern)
    f1 = [Utterance(text="像长壁蠕动一样把飞溅的血肉一", start_time=12001459, end_time=12001579)]
    f2 = [Utterance(text="像长臂蠕动一样把飞溅的血肉一点点吸了进去", start_time=12001579, end_time=12004259)]
    out2, removed = subtitle_engine.reconcile([f1, f2])
    assert removed == 1
    assert len(out2) == 1
    assert out2[0].start_time == 12001459
    assert out2[0].end_time == 12004259


def test_video_merge_fps_tolerance():
    p1 = {
        "v_codec": "h264", "width": 1920, "height": 1080, "fps": 29.94,
        "a_codec": "aac", "sample_rate": 44100, "channels": 2, "has_rotation": False,
    }
    p2 = {**p1, "fps": 30.00}
    p3_720p = {**p1, "width": 1280, "height": 720, "fps": 30.00}
    assert video_merge._profiles_stream_compatible(p1, p2, fps_tol=1.0) is True
    assert video_merge._profiles_stream_compatible(p1, p3_720p, fps_tol=1.0) is False


def test_render_service_fast_mode_and_dynamic_chapter_cache(tmp_path):
    _, _, crf = render_service._compute_adaptive_bitrate(3000, 1920, 1080, "fast_long_film")
    assert crf == "18"

    cache_dir = tmp_path / "chapters"
    cache_dir.mkdir()
    keep = set()
    for i in range(120):
        f = cache_dir / f"ch_{i:04d}.mp4"
        f.write_bytes(b"x")
        keep.add(f.name)
    render_service._prune_chapter_cache(cache_dir, keep)
    # All 120 active chapters must be retained even though _CHAPTER_CACHE_MAX_FILES == 80
    assert len(list(cache_dir.glob("*.mp4"))) == 120


def test_preflight_full_tts_guard_and_symlink_and_blur_min_width(tmp_path):
    real_vid = tmp_path / "outside.mp4"
    real_vid.write_bytes(b"1234567890" * 100)
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    os.symlink(real_vid, proj_dir / "source.mp4")

    proj = {
        "video_file": "source.mp4",
        "duration_ms": 10000,
        "cues": [
            {"id": "c1", "index": 1, "start_ms": 0, "end_ms": 3000, "source_text": "你好", "translated_text": "Xin chào"},
        ],
    }
    res_strict = export_preflight.inspect(proj, proj_dir, require_full_tts=True)
    assert any("Thiếu giọng đọc TTS" in e for e in res_strict["errors"])
    assert not any("Không tìm thấy video nguồn" in e for e in res_strict["errors"])

    res_partial = export_preflight.inspect(proj, proj_dir, require_full_tts=False)
    assert not res_partial["errors"]

    # Blur min-width >= 65% for 16:9 landscape
    fake_det = {
        "detected": True,
        "confidence": 1.0,
        "video_dimensions": {"width": 1920, "height": 1080},
        "hardsub_box": {"x_pct": 26.0, "y_pct": 83.0, "w_pct": 48.0, "h_pct": 7.0},
    }
    with patch("backend.hardsub_detector.detect_hardsub_region", return_value=fake_det):
        layout = layout_linker.build_layout_from_detector(proj_dir / "source.mp4", duration_ms=10000)
    assert layout["linked"] is True
    assert layout["blur_regions"][0]["w_pct"] >= 65.0


def test_series_glossary_and_variant_precheck(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.config.DATA_DIR", tmp_path)
    assert gemini_service.normalize_series_key("Toàn Cầu Sát Cơ - Phần 2 (Mùa 3-4)") == "toan-cau-sat-co"
    assert gemini_service.normalize_series_key("Toàn Cầu Sát Cơ - Phần 1") == "toan-cau-sat-co"

    gemini_service.save_series_glossary(
        "Toàn Cầu Sát Cơ - Phần 1",
        [{"zh_name": "韩贝塔", "vi_name": "Hàn Bối Tháp", "approved": True}],
    )
    loaded = gemini_service.load_series_glossary("Toàn Cầu Sát Cơ - Phần 3 (Mùa 5-6)")
    assert len(loaded) == 1
    assert loaded[0]["vi_name"] == "Hàn Bối Tháp"

    cues = [
        {"index": 1, "source_text": "韩贝塔看着明修成走了过来"},
        {"index": 2, "source_text": "韩贝塔问明修成这是什么"},
        {"index": 3, "source_text": "韩贝塔和明修成一起离开"},
        {"index": 4, "source_text": "韩贝塔再次出手"},
        {"index": 5, "source_text": "含贝塔突然停下脚步"},
    ]
    pre = gemini_service.normalize_name_variants_and_candidates(cues, loaded, min_freq=3)
    assert pre["variant_replacements"].get("含贝塔") == "韩贝塔"
    cand_map = {c["zh_name"]: c["vi_hint"] for c in pre["new_candidates"]}
    assert "明修成" in cand_map
    assert cand_map["明修成"] == "Minh Tu Thành"
