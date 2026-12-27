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


def test_chapter_frame_budgets_zero_cumulative_drift():
    fps = 29.97
    chapters = []
    cur_ms = 0
    expected_end_s = []
    for i in range(250):
        # Irregular chapter durations mimicking a 4h+ paced film
        dur_ms = 45_123 + (i * 7_919) % 75_000
        end_ms = cur_ms + dur_ms
        chapters.append({
            "orig_start_ms": cur_ms,
            "orig_end_ms": end_ms,
            "render_start_ms": cur_ms,
            "render_end_ms": end_ms,
            "pacing_segs": None,
        })
        expected_end_s.append(end_ms / 1000.0)
        cur_ms = end_ms

    budgets = render_service._compute_chapter_frame_budgets(chapters, fps)
    assert len(budgets) == 250
    total_dur_s = cur_ms / 1000.0
    assert sum(budgets) == int(round(total_dur_s * fps))

    cum_frames = 0
    max_err_s = 0.0
    for k, b in enumerate(budgets):
        assert b >= 1
        cum_frames += b
        err_s = abs(cum_frames / fps - expected_end_s[k])
        if err_s > max_err_s:
            max_err_s = err_s
        assert err_s <= (0.5 / fps) + 1e-6, f"Drift exceeded half frame at chapter {k}: {err_s:.6f}s"
    assert max_err_s < 0.017


def test_paced_multichapter_render_zero_av_drift(tmp_path):
    import json
    import subprocess
    from backend.config import FFMPEG_EXE

    source = tmp_path / "src_2997.mp4"
    out = tmp_path / "out_paced.mp4"
    subprocess.run(
        [
            FFMPEG_EXE, "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=320x180:r=29.97:d=12",
            "-f", "lavfi", "-i", "sine=f=440:d=12",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2",
            str(source),
        ],
        check=True,
        timeout=60,
    )

    # 40 alternating 1.0x and 0.80x-0.90x segments (300ms each across 12,000ms) -> 5 chapters (>35 triggers multi-chapter)
    segments = []
    orig_ms = 0
    render_cursor = 0.0
    for i in range(40):
        o_end = orig_ms + 300
        if i % 2 == 0:
            spd = 1.0
        else:
            spd = 0.80 + 0.02 * ((i // 2) % 6)  # 0.80 .. 0.90
        r_dur = 300.0 / spd
        segments.append({
            "orig_start_ms": orig_ms,
            "orig_end_ms": o_end,
            "video_speed": round(spd, 4),
            "render_start_ms": int(round(render_cursor)),
            "render_end_ms": int(round(render_cursor + r_dur)),
        })
        orig_ms = o_end
        render_cursor += r_dur

    chapters_spec = render_service._paced_chapters(segments)
    assert len(chapters_spec) == 5

    project = {
        "video_file": source.name,
        "duration_ms": 12000,
        "pacing_plan": {"enabled": True, "segments": segments},
        "audio_settings": {"original_volume": 0.25},
    }

    expected_by_hash = {}
    orig_hash_fn = render_service._compute_chapter_hash

    def _spy_hash(*args, **kwargs):
        h = orig_hash_fn(*args, **kwargs)
        expected_by_hash[h[:20]] = int(kwargs.get("target_frames", 0))
        return h

    with patch.object(render_service, "_compute_chapter_hash", side_effect=_spy_hash):
        result = render_service.export_project_video(project, tmp_path, out, use_gpu=False)

    assert result["chapters_total"] == 5
    cache_dir = tmp_path / "_render_cache" / "chapters"
    assert len(expected_by_hash) == 5

    for h_prefix, expected_frames in expected_by_hash.items():
        ch_mp4 = cache_dir / f"{h_prefix}.mp4"
        assert ch_mp4.is_file(), f"Missing chapter cache file {ch_mp4}"
        probe_ch = json.loads(
            subprocess.check_output(
                [
                    "ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=nb_frames",
                    "-of", "json", str(ch_mp4),
                ],
                text=True,
            )
        )
        actual_frames = int(probe_ch["streams"][0]["nb_frames"])
        assert actual_frames == expected_frames, (
            f"Chapter {h_prefix} frame mismatch: actual={actual_frames} expected={expected_frames}"
        )

    probe_out = json.loads(
        subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=duration,nb_frames",
                "-of", "json", str(out),
            ],
            text=True,
        )
    )
    out_dur = float(probe_out["streams"][0]["duration"])
    planned_dur = segments[-1]["render_end_ms"] / 1000.0
    assert abs(out_dur - planned_dur) <= 0.05, (
        f"Output video duration drifted: actual={out_dur:.4f}s planned={planned_dur:.4f}s"
    )


def test_coalesce_two_branch_similar_vs_dissimilar():
    from backend.pacing_engine import _coalesce_slow_intervals, build_timeline_segments

    # Branch 1: 0.80x -- [1.5s 1.0x gap] -- 0.84x (diff 0.04 <= 0.08) -> 1 smooth slow block, no 1.0x spike
    res_similar = _coalesce_slow_intervals(
        [(0, 2000, 0.80), (3500, 5500, 0.84)],
        coalesce_gap_ms=2200,
        min_video_speed=0.80,
        total_video_ms=6000,
        max_speed_diff=0.08,
    )
    assert len(res_similar) == 1
    assert res_similar[0][0] == 0 and res_similar[0][1] == 5500
    assert 0.80 <= res_similar[0][2] <= 0.84

    # Branch 2: 0.80x -- [1.5s 1.0x gap] -- 0.95x (diff 0.15 > 0.08) -> bridge at midpoint (2750ms),
    # eliminating the 1.0x spike while preserving the stricter 0.80x speed on the first half.
    res_diff = _coalesce_slow_intervals(
        [(0, 2000, 0.80), (3500, 5500, 0.95)],
        coalesce_gap_ms=2200,
        min_video_speed=0.80,
        total_video_ms=6000,
        max_speed_diff=0.08,
    )
    assert len(res_diff) == 2
    assert res_diff[0][0] == 0 and res_diff[0][1] == 2750 and res_diff[0][2] == 0.80
    assert res_diff[1][0] == 2750 and res_diff[1][1] == 5500 and res_diff[1][2] >= 0.94

    segs = build_timeline_segments(6000, res_diff)
    # No 1.0x segment between 0 and 5500
    mid_1x = [s for s in segs if s["orig_start_ms"] > 0 and s["orig_end_ms"] < 5500 and s["video_speed"] >= 0.995]
    assert mid_1x == []


def test_three_way_video_subtitle_narration_sync():
    from backend import render_service

    # Cue 1 overflows by 120ms into Cue 2; narration ripple pushes Cue 2 to 2140ms.
    # Burned subtitles must start at exact 2140ms (0ms offset with voice) and not overlap Cue 1.
    mapped_cues = [
        {"index": 1, "start_ms": 0, "end_ms": 1900, "tts_file": "tts/1.mp3", "tts_duration_ms": 2120},
        {"index": 2, "start_ms": 2000, "end_ms": 3400, "tts_file": "tts/2.mp3", "tts_duration_ms": 1600},
        {"index": 3, "start_ms": 5000, "end_ms": 6000, "tts_file": "tts/3.mp3", "tts_duration_ms": 900},
    ]
    valid_tts = list(mapped_cues)
    orig_snapshot = [(c["start_ms"], c["end_ms"]) for c in valid_tts]

    sched = render_service._compute_narration_schedule(valid_tts, offset_ms=0)
    synced = render_service._sync_render_cues_with_narration(mapped_cues, valid_tts, offset_ms=0)

    # valid_tts must not be mutated (no double-shift when _build_timeline_narration_track runs)
    assert [(c["start_ms"], c["end_ms"]) for c in valid_tts] == orig_snapshot

    # Every subtitle cue starts at the exact millisecond its TTS voice starts (0ms offset)
    for (orig_c, s_rel, e_rel), sc in zip(sched, synced):
        assert sc["start_ms"] == s_rel
        assert sc["end_ms"] >= min(e_rel, sc["start_ms"] + 80)

    # Cue 2 shifted from 2000 -> 2140 (2120 + 20ms gap), Cue 1 subtitle clamped to 2120 (no overlap)
    assert synced[1]["start_ms"] == 2140
    assert synced[0]["end_ms"] <= synced[1]["start_ms"] - 20
    # Cue 2 subtitle extended to cover its full 1600ms voice (2140 + 1600 = 3740)
    assert synced[1]["end_ms"] == 3740
    # Cue 3 unaffected (anchor restored cleanly)
    assert synced[2]["start_ms"] == 5000


def test_hardsub_event_detector_background_motion_and_growth():
    import numpy as np

    w, h = 400, 96

    def _frame_with_sub_and_bg(stripes, bg_shift=0):
        img = np.full((h, w), 30, dtype=np.uint8)
        # Moving mid-tone background texture in top/bottom bands (triggers raw Top-Hat+Gx: 100 vs 155)
        for x in range(bg_shift, w - 20, 12):
            img[2:16, x : x + 5] = 155
            img[2:16, x + 5 : x + 10] = 100
            img[78:92, x : x + 5] = 155
            img[78:92, x + 5 : x + 10] = 100
        for x0, y0, x1, y1 in stripes:
            for x in range(x0, x1, 4):
                img[y0:y1, x : min(x1, x + 2)] = 240
        return img

    sub_line1 = [(80, 32, 260, 56)]
    sub_different = [(110, 32, 330, 56)]
    # 1-line -> 2-line (>2x area growth) sharing original line 1
    sub_twoline = [(80, 32, 260, 56), (40, 58, 360, 76)]

    seq = (
        [_frame_with_sub_and_bg(sub_line1, bg_shift=(i % 3) * 4) for i in range(6)]
        + [_frame_with_sub_and_bg(sub_different, bg_shift=(i % 3) * 4) for i in range(4)]
        + [_frame_with_sub_and_bg(sub_twoline, bg_shift=(i % 3) * 4) for i in range(4)]
    )
    events = hardsub_ocr.detect_subtitle_events(
        enumerate(seq),
        fps=5.0,
        start_offset_ms=0,
        iou_threshold=0.82,
        min_confirm_frames=2,
        downsample_for_mask=False,
    )
    assert len(events) == 3, f"Expected 3 events (bg-immune + change + 2-line growth), got {len(events)}"
    assert events[0].start_ms == 0 and events[0].end_ms == 1200
    assert events[1].start_ms == 1200 and events[1].end_ms == 2000
    assert events[2].start_ms == 2000 and events[2].end_ms == 2800
    # alt_frames populated for multi-frame events and stroke_bbox stays tight to subtitle rows
    assert len(events[0].alt_frames) >= 1
    assert events[0].stroke_bbox is not None
    assert events[0].stroke_bbox[1] >= 28 and events[0].stroke_bbox[3] <= 60


def test_hardsub_concat_batch_recovery_and_canvas_height_cap():
    import numpy as np

    w, h = 400, 100
    alt_frame = np.full((h, w), 30, dtype=np.uint8)
    alt_frame[35:65, 80:320] = 240
    best_frame = np.full((h, w), 25, dtype=np.uint8)
    best_frame[35:65, 80:320] = 235

    events = [
        hardsub_ocr.SubtitleEvent(
            start_ms=i * 2000,
            end_ms=i * 2000 + 1500,
            best_frame=best_frame,
            best_score=50.0,
            stroke_bbox=(80, 35, 320, 65),
            alt_frames=[alt_frame],
        )
        for i in range(6)
    ]

    canvas_heights = []

    def fake_ocr(canvas):
        canvas_heights.append(canvas.shape[0])
        # Single-strip recovery call has smaller canvas height (~110-130)
        if canvas.shape[0] <= 180:
            y_mid = canvas.shape[0] / 2.0
            # Return high-conf reading only on alt_frame (luma 240 inside crop) or enhanced frame
            if canvas.max() >= 239:
                return [([[90, y_mid - 12], [320, y_mid - 12], [320, y_mid + 12], [90, y_mid + 12]], "恢复后的台词", 0.94)], None
            return [([[90, y_mid - 12], [320, y_mid - 12], [320, y_mid + 12], [90, y_mid + 12]], "弱", 0.58)], None
        # Batch canvas: emit one box per strip band; slot 0 gets low confidence (0.42 < 0.55) so it is missed in batch
        row_energy = canvas.max(axis=(1, 2))
        in_band = False
        b0 = 0
        out = []
        slot_num = 0
        for y in range(len(row_energy)):
            if row_energy[y] > 0 and not in_band:
                in_band = True
                b0 = y
            elif row_energy[y] == 0 and in_band:
                in_band = False
                y_mid = (b0 + y) / 2.0
                if slot_num == 0 and len(canvas_heights) == 1:
                    out.append(([[90, y_mid - 12], [320, y_mid - 12], [320, y_mid + 12], [90, y_mid + 12]], "模糊", 0.42))
                else:
                    out.append(([[90, y_mid - 12], [320, y_mid - 12], [320, y_mid + 12], [90, y_mid + 12]], "正常台词内容", 0.93))
                slot_num += 1
        return out, None

    stats = {}
    cues = hardsub_ocr.ocr_events_concat_batch(
        events,
        ocr_fn=fake_ocr,
        roi_px=(76, 872, 1766, 124),
        video_wh=(1920, 1080),
        batch_size=6,
        min_text_height=28,
        conf_threshold=0.55,
        max_canvas_height=340,
        retry_low_conf=True,
        retry_threshold=0.82,
        stats_out=stats,
    )
    assert all(ch <= 340 for ch in canvas_heights), f"Canvas exceeded height cap: {canvas_heights}"
    assert len(cues) == 6
    assert cues[0]["source_text"] == "恢复后的台词"
    assert cues[0]["ocr_confidence"] == 0.94
    assert stats["recovered"] >= 1


def test_hardsub_box_level_watermark_and_spatial_outlier_filter():
    cues = []
    for i in range(10):
        boxes = [
            {
                "text": "VIP_LOGO",
                "score": 0.96,
                "box_pct": {"x_pct": 84.0, "y_pct": 78.0, "w_pct": 10.0, "h_pct": 3.0},
            },
            {
                "text": f"这是第{i + 1}句正常台词",
                "score": 0.95,
                "box_pct": {"x_pct": 25.0, "y_pct": 84.0, "w_pct": 50.0, "h_pct": 5.5},
            },
        ]
        # Cue 3 also carries a tiny upper UI status outlier far from baseline
        if i == 3:
            boxes.append(
                {
                    "text": "小标签",
                    "score": 0.88,
                    "box_pct": {"x_pct": 30.0, "y_pct": 70.0, "w_pct": 12.0, "h_pct": 2.0},
                }
            )
        cues.append(
            {
                "start_ms": i * 2000,
                "end_ms": i * 2000 + 1600,
                "source_text": "VIP_LOGO " + f"这是第{i + 1}句正常台词",
                "ocr_confidence": 0.94,
                "box_pct": {"x_pct": 25.0, "y_pct": 78.0, "w_pct": 69.0, "h_pct": 11.5},
                "boxes": boxes,
            }
        )

    cleaned, stats = hardsub_ocr.filter_boxes_and_rebuild_text(cues, total_dur_ms=20_000, max_persist_ratio=0.25)
    assert len(cleaned) == 10
    assert stats["box_watermarks_removed"] == 10
    assert stats["spatial_outliers_removed"] >= 1
    for i, c in enumerate(cleaned):
        assert "VIP_LOGO" not in c["source_text"]
        assert c["source_text"] == f"这是第{i + 1}句正常台词"
    assert "小标签" not in cleaned[3]["source_text"]
    # postprocess_cues strips internal `boxes` before returning CineWeave schema
    final_cues, _ = hardsub_ocr.postprocess_cues(cleaned)
    assert all("boxes" not in c for c in final_cues)


def test_hardsub_fade_containment_merge_and_short_exclamation_guard():
    # Fade-in prefix fragment (400ms) followed within 200ms by full line -> merge keeping longer text
    fade_cues = [
        {"start_ms": 1000, "end_ms": 1400, "source_text": "你这是", "ocr_confidence": 0.85},
        {"start_ms": 1600, "end_ms": 3000, "source_text": "你这是什么意思", "ocr_confidence": 0.92},
    ]
    merged, cnt = hardsub_ocr.merge_adjacent_similar_cues(fade_cues)
    assert cnt == 1
    assert len(merged) == 1
    assert merged[0]["source_text"] == "你这是什么意思"
    assert merged[0]["start_ms"] == 1000 and merged[0]["end_ms"] == 3000

    # Two distinct short exclamations separated by 1200ms must NOT over-merge
    excl_cues = [
        {"start_ms": 1000, "end_ms": 1600, "source_text": "是！", "ocr_confidence": 0.95},
        {"start_ms": 2800, "end_ms": 3400, "source_text": "是！", "ocr_confidence": 0.95},
    ]
    merged2, cnt2 = hardsub_ocr.merge_adjacent_similar_cues(excl_cues)
    assert cnt2 == 0
    assert len(merged2) == 2


def test_hardsub_chunk_overlap_seam_and_ffmpeg_error_retry(tmp_path):
    import numpy as np

    vid = tmp_path / "two_chunks.mp4"
    vid.write_bytes(b"0" * 2048)

    chunk1_attempts = {"count": 0}
    seam_frame = np.full((90, 640), 25, dtype=np.uint8)
    for x in range(180, 460, 4):
        seam_frame[30:58, x : x + 2] = 240
    blank_frame = np.full((90, 640), 25, dtype=np.uint8)

    def fake_stream(video_path, start_sec, duration_sec, roi_px, out_wh, fps=5.0, accurate_seek=False):
        if start_sec >= 20.0:
            chunk1_attempts["count"] += 1
            if chunk1_attempts["count"] == 1:
                raise RuntimeError("transient FFmpeg read error")
        n_frames = int(round(duration_sec * fps))
        for i in range(n_frames):
            t_s = start_sec + i / fps
            # Single cue straddling the 30.0s chunk seam: [29.6s .. 31.4s] -> midpoint 30.5s (owned by chunk 1)
            if 29.6 <= t_s < 31.4:
                yield i, seam_frame
            else:
                yield i, blank_frame

    def fake_ocr(canvas):
        y_mid = canvas.shape[0] / 2.0
        return [([[180, y_mid - 12], [460, y_mid - 12], [460, y_mid + 12], [180, y_mid + 12]], "跨段完整台词", 0.96)], None

    with (
        patch("backend.hardsub_detector._probe_video_info", return_value=(1280, 720, 60_000)),
        patch.object(hardsub_ocr, "_stream_roi_gray_frames", side_effect=fake_stream),
        patch.object(hardsub_ocr.time, "sleep", lambda _s: None),
    ):
        res = hardsub_ocr.extract_hardsub_cues(
            vid,
            roi={"x_pct": 4.0, "y_pct": 80.0, "w_pct": 92.0, "h_pct": 12.0},
            fps=5.0,
            chunk_sec=30,
            max_workers=1,
            resume=False,
            ocr_engine=fake_ocr,
            chunk_overlap_sec=1.5,
            enable_ocr_roi_calibration=False,
            max_chunk_retries=2,
        )

    assert chunk1_attempts["count"] == 2, "Chunk 1 should have retried once after failure"
    assert res["total"] == 1
    assert res["cues"][0]["source_text"] == "跨段完整台词"
    # Unclipped duration spanning across 30.0s seam
    assert res["cues"][0]["start_ms"] <= 29_800
    assert res["cues"][0]["end_ms"] >= 31_200


def test_hardsub_ocr_roi_calibration_single_and_multiepisode(tmp_path):
    import numpy as np

    vid = tmp_path / "cal_demo.mp4"
    vid.write_bytes(b"0" * 1024)
    # Wide lower candidate band for 1920x1080 is y=60%..99% -> crop_y=648, crop_h=420 -> target_w=960, target_h=210
    fake_frame = np.full((210, 960), 25, dtype=np.uint8)
    # Draw 6 bright horizontal markers so non-zero detection bands are easy to locate
    sample_idx = {"n": 0}

    def fake_extract(ffmpeg_exe, video_path, ts, crop_y, crop_h, target_w, target_h):
        f = fake_frame.copy()
        marker = 200 + (sample_idx["n"] % 50)
        sample_idx["n"] += 1
        f[10:20, 50:60] = marker
        return f.astype(np.float32)

    # First 3 samples have dialogue around y=84% (inside crop_y=60%..99%: rel ~ 61.5%);
    # next 3 samples shift down to y=89% (rel ~ 74.4%). Every frame also has a corner watermark & UI status panel.
    def make_fake_ocr(shift_episode: bool):
        seen_slots = {"n": 0}

        def _ocr(canvas):
            out = []
            # Detect strip vertical slots via marker pixels (value >= 200)
            row_max = canvas.max(axis=(1, 2))
            in_b = False
            b0 = 0
            for y in range(len(row_max)):
                if row_max[y] >= 200 and not in_b:
                    in_b = True
                    b0 = y
                elif row_max[y] < 200 and in_b:
                    in_b = False
                    # b0 is at strip row ~20 (top border 10 + marker 10), strip height is ~230
                    strip_y0 = b0 - 20
                    idx = seen_slots["n"]
                    seen_slots["n"] += 1
                    # 10px pad_top, target_h=210 -> y_pct=84% is y=0.84*1080=907 -> offset from crop_y=648 is 259 -> scaled 0.5 => 129.5
                    if shift_episode and idx >= 3:
                        dy = 156.0  # ~89%
                    else:
                        dy = 129.0  # ~84%
                    # Centered dialogue box
                    out.append(([[300, strip_y0 + 10 + dy], [620, strip_y0 + 10 + dy], [620, strip_y0 + 38 + dy], [300, strip_y0 + 38 + dy]], "韩贝塔转身离开这里", 0.95))
                    # Corner watermark (should be ignored)
                    out.append(([[20, strip_y0 + 15], [100, strip_y0 + 15], [100, strip_y0 + 35], [20, strip_y0 + 35]], "右上角台标", 0.95))
                    # UI status panel (should be ignored)
                    out.append(([[350, strip_y0 + 25], [550, strip_y0 + 25], [550, strip_y0 + 50], [350, strip_y0 + 50]], "【精神：10】", 0.95))
            return out, None

        return _ocr

    with patch("backend.hardsub_detector._extract_roi_gray", side_effect=fake_extract):
        cal_single = hardsub_ocr._calibrate_roi_with_ocr(vid, 60_000, 1920, 1080, make_fake_ocr(False), num_samples=6)
        assert cal_single is not None
        assert cal_single["verified_frames"] == 6
        assert cal_single["roi"]["y_pct"] >= 75.0
        assert 9.5 <= cal_single["roi"]["h_pct"] <= 15.5

        cal_multi = hardsub_ocr._calibrate_roi_with_ocr(vid, 60_000, 1920, 1080, make_fake_ocr(True), num_samples=6)
        assert cal_multi is not None
        assert cal_multi["y1_pct"] < cal_multi["y2_pct"]
        assert cal_multi["roi"]["y_pct"] <= cal_multi["y1_pct"]
        assert cal_multi["roi"]["y_pct"] + cal_multi["roi"]["h_pct"] >= cal_multi["y2_pct"]



