"""Unit tests for CineWeave v4.3.0 Hardsub -> Blur -> Subtitle Layout Linker."""

from backend import layout_linker as linker


def _make_cue(idx: int, start_ms: int, end_ms: int, y_pct: float, h_pct: float = 5.5, x_pct: float = 20.0, w_pct: float = 60.0, text: str = ""):
    return {
        "id": f"cue-{idx:04d}",
        "index": idx,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "source_text": text or f"台词第{idx}句",
        "box_pct": {"x_pct": x_pct, "y_pct": y_pct, "w_pct": w_pct, "h_pct": h_pct},
    }


def test_dynamic_layout_detects_vertical_shift_and_creates_contiguous_segments():
    # First 10 cues at y=91.0% (Ep1 style), then 10 cues shifted up to y=83.0% (Ep15 style)
    cues = []
    for i in range(10):
        cues.append(_make_cue(i + 1, i * 2000, i * 2000 + 1500, y_pct=91.0, h_pct=5.5, x_pct=18.0, w_pct=64.0))
    for i in range(10, 20):
        cues.append(_make_cue(i + 1, i * 2000, i * 2000 + 1500, y_pct=83.0, h_pct=5.5, x_pct=20.0, w_pct=60.0))

    res = linker.build_layout_from_boxes(cues, total_dur_ms=42_000, layout_mode="dynamic")
    assert res["linked"] is True
    assert res["segment_count"] == 2
    b1, b2 = res["blur_regions"]

    # Contiguous timeline coverage [0 .. 42000]
    assert b1["start_ms"] == 0
    assert b1["end_ms"] == b2["start_ms"]
    assert b2["end_ms"] == 42_000

    # Segment 1 covers y=91.0..96.5 + pad_y 1.2% => y_pct ~ 89.8
    assert 89.0 <= b1["y_pct"] <= 90.5
    # Segment 2 covers y=83.0..88.5 + pad_y 1.2% => y_pct ~ 81.8
    assert 81.0 <= b2["y_pct"] <= 82.5
    # Pad X +1.5% on each side: x=18 -> ~16.5, w=64 -> ~67
    assert abs(b1["x_pct"] - 16.5) < 0.2
    assert abs(b1["w_pct"] - 67.0) < 0.2

    # Auto sigma strictly within [18, 28]
    assert 18 <= b1["sigma"] <= 28
    assert 18 <= b2["sigma"] <= 28

    # Subtitle style centered on primary blur, fontSize clamped [3.2, 3.8]
    st = res["subtitle_style"]
    assert 3.2 <= st["fontSize"] <= 3.8
    assert st["font_size"] == st["fontSize"]
    assert abs(st["posX"] - 50.0) <= 0.5


def test_unified_mode_merges_vertical_shift_into_single_band():
    cues = [
        _make_cue(i + 1, i * 2000, i * 2000 + 1500, y_pct=91.0 if i < 8 else 83.0, h_pct=5.5)
        for i in range(16)
    ]
    res = linker.build_layout_from_boxes(cues, total_dur_ms=34_000, layout_mode="unified")
    assert res["linked"] is True
    assert res["segment_count"] == 1
    b = res["blur_regions"][0]
    assert b["start_ms"] == 0 and b["end_ms"] == 34_000
    # Single band spans from 83.0 - 1.2 = 81.8 up to 96.5 + 1.2 = 97.7
    assert b["y_pct"] <= 82.0
    assert b["y_pct"] + b["h_pct"] >= 97.0


def test_transient_outlier_below_5_cues_does_not_split():
    cues = []
    for i in range(15):
        # 2 transient shifted cues at index 6,7 (<5 consecutive) must NOT create a new segment
        y = 74.0 if i in (6, 7) else 85.0
        cues.append(_make_cue(i + 1, i * 2000, i * 2000 + 1500, y_pct=y, h_pct=5.0))
    res = linker.build_layout_from_boxes(cues, total_dur_ms=32_000, layout_mode="dynamic")
    assert res["segment_count"] == 1


def test_static_watermark_excluded_and_apply_layout_persists():
    # Watermark at top-right persists >40% duration
    cues = [
        _make_cue(1, 0, 12000, y_pct=5.0, h_pct=4.0, x_pct=80.0, w_pct=15.0, text="CHANNEL_LOGO"),
        _make_cue(2, 12500, 22000, y_pct=5.0, h_pct=4.0, x_pct=80.0, w_pct=15.0, text="CHANNEL_LOGO"),
    ]
    for i in range(6):
        cues.append(_make_cue(i + 3, i * 4000, i * 4000 + 2000, y_pct=86.0, h_pct=5.0, text=f"台词{i}"))

    res = linker.build_layout_from_boxes(cues, total_dur_ms=25_000, layout_mode="dynamic")
    assert res["linked"] is True
    assert res["segment_count"] == 1
    assert res["blur_regions"][0]["y_pct"] > 80.0

    proj = {"id": "p1", "blur_regions": [], "subtitle_style": {"fontFamily": "Arial"}}
    linker.apply_layout_to_project(proj, res)
    assert len(proj["blur_regions"]) == 1
    assert proj["subtitle_style"]["fontFamily"] == "Arial"
    assert 3.2 <= proj["subtitle_style"]["fontSize"] <= 3.8
    assert proj["layout_link"]["linked"] is True
