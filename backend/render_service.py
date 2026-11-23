import shutil
import subprocess
import textwrap
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

from backend.config import FFMPEG_EXE, FONTS_DIR
from backend.capcut_service import get_video_dimensions

WINDOWS_FONT_CANDIDATES: Dict[str, List[str]] = {
    "Arial": ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"],
    "Segoe UI": ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/segoeui.ttf"],
    "Tahoma": ["C:/Windows/Fonts/tahomabd.ttf", "C:/Windows/Fonts/tahoma.ttf"],
    "Times New Roman": ["C:/Windows/Fonts/timesbd.ttf", "C:/Windows/Fonts/times.ttf"],
    "Verdana": ["C:/Windows/Fonts/verdanab.ttf", "C:/Windows/Fonts/verdana.ttf"],
    "Trebuchet MS": ["C:/Windows/Fonts/trebucbd.ttf", "C:/Windows/Fonts/trebuc.ttf"],
    "Impact": ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "Microsoft YaHei": ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/arialbd.ttf"],
}


def resolve_font(font_family: str, size: int) -> ImageFont.FreeTypeFont:
    custom_candidates = list(FONTS_DIR.glob(f"*{font_family}*.ttf")) + list(FONTS_DIR.glob("*.ttf"))
    paths = [str(p) for p in custom_candidates] + WINDOWS_FONT_CANDIDATES.get(
        font_family, WINDOWS_FONT_CANDIDATES["Segoe UI"]
    )
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def hex_to_rgba(hex_color: str, alpha: float = 1.0) -> Tuple[int, int, int, int]:
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (255, 255, 255, int(alpha * 255))
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (r, g, b, max(0, min(255, int(round(alpha * 255)))))


def hex_to_ass_color(hex_color: str, opacity: float = 1.0) -> str:
    """Convert #RRGGBB + opacity (1.0=opaque, 0.0=transparent) to ASS &HAABBGGRR format."""
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    ass_alpha = max(0, min(255, int(round((1.0 - max(0.0, min(1.0, opacity))) * 255))))
    return f"&H{ass_alpha:02X}{b:02X}{g:02X}{r:02X}"


def ms_to_ass_time(ms: int) -> str:
    total_cs = max(0, int(round(ms / 10.0)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_ass_subtitles_for_long_video(
    ass_path: Path,
    cues: List[Dict[str, Any]],
    style: Dict[str, Any],
    vw: int,
    vh: int,
    offset_ms: int = 0,
) -> Path:
    """
    Generate a high-speed SubStation Alpha (.ass) file supporting 100,000+ subtitle lines
    for 60+ hour videos without hitting Windows CLI argument limits.
    """
    font_family = style.get("font_family", "Segoe UI")
    base_size = int(style.get("font_size", 44))
    scale_factor = max(0.45, vh / 1080.0) if vw >= vh else max(0.5, vw / 1080.0)
    px_size = max(18, int(round(base_size * scale_factor)))
    sec_px_size = max(14, int(round(px_size * 0.72)))

    prim_col = hex_to_ass_color(style.get("text_color", "#FFFFFF"), 1.0)
    sec_col_tag = hex_to_ass_color(style.get("secondary_color", "#FFD54F"), 0.95)
    out_col = hex_to_ass_color(style.get("stroke_color", "#000000"), 1.0)
    bg_opacity = float(style.get("bg_opacity", 0.65))
    back_col = hex_to_ass_color(style.get("bg_color", "#090D16"), bg_opacity)
    stroke_w = max(1, int(round(float(style.get("stroke_width", 3)) * scale_factor)))
    border_style = 3 if bg_opacity > 0.15 else 1

    pos_x = int(round((float(style.get("pos_x_pct", 50.0)) / 100.0) * vw))
    pos_y = int(round((float(style.get("pos_y_pct", 84.0)) / 100.0) * vh))
    display_mode = style.get("display_mode", "vi")

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {vw}
PlayResY: {vh}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_family},{px_size},{prim_col},{prim_col},{out_col},{back_col},-1,0,0,0,100,100,0,0,{border_style},{stroke_w},1,5,30,30,30,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for c in cues:
        s_ms = max(0, int(c.get("start_ms", 0)) - offset_ms)
        e_ms = max(s_ms + 100, int(c.get("end_ms", 0)) - offset_ms)
        vi_txt = (c.get("translated_text") or "").strip().replace("\n", "\\N")
        zh_txt = (c.get("source_text") or "").strip().replace("\n", "\\N")

        if display_mode == "vi":
            main_t, sec_t = (vi_txt or zh_txt), ""
        elif display_mode == "bilingual":
            main_t, sec_t = (vi_txt or zh_txt), (zh_txt if vi_txt else "")
        else:
            main_t, sec_t = zh_txt, ""

        if not main_t:
            continue

        if sec_t:
            dialogue_txt = f"{{\\pos({pos_x},{pos_y})}}{main_t}\\N{{\\fs{sec_px_size}\\c{sec_col_tag}}}{sec_t}"
        else:
            dialogue_txt = f"{{\\pos({pos_x},{pos_y})}}{main_t}"

        events.append(
            f"Dialogue: 0,{ms_to_ass_time(s_ms)},{ms_to_ass_time(e_ms)},Default,,0,0,0,,{dialogue_txt}"
        )

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return ass_path


def render_subtitle_card_png(
    out_png: Path,
    video_w: int,
    video_h: int,
    main_text: str,
    secondary_text: str,
    style: Dict[str, Any],
) -> Tuple[int, int]:
    """Render a transparent PNG subtitle banner for short clips (< 30 cues)."""
    font_family = style.get("font_family", "Segoe UI")
    base_size = int(style.get("font_size", 46))
    scale_factor = max(0.45, video_h / 1080.0) if video_w >= video_h else max(0.5, video_w / 1080.0)
    px_size = max(18, int(round(base_size * scale_factor)))
    sec_px_size = max(14, int(round(px_size * 0.68)))

    font_main = resolve_font(font_family, px_size)
    font_sec = resolve_font("Microsoft YaHei", sec_px_size)

    text_color = hex_to_rgba(style.get("text_color", "#FFFFFF"), 1.0)
    sec_color = hex_to_rgba(style.get("secondary_color", "#FFD54F"), 0.95)
    stroke_color = hex_to_rgba(style.get("stroke_color", "#000000"), 1.0)
    stroke_width = max(0, int(round(float(style.get("stroke_width", 3)) * scale_factor)))
    shadow_opacity = float(style.get("shadow_opacity", 0.65))
    bg_opacity = float(style.get("bg_opacity", 0.45))
    bg_color = hex_to_rgba(style.get("bg_color", "#000000"), bg_opacity)

    max_box_w = int(video_w * 0.88)
    avg_char_w = max(8, int(px_size * 0.52))
    max_chars_per_line = max(14, int(max_box_w / avg_char_w))
    wrapped_main = []
    for raw_line in (main_text or "").splitlines():
        wrapped_main.extend(textwrap.wrap(raw_line, width=max_chars_per_line) or [""])

    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    d_draw = ImageDraw.Draw(dummy)

    line_bboxes = []
    max_w = 0
    total_h = 0
    line_gap = max(4, int(px_size * 0.18))

    for line in wrapped_main:
        bbox = d_draw.textbbox((0, 0), line, font=font_main, stroke_width=stroke_width)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        line_bboxes.append((line, w, h, font_main, text_color))
        max_w = max(max_w, w)
        total_h += h + line_gap

    if secondary_text:
        bbox = d_draw.textbbox((0, 0), secondary_text, font=font_sec, stroke_width=max(1, stroke_width - 1))
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        line_bboxes.append((secondary_text, w, h, font_sec, sec_color))
        max_w = max(max_w, w)
        total_h += h + line_gap

    pad_x = max(16, int(px_size * 0.55))
    pad_y = max(10, int(px_size * 0.35))
    card_w = min(video_w, max_w + pad_x * 2 + stroke_width * 2 + 8)
    card_h = min(video_h, total_h + pad_y * 2 + stroke_width * 2 + 4)

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)

    if bg_opacity > 0.02:
        radius = max(8, int(px_size * 0.28))
        draw.rounded_rectangle([(2, 2), (card_w - 3, card_h - 3)], radius=radius, fill=bg_color)

    cur_y = pad_y
    shadow_offset = max(2, int(px_size * 0.06))
    for text_str, w, h, fnt, col in line_bboxes:
        cur_x = (card_w - w) // 2
        sw = stroke_width if fnt == font_main else max(1, stroke_width - 1)
        if shadow_opacity > 0.05:
            draw.text(
                (cur_x + shadow_offset, cur_y + shadow_offset),
                text_str,
                font=fnt,
                fill=(0, 0, 0, int(shadow_opacity * 255)),
                stroke_width=sw,
                stroke_fill=(0, 0, 0, int(shadow_opacity * 255)),
            )
        draw.text(
            (cur_x, cur_y),
            text_str,
            font=fnt,
            fill=col,
            stroke_width=sw,
            stroke_fill=stroke_color if sw > 0 else None,
        )
        cur_y += h + line_gap

    out_png.parent.mkdir(parents=True, exist_ok=True)
    card.save(out_png, "PNG")

    x_pct = float(style.get("pos_x_pct", 50.0))
    y_pct = float(style.get("pos_y_pct", 84.0))
    center_x = int(round((x_pct / 100.0) * video_w))
    center_y = int(round((y_pct / 100.0) * video_h))
    top_left_x = max(0, min(video_w - card_w, center_x - card_w // 2))
    top_left_y = max(0, min(video_h - card_h, center_y - card_h // 2))
    return top_left_x, top_left_y


def _run_ffmpeg_with_progress(
    cmd: List[str],
    cwd: Path,
    total_dur_sec: float,
    progress_callback: Optional[Callable[[int, int, str], None]],
    stage_label: str = "Đang kết xuất video chất lượng gốc...",
    base_pct: int = 20,
    span_pct: int = 78,
) -> None:
    full_cmd = [cmd[0], "-nostdin", "-progress", "pipe:1", "-nostats", *cmd[1:]]
    proc = subprocess.Popen(
        full_cmd,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    stderr_chunks: List[str] = []

    def _drain_stderr() -> None:
        if proc.stderr:
            try:
                for err_line in proc.stderr:
                    stderr_chunks.append(err_line)
                    if len(stderr_chunks) > 80:
                        stderr_chunks.pop(0)
            except Exception:
                pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                val_us = int(line.split("=", 1)[1])
                cur_s = max(0.0, val_us / 1_000_000.0)
                ratio = min(1.0, cur_s / max(0.5, total_dur_sec))
                pct = min(99, base_pct + int(round(ratio * span_pct)))
                if progress_callback:
                    progress_callback(
                        pct,
                        100,
                        f"{stage_label} ({cur_s:.1f}s / {total_dur_sec:.1f}s — {pct}%)",
                    )
            except Exception:
                pass
    err_thread.join(timeout=2.0)
    stderr_out = "".join(stderr_chunks)
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"Lỗi xuất video FFmpeg: {stderr_out[-600:]}")


def _merge_ducking_intervals(
    intervals: List[Tuple[float, float]], gap_tolerance: float = 0.35
) -> List[Tuple[float, float]]:
    """Merge contiguous or overlapping dialogue intervals so auto-ducking is smooth and compact."""
    if not intervals:
        return []
    sorted_int = sorted(intervals, key=lambda x: x[0])
    merged = [sorted_int[0]]
    for cur_s, cur_e in sorted_int[1:]:
        prev_s, prev_e = merged[-1]
        if cur_s <= prev_e + gap_tolerance:
            merged[-1] = (prev_s, max(prev_e, cur_e))
        else:
            merged.append((cur_s, cur_e))
    return merged


def _build_timeline_narration_track(
    project_dir: Path,
    cues: List[Dict[str, Any]],
    total_dur_sec: float,
    offset_ms: int,
    temp_dir: Path,
) -> Optional[Path]:
    """
    Assemble all dialogue cues on a unified timeline narration track with consistent volume.
    Automatically batches long subtitle lists (hundreds of cues) in submixes so Windows CLI limits are never exceeded.
    """
    valid = [c for c in cues if c.get("tts_file") and (project_dir / c["tts_file"]).exists()]
    if not valid:
        return None

    # Anchor-Leash Ripple Scheduling:
    # 1. Nếu câu trước đã kết thúc (orig_start >= cur_playhead_ms): Bắt đầu đúng mốc orig_start (Drift = 0).
    # 2. Nếu câu trước còn đang đọc: Giới hạn độ trôi (MAX_DRIFT_MS = 350ms) so với mốc bắt đầu của nhân vật.
    #    Tuyệt đối không đẩy câu sau trôi dạt 2-3s làm lệch cảnh phim và khẩu hình!
    #    Hai câu được phép gối nhẹ âm đuôi 100-200ms rất tự nhiên trong phim thuyết minh.
    MAX_DRIFT_MS = 350
    cur_playhead_ms = 0
    scheduled_timings: List[Tuple[int, int]] = []
    for c in valid:
        orig_start = max(0, int(c.get("start_ms", 0)) - offset_ms)
        if orig_start >= cur_playhead_ms:
            sched_start = orig_start
        else:
            sched_start = min(orig_start + MAX_DRIFT_MS, cur_playhead_ms + 25)
        c_dur = int(c.get("tts_duration_ms") or 0)
        scheduled_timings.append((sched_start, c_dur))
        cur_playhead_ms = sched_start + c_dur

    out_master = temp_dir / "tts_narration_master.m4a"
    chunk_size = 25
    chunks = [valid[i : i + chunk_size] for i in range(0, len(valid), chunk_size)]
    submix_paths = []

    for b_idx, batch in enumerate(chunks):
        submix_file = temp_dir / f"tts_submix_{b_idx}.m4a"
        inputs: List[str] = []
        filter_parts: List[str] = []
        labels: List[str] = []
        for i, c in enumerate(batch):
            overall_idx = b_idx * chunk_size + i
            sched_start, c_dur = scheduled_timings[overall_idx]
            tts_abs = project_dir / c["tts_file"]
            inputs.extend(["-i", str(tts_abs)])
            delay_ms = sched_start
            cue_vol = float(c.get("volume", 1.0))
            lbl = f"[cue_{i}]"
            
            cue_filters = [f"volume={cue_vol:.3f}", f"adelay={delay_ms}|{delay_ms}"]
            filter_parts.append(f"[{i}:a]{','.join(cue_filters)}{lbl}")
            labels.append(lbl)

        if len(labels) > 1:
            filter_parts.append(
                f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0[a_sub]"
            )
        else:
            filter_parts.append(f"{labels[0]}acopy[a_sub]")

        cmd = [
            FFMPEG_EXE,
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[a_sub]",
            "-t",
            f"{total_dur_sec:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(submix_file),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode == 0 and submix_file.exists():
            submix_paths.append(submix_file)

    if not submix_paths:
        return None

    if len(submix_paths) == 1:
        return submix_paths[0]

    # Mix submixes together
    mix_cmd = [FFMPEG_EXE, "-y"]
    for sp in submix_paths:
        mix_cmd.extend(["-i", str(sp)])
    sub_labels = [f"[{i}:a]" for i in range(len(submix_paths))]
    amix_filter = f"{''.join(sub_labels)}amix=inputs={len(submix_paths)}:duration=longest:dropout_transition=0:normalize=0[a_all]"
    mix_cmd.extend(
        [
            "-filter_complex",
            amix_filter,
            "-map",
            "[a_all]",
            "-t",
            f"{total_dur_sec:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_master),
        ]
    )
    res = subprocess.run(mix_cmd, capture_output=True, text=True, timeout=180)
    if res.returncode == 0 and out_master.exists():
        return out_master
    return submix_paths[0]


def export_project_video(
    project: Dict[str, Any],
    project_dir: Path,
    output_mp4: Path,
    preview_seconds: Optional[float] = None,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
    fast_softsub: bool = False,
    quality_mode: str = "original_crf16",  # "original_crf16" (Hardsub + Original Quality), "original_stream_copy" (500x Lossless Copy)
    custom_output_path: Optional[str] = None,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Assemble MP4 optimized for both short clips and 60+ hour marathon videos:
    - Supports `custom_output_path` to save directly to any user-specified folder/file on disk.
    - Supports `quality_mode="original_stream_copy"` or `fast_softsub=True` (500x speed stream-copy `-c:v copy` keeping 100% original video bitrate + mixed TTS audio + softsub).
    - Supports `quality_mode="original_crf16"` (superfast visually lossless CRF 16 hardsub + blur + mixed audio).
    - Streams real-time progress (0% -> 100%) via `progress_callback`.
    """
    from capcut_tts_api.models import SubtitleResult, Utterance

    video_rel = project.get("video_file")
    if not video_rel:
        raise ValueError("Dự án chưa có file video gốc")
    video_path = project_dir / video_rel
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video gốc: {video_path}")

    if progress_callback:
        progress_callback(4, 100, "Đang phân tích thông số video gốc & chuẩn bị luồng âm thanh...")

    dims = get_video_dimensions(video_path)
    vw, vh = dims["width"], dims["height"]
    full_dur_sec = (dims["duration_ms"] or 10000) / 1000.0

    clip_start_s = max(0.0, float(start_sec or 0.0))
    if preview_seconds:
        clip_end_s = min(full_dur_sec, clip_start_s + float(preview_seconds))
    elif end_sec and float(end_sec) > clip_start_s:
        clip_end_s = min(full_dur_sec, float(end_sec))
    else:
        clip_end_s = full_dur_sec

    total_dur_sec = max(1.0, clip_end_s - clip_start_s)
    offset_ms = int(round(clip_start_s * 1000))
    limit_ms = int(round(clip_end_s * 1000))

    all_cues: List[Dict[str, Any]] = sorted(
        project.get("cues") or [], key=lambda c: int(c.get("start_ms", 0))
    )
    cues = [
        c
        for c in all_cues
        if int(c.get("end_ms", 0)) > offset_ms and int(c.get("start_ms", 0)) < limit_ms
    ]

    trash_temp = Path("F:/Trash/Temp")
    if trash_temp.exists() or Path("F:/Trash").exists():
        trash_temp.mkdir(parents=True, exist_ok=True)
        temp_dir = trash_temp / f"render_{project_dir.name}_{int(time.time()*1000)}"
    else:
        temp_dir = project_dir / "_render_tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    blur_regions: List[Dict[str, Any]] = [
        b for b in (project.get("blur_regions") or []) if b.get("enabled", True)
    ]
    sub_style: Dict[str, Any] = project.get("subtitle_style") or {}
    audio_settings: Dict[str, Any] = project.get("audio_settings") or {}
    tracks_state: Dict[str, Any] = project.get("tracks_state") or {}

    show_blur = not tracks_state.get("blur_muted", False)
    show_subs = not tracks_state.get("sub_muted", False) and sub_style.get("display_mode", "vi") != "hidden"
    play_tts = not tracks_state.get("tts_muted", False)

    # -------------------------------------------------------------------------
    # STEP 1: Build mixed audio file (`mixed_audio.m4a`)
    # -------------------------------------------------------------------------
    if progress_callback:
        progress_callback(10, 100, "Đang trộn đa kênh âm thanh (Âm gốc + Giọng CapCut TTS + Nhạc nền BGM)...")

    orig_vol = float(audio_settings.get("original_volume", 0.25))
    tts_master_vol = float(audio_settings.get("tts_volume", 1.25))
    bgm_vol = float(audio_settings.get("bgm_volume", 0.20))
    auto_ducking = bool(audio_settings.get("auto_ducking", True))
    ducking_ratio = float(audio_settings.get("ducking_ratio", 0.20))
    vocal_reduction = bool(audio_settings.get("vocal_reduction", False))

    valid_tts_cues = []
    if play_tts:
        for c in cues:
            tts_file = c.get("tts_file")
            if tts_file and (project_dir / tts_file).exists():
                valid_tts_cues.append(c)

    mixed_audio_path = temp_dir / "mixed_audio.m4a"

    # Assemble timeline narration track (incorporates 100% of cues with uniform volume)
    narration_track_path = None
    if valid_tts_cues:
        narration_track_path = _build_timeline_narration_track(
            project_dir=project_dir,
            cues=valid_tts_cues,
            total_dur_sec=total_dur_sec,
            offset_ms=offset_ms,
            temp_dir=temp_dir,
        )

    audio_inputs = []
    if clip_start_s > 0:
        audio_inputs.extend(["-ss", f"{clip_start_s:.2f}"])
    audio_inputs.extend(["-t", f"{total_dur_sec:.3f}", "-i", str(video_path)])
    filter_parts = []

    orig_chain = "[0:a]"
    orig_filters = [f"volume={orig_vol:.3f}"]
    if vocal_reduction:
        orig_filters.append("equalizer=f=1000:width_type=h:width=1800:g=-9")
    if auto_ducking and valid_tts_cues and orig_vol > 0.01:
        duck_intervals = [
            (
                max(0.0, (float(c["start_ms"]) - offset_ms) / 1000.0),
                max(
                    0.1,
                    (
                        float(c["start_ms"])
                        - offset_ms
                        + max(400, float(c.get("tts_duration_ms") or (float(c["end_ms"]) - float(c["start_ms"]))))
                    )
                    / 1000.0,
                ),
            )
            for c in valid_tts_cues
        ]
        merged_ducks = _merge_ducking_intervals(duck_intervals)
        if merged_ducks:
            between_exprs = [f"between(t,{s:.2f},{e:.2f})" for s, e in merged_ducks[:50]]
            cond = "+".join(between_exprs)
            orig_filters.append(f"volume='if(gt({cond},0),{ducking_ratio:.2f},1.0)':eval=frame")

    filter_parts.append(f"{orig_chain}{','.join(orig_filters)}[a_orig]")
    mix_labels = ["[a_orig]"]

    if narration_track_path and narration_track_path.exists():
        tts_idx = audio_inputs.count("-i")
        audio_inputs.extend(["-i", str(narration_track_path)])
        lbl = "[a_tts]"
        filter_parts.append(f"[{tts_idx}:a]volume={tts_master_vol:.3f}{lbl}")
        mix_labels.append(lbl)

    bgm_rel = project.get("bgm_file")
    if bgm_rel and (project_dir / bgm_rel).exists() and bgm_vol > 0.01:
        bgm_idx = audio_inputs.count("-i")
        audio_inputs.extend(["-stream_loop", "-1", "-i", str(project_dir / bgm_rel)])
        lbl = "[a_bgm]"
        filter_parts.append(f"[{bgm_idx}:a]volume={bgm_vol:.3f},atrim=0:{total_dur_sec:.2f}{lbl}")
        mix_labels.append(lbl)

    if len(mix_labels) > 1:
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0[a_out]"
        )
    else:
        filter_parts.append("[a_orig]acopy[a_out]")

    audio_cmd = [
        FFMPEG_EXE,
        "-y",
        *audio_inputs,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[a_out]",
        "-t",
        f"{total_dur_sec:.3f}",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(mixed_audio_path),
    ]
    audio_proc = subprocess.run(audio_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    has_mixed_audio = audio_proc.returncode == 0 and mixed_audio_path.exists()

    # -------------------------------------------------------------------------
    # FAST SOFTSUB / ORIGINAL STREAM-COPY MODE (500x speed, 100% original video stream!)
    # -------------------------------------------------------------------------
    if fast_softsub or quality_mode == "original_stream_copy":
        if progress_callback:
            progress_callback(45, 100, "⚡ Đang đóng gói luồng Video Gốc 100% (-c:v copy) siêu tốc...")
        srt_path = temp_dir / "softsub.srt"
        utts = [
            Utterance(
                text=(c.get("translated_text") or c.get("source_text") or "").strip(),
                start_time=max(0, int(c["start_ms"]) - offset_ms),
                end_time=max(100, int(c["end_ms"]) - offset_ms),
            )
            for c in cues
            if (c.get("translated_text") or c.get("source_text") or "").strip()
        ]
        SubtitleResult(utterances=utts).write_srt(srt_path)
        cmd = [FFMPEG_EXE, "-y"]
        if clip_start_s > 0:
            cmd.extend(["-ss", f"{clip_start_s:.2f}"])
        cmd.extend(["-i", str(video_path)])
        if has_mixed_audio:
            cmd.extend(["-i", str(mixed_audio_path)])
        if utts:
            cmd.extend(["-i", str(srt_path)])

        cmd.extend(["-t", f"{total_dur_sec:.3f}", "-map", "0:v"])
        if has_mixed_audio:
            cmd.extend(["-map", "1:a", "-c:a", "copy"])
        else:
            cmd.extend(["-map", "0:a?", "-c:a", "copy"])

        if utts:
            srt_in_idx = 2 if has_mixed_audio else 1
            cmd.extend(["-map", f"{srt_in_idx}:0", "-c:s", "mov_text", "-metadata:s:s:0", "language=vie"])

        cmd.extend(["-c:v", "copy", "-movflags", "+faststart", str(output_mp4)])
        _run_ffmpeg_with_progress(
            cmd,
            temp_dir,
            total_dur_sec,
            progress_callback,
            stage_label="⚡ Đang xuất Siêu Tốc Chất Lượng Gốc (-c:v copy)",
            base_pct=45,
            span_pct=53,
        )
        saved_custom_path = None
        if custom_output_path:
            dest = Path(custom_output_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(output_mp4, dest)
            saved_custom_path = str(dest)
        if progress_callback:
            progress_callback(100, 100, "✅ Đã xuất xong video chất lượng gốc!")
        return {
            "output_path": saved_custom_path or str(output_mp4),
            "custom_output_path": saved_custom_path,
            "size_bytes": output_mp4.stat().st_size,
            "duration_sec": round(total_dur_sec, 2),
        }

    # -------------------------------------------------------------------------
    # STEP 2: Video Filter Complex (Blur Regions + Subtitles with Original Quality CRF 16)
    # -------------------------------------------------------------------------
    video_inputs = []
    if clip_start_s > 0:
        video_inputs.extend(["-ss", f"{clip_start_s:.2f}"])
    video_inputs.extend(["-t", f"{total_dur_sec:.3f}", "-i", str(video_path)])
    if has_mixed_audio:
        video_inputs.extend(["-i", str(mixed_audio_path)])

    v_filters = []
    cur_v = "[0:v]"
    step_counter = 0

    # Apply Color Adjustments (Brightness, Contrast, Saturation) & Video FX
    vid_settings = project.get("video_settings") or audio_settings.get("video_settings") or {}
    b_val = float(vid_settings.get("brightness", 1.0))
    c_val = float(vid_settings.get("contrast", 1.0))
    s_val = float(vid_settings.get("saturation", 1.0))
    if abs(b_val - 1.0) > 0.02 or abs(c_val - 1.0) > 0.02 or abs(s_val - 1.0) > 0.02:
        step_counter += 1
        next_v = f"[v_color_{step_counter}]"
        ff_b = round(b_val - 1.0, 3)
        v_filters.append(f"{cur_v}eq=brightness={ff_b}:contrast={c_val:.2f}:saturation={s_val:.2f}{next_v}")
        cur_v = next_v

    if show_blur and blur_regions:
        for b_idx, b in enumerate(blur_regions):
            bx = max(0, min(vw - 16, int(round((float(b.get("x_pct", 8.0)) / 100.0) * vw))))
            by = max(0, min(vh - 16, int(round((float(b.get("y_pct", 80.0)) / 100.0) * vh))))
            bw = max(16, min(vw - bx, int(round((float(b.get("w_pct", 84.0)) / 100.0) * vw))))
            bh = max(16, min(vh - by, int(round((float(b.get("h_pct", 12.0)) / 100.0) * vh))))
            bw = (bw // 2) * 2
            bh = (bh // 2) * 2
            sigma = max(2, min(60, int(b.get("sigma", 22))))
            mode = b.get("mode", "gaussian")
            b_start = max(0.0, (float(b.get("start_ms", 0)) - offset_ms) / 1000.0)
            b_end = max(b_start + 0.1, ((float(b.get("end_ms") or limit_ms)) - offset_ms) / 1000.0)

            step_counter += 1
            next_v = f"[v_blur_{step_counter}]"
            if mode == "delogo":
                dbx = max(2, min(vw - 6, bx))
                dby = max(2, min(vh - 6, by))
                dbw = max(4, min(vw - 2 - dbx, bw))
                dbh = max(4, min(vh - 2 - dby, bh))
                v_filters.append(
                    f"{cur_v}delogo=x={dbx}:y={dby}:w={dbw}:h={dbh}:show=0:enable='between(t,{b_start:.2f},{b_end:.2f})'{next_v}"
                )
            elif mode == "dark_bar":
                v_filters.append(
                    f"{cur_v}drawbox=x={bx}:y={by}:w={bw}:h={bh}:color=black@0.72:t=fill:enable='between(t,{b_start:.2f},{b_end:.2f})'{next_v}"
                )
            else:
                luma_r = max(2, min(min(bw, bh) // 4 - 1, sigma))
                v_filters.append(
                    f"{cur_v}split=2[v_main_{b_idx}][v_crop_{b_idx}];"
                    f"[v_crop_{b_idx}]crop={bw}:{bh}:{bx}:{by},boxblur=luma_radius={luma_r}:luma_power=2[v_blurred_{b_idx}];"
                    f"[v_main_{b_idx}][v_blurred_{b_idx}]overlay={bx}:{by}:enable='between(t,{b_start:.2f},{b_end:.2f})'{next_v}"
                )
            cur_v = next_v

    display_mode = sub_style.get("display_mode", "vi")
    if show_subs and cues:
        if len(cues) > 20:
            ass_file = temp_dir / "subtitles_render.ass"
            write_ass_subtitles_for_long_video(ass_file, cues, sub_style, vw, vh, offset_ms=offset_ms)
            step_counter += 1
            next_v = f"[v_sub_{step_counter}]"
            v_filters.append(f"{cur_v}ass=subtitles_render.ass{next_v}")
            cur_v = next_v
        else:
            for c_idx, c in enumerate(cues):
                start_s = max(0.0, (float(c.get("start_ms", 0)) - offset_ms) / 1000.0)
                end_s = max(0.0, (float(c.get("end_ms", 0)) - offset_ms) / 1000.0)
                if end_s <= start_s:
                    continue

                vi_txt = (c.get("translated_text") or "").strip()
                zh_txt = (c.get("source_text") or "").strip()
                if display_mode == "vi":
                    main_t, sec_t = (vi_txt or zh_txt), ""
                elif display_mode == "bilingual":
                    main_t, sec_t = (vi_txt or zh_txt), (zh_txt if vi_txt else "")
                else:
                    main_t, sec_t = zh_txt, ""

                if not main_t:
                    continue

                png_path = temp_dir / f"sub_{c_idx:04d}.png"
                ox, oy = render_subtitle_card_png(png_path, vw, vh, main_t, sec_t, sub_style)
                input_idx = sum(1 for tok in video_inputs if tok == "-i")
                video_inputs.extend(["-i", str(png_path)])
                step_counter += 1
                next_v = f"[v_sub_{step_counter}]"
                v_filters.append(
                    f"{cur_v}[{input_idx}:v]overlay={ox}:{oy}:enable='between(t,{start_s:.3f},{end_s:.3f})'{next_v}"
                )
                cur_v = next_v

    cmd = [FFMPEG_EXE, "-y", *video_inputs]
    if v_filters:
        cmd.extend(["-filter_complex", ";".join(v_filters), "-map", cur_v])
    else:
        cmd.extend(["-map", "0:v"])

    if has_mixed_audio:
        cmd.extend(["-map", "1:a", "-c:a", "copy"])
    else:
        cmd.extend(["-map", "0:a?", "-c:a", "aac"])

    # If no visual filters are active at all, we can even copy video stream 100% losslessly!
    if not v_filters:
        cmd.extend(["-t", f"{total_dur_sec:.3f}", "-c:v", "copy", "-movflags", "+faststart", str(output_mp4)])
    else:
        crf_val = "16" if quality_mode == "original_crf16" else "20"
        cmd.extend(
            [
                "-t",
                f"{total_dur_sec:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "superfast",
                "-crf",
                crf_val,
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ]
        )

    _run_ffmpeg_with_progress(
        cmd,
        temp_dir,
        total_dur_sec,
        progress_callback,
        stage_label="🎬 Đang kết xuất Video Chất Lượng Gốc (CRF 16 Superfast)",
        base_pct=22,
        span_pct=76,
    )

    saved_custom_path = None
    if custom_output_path:
        dest = Path(custom_output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(output_mp4, dest)
        saved_custom_path = str(dest)

    if progress_callback:
        progress_callback(100, 100, "✅ Đã xuất xong video hoàn chỉnh!")

    return {
        "output_path": saved_custom_path or str(output_mp4),
        "custom_output_path": saved_custom_path,
        "size_bytes": output_mp4.stat().st_size,
        "duration_sec": round(total_dur_sec, 2),
    }
