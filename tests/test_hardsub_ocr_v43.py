"""Unit tests for CineWeave v4.3.0 Offline Hardsub OCR engine."""

import numpy as np
import pytest

from backend import hardsub_ocr as hocr


def _make_text_frame(w: int, h: int, stripes: list[tuple[int, int, int, int]]) -> np.ndarray:
    """Create a synthetic grayscale frame with crisp high-contrast vertical character strokes."""
    img = np.full((h, w), 30, dtype=np.uint8)
    for (x0, y0, x1, y1) in stripes:
        # Draw alternating bright/dark vertical strokes mimicking CJK glyphs
        for x in range(x0, x1, 4):
            img[y0:y1, x : min(x1, x + 2)] = 240
    return img


def test_detect_subtitle_events_synthetic_frames_and_flicker_rejection():
    w, h = 320, 80
    blank = np.full((h, w), 30, dtype=np.uint8)
    sub_a = _make_text_frame(w, h, [(60, 28, 180, 52)])
    flicker = _make_text_frame(w, h, [(10, 10, 90, 30)])
    sub_b = _make_text_frame(w, h, [(90, 32, 260, 56)])

    # Sequence at 5 FPS (200ms/frame):
    # 0..1 blank | 2..5 sub_a | 6 1-frame flicker | 7..9 sub_a | 10..13 sub_b | 14..15 blank
    seq = (
        [blank, blank]
        + [sub_a] * 4
        + [flicker]
        + [sub_a] * 3
        + [sub_b] * 4
        + [blank, blank]
    )
    events = hocr.detect_subtitle_events(
        enumerate(seq),
        fps=5.0,
        start_offset_ms=1000,
        iou_threshold=0.82,
        min_confirm_frames=2,
        downsample_for_mask=False,
    )
    assert len(events) == 2
    # Event 1 covers frames 2..9 (1400ms .. 3000ms) despite 1-frame flicker
    assert events[0].start_ms == 1400
    assert events[0].end_ms == 3000
    # Event 2 covers frames 10..13 (3000ms .. 3800ms)
    assert events[1].start_ms == 3000
    assert events[1].end_ms == 3800
    assert events[0].best_frame.shape == (h, w)
    assert events[1].best_score > 0


def test_process_same_line_groups_and_removes_nested_boxes():
    # Line 1: two side-by-side boxes + one nested duplicate box inside left box
    b_left = [[10, 10], [100, 10], [100, 40], [10, 40]]
    b_nested = [[20, 14], [80, 14], [80, 36], [20, 36]]
    b_right = [[110, 12], [200, 12], [200, 42], [110, 42]]
    # Line 2: below line 1
    b_line2 = [[30, 55], [170, 55], [170, 85], [30, 85]]

    text, conf, union = hocr.process_same_line(
        [b_right, b_nested, b_line2, b_left],
        ["世界", "你", "第二行", "你好"],
        [0.95, 0.80, 0.90, 0.92],
    )
    assert text == "你好世界\n第二行"
    assert conf >= 0.90
    assert union == (10.0, 10.0, 200.0, 85.0)


def test_concat_batch_ocr_maps_slots_to_full_frame_box_pct_and_filters_low_conf():
    w, h = 400, 100
    events = [
        hocr.SubtitleEvent(
            start_ms=i * 2000,
            end_ms=i * 2000 + 1500,
            best_frame=_make_text_frame(w, h, [(80, 30, 320, 65)]),
            best_score=50.0,
            stroke_bbox=(80, 30, 320, 65),
        )
        for i in range(12)  # 12 events with batch_size=10 -> 2 OCR calls
    ]

    calls = []

    def fake_ocr(canvas: np.ndarray):
        calls.append(canvas.shape)
        # Emit one synthetic box per strip slot by scanning non-zero vertical bands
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
                # Slot 1 gets low confidence (<0.55) to verify filtering
                score = 0.40 if (len(calls) == 1 and slot_num == 1) else 0.92
                poly = [[94, y_mid - 12], [334, y_mid - 12], [334, y_mid + 12], [94, y_mid + 12]]
                out.append((poly, f"台词{len(calls)}_{slot_num}", score))
                slot_num += 1
        return out, None

    # ROI sits at y=75%..95% of 1920x1080 video
    roi_px = (96, 810, 1728, 216)
    cues = hocr.ocr_events_concat_batch(
        events,
        ocr_fn=fake_ocr,
        roi_px=roi_px,
        video_wh=(1920, 1080),
        batch_size=10,
        conf_threshold=0.55,
    )
    assert len(calls) == 2  # 10 + 2
    assert len(cues) == 11  # 12 minus 1 low-confidence slot
    for c in cues:
        bp = c["box_pct"]
        assert 75.0 <= bp["y_pct"] <= 95.0
        assert bp["w_pct"] > 30.0
        assert bp["h_pct"] > 1.0


def test_watermark_filter_duplicate_merge_postprocess_and_qa():
    # 10 cues: 5 are repeating static corner watermark (>40%), 2 are near-identical adjacent cues, 1 is garbage
    raw = [
        {"start_ms": 0, "end_ms": 1000, "source_text": "VIP专享", "box_pct": {"x_pct": 82, "y_pct": 6, "w_pct": 12, "h_pct": 4}},
        {"start_ms": 1000, "end_ms": 2200, "source_text": "你好世界啊", "ocr_confidence": 0.9, "box_pct": {"x_pct": 25, "y_pct": 84, "w_pct": 50, "h_pct": 6}},
        {"start_ms": 2400, "end_ms": 3600, "source_text": "你好世界啊!", "ocr_confidence": 0.95, "box_pct": {"x_pct": 24, "y_pct": 84, "w_pct": 52, "h_pct": 6}},
        {"start_ms": 4000, "end_ms": 5000, "source_text": "VIP专享", "box_pct": {"x_pct": 82, "y_pct": 6, "w_pct": 12, "h_pct": 4}},
        {"start_ms": 5100, "end_ms": 5250, "source_text": "太短", "box_pct": {"x_pct": 30, "y_pct": 84, "w_pct": 40, "h_pct": 6}},  # <250ms garbage
        {"start_ms": 5300, "end_ms": 6000, "source_text": "。。。", "box_pct": {"x_pct": 30, "y_pct": 84, "w_pct": 40, "h_pct": 6}},  # punct-only
        {"start_ms": 6100, "end_ms": 7000, "source_text": "VIP专享", "box_pct": {"x_pct": 82, "y_pct": 6, "w_pct": 12, "h_pct": 4}},
        {"start_ms": 7200, "end_ms": 8200, "source_text": "VIP专享", "box_pct": {"x_pct": 82, "y_pct": 6, "w_pct": 12, "h_pct": 4}},
        {"start_ms": 8400, "end_ms": 9400, "source_text": "VIP专享", "box_pct": {"x_pct": 82, "y_pct": 6, "w_pct": 12, "h_pct": 4}},
        # Long 14s gap before this fast cue (>25 cps: 30 chars in 0.8s = 37.5 cps)
        {"start_ms": 18000, "end_ms": 18800, "source_text": "这是一段非常非常非常长而且语速特别快超过二十五字每秒的测试台词", "box_pct": {"x_pct": 15, "y_pct": 84, "w_pct": 70, "h_pct": 6}},
    ]
    no_wm, wm_removed = hocr.filter_static_watermarks(raw, total_dur_ms=20000)
    assert wm_removed == 5

    merged, dup_merged = hocr.merge_adjacent_similar_cues(no_wm, sim_threshold=0.90)
    assert dup_merged == 1

    cleaned, stats = hocr.postprocess_cues(merged)
    assert stats["dropped_garbage"] == 2
    assert len(cleaned) == 2
    assert cleaned[0]["start_ms"] == 1000 and cleaned[0]["end_ms"] == 3600
    assert cleaned[0]["end_ms"] <= cleaned[1]["start_ms"]

    qa = hocr.build_qa_report(cleaned, total_dur_ms=20000)
    assert qa["long_gap_count"] == 1
    assert qa["fast_cue_count"] == 1
    assert qa["max_cps"] > 25.0
