import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List
from PIL import Image, ImageDraw

from backend.config import FFMPEG_EXE, PROJECTS_DIR
from backend.render_service import resolve_font


DEMO_SCENES = [
    {
        "index": 1,
        "start_ms": 200,
        "end_ms": 3400,
        "speaker_zh": "纳兰嫣然",
        "speaker_vi": "Nạp Lan Yên Nhiên",
        "source_text": "萧炎，三年之约已到，你可敢应战？",
        "translated_text": "Tiêu Viêm, ước hẹn ba năm đã đến, ngươi có dám ứng chiến không?",
        "voice_type": "vi_female_huong",
        "bg_top": (26, 32, 68),
        "bg_bottom": (14, 18, 36),
        "accent": (129, 140, 248),
        "scene_title": "CẢNH 1 · ĐỈNH VÂN LAM TÔNG",
    },
    {
        "index": 2,
        "start_ms": 3600,
        "end_ms": 7200,
        "speaker_zh": "萧炎",
        "speaker_vi": "Tiêu Viêm",
        "source_text": "纳兰嫣然，今日云岚宗之上，我萧炎必不退缩！",
        "translated_text": "Nạp Lan Yên Nhiên, hôm nay trên đỉnh Vân Lam Tông, Tiêu Viêm ta quyết không lùi bước!",
        "voice_type": "BV075_streaming",
        "bg_top": (58, 24, 38),
        "bg_bottom": (22, 12, 20),
        "accent": (249, 115, 22),
        "scene_title": "CẢNH 2 · HỎA LIÊN ĐẤU KHÍ",
    },
    {
        "index": 3,
        "start_ms": 7400,
        "end_ms": 10800,
        "speaker_zh": "药老",
        "speaker_vi": "Dược Lão",
        "source_text": "好强的斗气波动，这小子竟然突破了！",
        "translated_text": "Dao động Đấu Khí mạnh quá, tiểu tử này vậy mà đã đột phá rồi!",
        "voice_type": "multi_male_felipe_uranus_bigtts",
        "bg_top": (18, 48, 52),
        "bg_bottom": (10, 22, 28),
        "accent": (52, 211, 153),
        "scene_title": "CẢNH 3 · DƯỢC LÃO QUAN SÁT",
    },
    {
        "index": 4,
        "start_ms": 11000,
        "end_ms": 14400,
        "speaker_zh": "萧炎",
        "speaker_vi": "Tiêu Viêm",
        "source_text": "师尊放心，弟子定不会辜负您的期望。",
        "translated_text": "Sư tôn yên tâm, đệ tử nhất định sẽ không phụ sự kỳ vọng của người.",
        "voice_type": "BV075_streaming",
        "bg_top": (42, 28, 68),
        "bg_bottom": (16, 12, 32),
        "accent": (232, 121, 249),
        "scene_title": "CẢNH 4 · ĐẠI CHIẾN KHỞI ĐẦU",
    },
]


def ensure_demo_project() -> Dict[str, Any]:
    """Create a default Chinese short-drama project with burned-in Chinese hardsub for instant testing."""
    proj_id = "demo-cdrama-01"
    proj_dir = PROJECTS_DIR / proj_id
    proj_json = proj_dir / "project.json"
    if proj_json.exists():
        try:
            return json.loads(proj_json.read_text(encoding="utf-8"))
        except Exception:
            pass

    proj_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = proj_dir / "_demo_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    vw, vh = 720, 1280
    font_title = resolve_font("Segoe UI", 28)
    font_speaker = resolve_font("Segoe UI", 36)
    font_zh_hardsub = resolve_font("Microsoft YaHei", 32)
    font_badge = resolve_font("Segoe UI", 22)

    concat_lines: List[str] = []
    for idx, sc in enumerate(DEMO_SCENES):
        img = Image.new("RGB", (vw, vh), sc["bg_bottom"])
        draw = ImageDraw.Draw(img)
        # Vertical gradient background
        for y in range(vh):
            t = y / float(vh)
            r = int(sc["bg_top"][0] * (1 - t) + sc["bg_bottom"][0] * t)
            g = int(sc["bg_top"][1] * (1 - t) + sc["bg_bottom"][1] * t)
            b = int(sc["bg_top"][2] * (1 - t) + sc["bg_bottom"][2] * t)
            draw.line([(0, y), (vw, y)], fill=(r, g, b))

        # Decorative cinematic frame & character silhouette card
        acc = sc["accent"]
        draw.rounded_rectangle([(48, 120), (vw - 48, 860)], radius=24, outline=acc, width=3)
        draw.text((76, 152), sc["scene_title"], font=font_title, fill=acc)
        draw.text((76, 210), f"Nhân vật gốc: {sc['speaker_zh']} ({sc['speaker_vi']})", font=font_speaker, fill=(255, 255, 255))
        draw.text(
            (76, 280),
            "Video mẫu Phim Ngắn Trung Quốc (9:16)\nCó sẵn phụ đề cứng Tiếng Trung ở dưới\nđể bạn thử khung Làm Mờ (Blur Region)\nvà lồng tiếng CapCut TTS!",
            font=font_badge,
            fill=(203, 213, 225),
        )

        # Simulated original Chinese Hardsub at Y = 84% (around y=1040..1120)
        hardsub_y = int(vh * 0.84)
        draw.rounded_rectangle(
            [(60, hardsub_y - 34), (vw - 60, hardsub_y + 42)],
            radius=10,
            fill=(10, 10, 15),
        )
        bbox = draw.textbbox((0, 0), sc["source_text"], font=font_zh_hardsub)
        tw = bbox[2] - bbox[0]
        draw.text(
            ((vw - tw) // 2, hardsub_y - 18),
            sc["source_text"],
            font=font_zh_hardsub,
            fill=(255, 235, 140),
        )

        frame_path = frames_dir / f"scene_{idx:02d}.png"
        img.save(frame_path, "PNG")
        dur_sec = 3.65 if idx < len(DEMO_SCENES) - 1 else 3.85
        concat_lines.append(f"file '{frame_path.as_posix()}'")
        concat_lines.append(f"duration {dur_sec:.2f}")

    concat_Lines_str = "\n".join(concat_lines) + f"\nfile '{(frames_dir / 'scene_03.png').as_posix()}'\n"
    concat_file = frames_dir / "concat.txt"
    concat_file.write_text(concat_Lines_str, encoding="utf-8")

    video_out = proj_dir / "source_demo_cdrama.mp4"
    # Generate video with gentle ambient background chord so audio stream exists for mixer & STT
    cmd = [
        FFMPEG_EXE,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=220:sample_rate=44100:duration=14.8",
        "-filter_complex",
        "[1:a]volume=0.05,afade=t=in:st=0:d=1,afade=t=out:st=13.5:d=1.2[a]",
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-r",
        "30",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(video_out),
    ]
    subprocess.run(cmd, capture_output=True, check=False, timeout=60)

    cues = []
    for sc in DEMO_SCENES:
        cues.append(
            {
                "id": f"cue-{sc['index']:04d}",
                "index": sc["index"],
                "start_ms": sc["start_ms"],
                "end_ms": sc["end_ms"],
                "source_text": sc["source_text"],
                "translated_text": sc["translated_text"],
                "speaker": sc["speaker_vi"],
                "voice_type": sc["voice_type"],
                "tts_file": None,
                "tts_audio_url": None,
                "tts_duration_ms": 0,
                "tts_speed": 1.0,
                "volume": 1.0,
            }
        )

    glossary = [
        {
            "zh_name": "萧炎",
            "pinyin": "Xiāo Yán",
            "vi_name": "Tiêu Viêm",
            "gender": "male",
            "role": "Nam chính",
            "pronouns": "Ta / Ngươi",
            "voice_type": "BV075_streaming",
        },
        {
            "zh_name": "纳兰嫣然",
            "pinyin": "Nàlán Yānrán",
            "vi_name": "Nạp Lan Yên Nhiên",
            "gender": "female",
            "role": "Thiếu tông chủ Vân Lam Tông",
            "pronouns": "Ta / Ngươi",
            "voice_type": "vi_female_huong",
        },
        {
            "zh_name": "药老",
            "pinyin": "Yào Lǎo",
            "vi_name": "Dược Lão",
            "gender": "male",
            "role": "Sư tôn của Tiêu Viêm",
            "pronouns": "Lão phu / Tiểu tử",
            "voice_type": "multi_male_felipe_uranus_bigtts",
        },
        {
            "zh_name": "云岚宗",
            "pinyin": "Yúnlán Zōng",
            "vi_name": "Vân Lam Tông",
            "gender": "neutral",
            "role": "Tông môn",
            "pronouns": "",
            "voice_type": "BV074_streaming",
        },
    ]

    project_data = {
        "id": proj_id,
        "name": "Phim Mẫu: Ước Hẹn Ba Năm (Tiên Hiệp 9:16)",
        "genre": "tien_hiep",
        "video_file": "source_demo_cdrama.mp4",
        "video_url": f"/api/projects/{proj_id}/media/source_demo_cdrama.mp4",
        "width": vw,
        "height": vh,
        "fps": 30.0,
        "duration_ms": 14800,
        "gemini_model": "gemini-2.5-flash",
        "narration_mode": "multi_character",  # "single_narrator" or "multi_character"
        "default_voice": "BV074_streaming",
        "auto_speed_fit": True,
        "condense_for_dubbing": True,
        "cues": cues,
        "glossary": glossary,
        "blur_regions": [
            {
                "id": "blur-1",
                "name": "Che Hardsub Tiếng Trung",
                "enabled": True,
                "x_pct": 7.0,
                "y_pct": 80.5,
                "w_pct": 86.0,
                "h_pct": 7.5,
                "sigma": 24,
                "mode": "gaussian",
                "start_ms": 0,
                "end_ms": 14800,
            }
        ],
        "subtitle_style": {
            "font_family": "Segoe UI",
            "font_size": 44,
            "text_color": "#FFFFFF",
            "secondary_color": "#FFD54F",
            "stroke_color": "#000000",
            "stroke_width": 3,
            "shadow_opacity": 0.65,
            "bg_color": "#090D16",
            "bg_opacity": 0.65,
            "pos_x_pct": 50.0,
            "pos_y_pct": 84.0,
            "display_mode": "vi",  # "vi", "bilingual", "zh", "hidden"
        },
        "audio_settings": {
            "original_volume": 0.25,
            "tts_volume": 1.25,
            "bgm_volume": 0.20,
            "auto_ducking": True,
            "ducking_ratio": 0.20,
            "vocal_reduction": False,
        },
        "tracks_state": {
            "video_locked": False,
            "blur_locked": False,
            "blur_muted": False,
            "sub_locked": False,
            "sub_muted": False,
            "tts_locked": False,
            "tts_muted": False,
        },
        "exports": [],
    }
    proj_json.write_text(json.dumps(project_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return project_data
