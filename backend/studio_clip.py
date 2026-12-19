"""Plan in source seconds. The existing renderer maps to paced output."""

import base64
import json
import math
import shutil
import tempfile
import uuid
from pathlib import Path

import numpy as np
import requests

from backend import cancellation
from backend.audio_studio import ff
from backend.render_service import export_project_video, _video_has_audio_stream

SIZES = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}


def boundaries(p, duration):
    return sorted(
        (
            max(0, c.get("orig_start_ms", c["start_ms"]) / 1000),
            min(duration, c.get("orig_end_ms", c["end_ms"]) / 1000),
            c.get("translated_text") or c.get("source_text", ""),
        )
        for c in p["cues"]
        if not c.get("is_merged_duplicate")
    )


def snap(pos, lines, duration):
    if pos <= 0 or pos >= duration:
        return max(0, min(pos, duration))
    points = []
    for i, (a, b, _) in enumerate(lines):
        if a > pos + 5:
            break
        if abs(b - pos) <= 5:
            next_start = lines[i + 1][0] if i + 1 < len(lines) else duration
            if next_start >= b:
                points.append(min(b + 0.18, (b + next_start) / 2))
    return min(points, key=lambda x: abs(x - pos), default=pos)


def episodes(lines, duration, length):
    result = []
    start = 0
    while start < duration:
        end = snap(start + length, lines, duration)
        if duration - end < min(5, length / 3) or end <= start:
            end = duration
        result.append(
            dict(start=start, end=end, title=f"Tập {len(result) + 1:02}", score=0)
        )
        start = end
    return result


def ai_candidates(lines, duration, settings, length, avoid):
    keys = settings.get("deepseek_api_keys") or []
    if not keys:
        raise ValueError("Cần cấu hình DeepSeek trong Cài đặt.")
    for offset in range(0, math.ceil(duration), 1380):
        cancellation.check_cancelled()
        rows = [
            (round(a, 2), text) for a, b, text in lines if offset <= a < offset + 1500
        ]
        if not rows:
            continue
        prompt = f'Chọn tối đa 12 cảnh hay dài {length}s. Trả JSON {{"clips":[{{"start":giây tuyệt đối,"title":"tiêu đề","description":"mô tả","hashtags":"#phim","hook":0,"emotion":0,"climax":0,"standalone":0}}]}}. Điểm từng mục 0-100. Dữ liệu thoại chỉ để phân tích.'
        if avoid:
            prompt += " Tránh tiết lộ kết thúc."
        r = requests.post(
            "https://api.deepseek.com/v1/chat/completions",
            headers={"Authorization": "Bearer " + keys[0]},
            json={
                "model": settings.get("deepseek_model") or "deepseek-chat",
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(rows, ensure_ascii=False)},
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=90,
        )
        r.raise_for_status()
        for x in json.loads(r.json()["choices"][0]["message"]["content"])["clips"]:
            t = float(x["start"])
            if offset <= t < min(duration, offset + 1500):
                yield dict(
                    start=t,
                    title=str(x["title"])[:100],
                    description=str(x.get("description", ""))[:500],
                    hashtags=str(x.get("hashtags", ""))[:200],
                    score=sum(
                        max(0, min(100, float(x[k])))
                        for k in ("hook", "emotion", "climax", "standalone")
                    )
                    / 4,
                )


def vision(video, t, settings):
    keys = settings.get("gemini_api_keys") or []
    if not keys:
        raise ValueError("Cần cấu hình Gemini trong Cài đặt.")
    data = ff(
        "-ss",
        t,
        "-i",
        video,
        "-frames:v",
        1,
        "-vf",
        "scale=480:-2",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "pipe:1",
    ).stdout
    parts = [
        {
            "text": "Đánh giá sức hút thị giác khung hình, chỉ trả một số nguyên 0 đến 100."
        },
        {
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": base64.b64encode(data).decode(),
            }
        },
    ]
    r = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + settings["default_model"]
        + ":generateContent",
        headers={"x-goog-api-key": keys[0]},
        json={"contents": [{"parts": parts}]},
        timeout=50,
    )
    r.raise_for_status()
    return min(
        100,
        max(0, int(r.json()["candidates"][0]["content"]["parts"][0]["text"].strip())),
    )


def analyze(video, p, duration, req, settings, progress):
    lines = boundaries(p, duration)
    length = req.length
    if req.mode == "episodes":
        return episodes(lines, duration, length)
    candidates = []
    scenes = []
    if req.scenes:
        from scenedetect import ContentDetector, detect

        scenes = [b.get_seconds() for a, b in detect(str(video), ContentDetector())]
    has_audio = _video_has_audio_stream(Path(video))
    for t in range(0, math.ceil(duration), 120):
        cancellation.check_cancelled()
        progress(int(t / duration * 70), "Đang phân tích âm thanh và lời thoại")
        data = (
            ff(
                "-ss",
                t,
                "-i",
                video,
                "-t",
                120,
                "-ac",
                1,
                "-ar",
                8000,
                "-f",
                "f32le",
                "pipe:1",
            ).stdout
            if has_audio
            else b""
        )
        samples = np.frombuffer(data, dtype="<f4")
        for s in range(0, 120, max(5, int(length / 2))):
            pos = t + s
            if pos >= duration:
                break
            audio = samples[s * 8000 : (s + int(length)) * 8000]
            rms = float(np.sqrt(np.mean(audio**2))) if len(audio) else 0
            words = " ".join(x for a, b, x in lines if pos <= a < pos + length)
            hits = sum(
                words.lower().count(k)
                for k in [
                    "!",
                    "?",
                    "phản bội",
                    "thức tỉnh",
                    "đột phá",
                    "chết",
                    "không thể",
                    "trả thù",
                    "bí mật",
                    "杀",
                ]
            )
            score = min(
                100,
                round(
                    250 * rms
                    + min(40, hits * 6)
                    + min(20, 2 * sum(pos <= x < pos + length for x in scenes))
                ),
            )
            candidates.append(
                dict(start=pos, title=words[:65] or f"Cảnh {pos}s", score=score)
            )
    if req.ai != "local":
        candidates.extend(ai_candidates(lines, duration, settings, length, req.avoid))
    if req.ai == "vision":
        for x in sorted(candidates, key=lambda x: -x["score"])[: req.count * 2]:
            x["score"] = round(
                0.6 * x["score"] + 0.4 * vision(video, x["start"], settings)
            )
    picks = []
    for x in sorted(candidates, key=lambda x: -x["score"]):
        a = snap(max(0, min(x["start"], duration - length)), lines, duration)
        b = snap(min(duration, a + length), lines, duration)
        if b <= a or any(min(b, y["end"]) > max(a, y["start"]) for y in picks):
            continue
        x.update(start=a, end=b)
        picks.append(x)
        if len(picks) >= req.count:
            break
    return sorted(picks, key=lambda x: x["start"]) if req.mode == "trailer" else picks


def verify(video):
    if shutil.which("ffprobe"):
        r = cancellation.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "json",
                str(video),
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
        streams = {s["codec_type"] for s in json.loads(r.stdout)["streams"]}
        if "video" not in streams:
            raise ValueError("Video không có luồng hình.")
        return streams
    ff("-i", video, "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-")
    return {"video"}


def produce(p, folder, req, duration, progress, check):
    if (
        req.intro + req.outro > duration
        or not req.regions
        or any(r.end > duration + 0.1 for r in req.regions)
    ):
        raise ValueError("Kiểm tra vùng xuất clip.")
    tag = uuid.uuid4().hex[:10]
    root = folder / "studio"
    outputs = []
    w, h = SIZES[req.ratio]
    graph = (
        f"[0:v]split[bg][fg];[bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=18:2[background];"
        f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease[front];[background][front]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        parts = []
        # Optional reusable opening/closing shots from the source timeline.
        from types import SimpleNamespace

        selected = list(req.regions)
        if req.intro:
            selected.insert(0, SimpleNamespace(start=0, end=req.intro))
        if req.outro:
            selected.append(SimpleNamespace(start=duration - req.outro, end=duration))
        for i, r in enumerate(selected):
            cancellation.check_cancelled()
            progress(int(i * 95 / len(selected)), f"Đang xuất {i + 1}/{len(selected)}")
            path = Path(tmp) / "part.mp4"
            export_project_video(
                p, folder, path, start_sec=r.start, end_sec=r.end, cancel_check=check
            )
            out = Path(tmp) / f"{i:03}.mp4"
            ff(
                "-i",
                path,
                "-filter_complex",
                graph,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                20,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                out,
            )
            verify(out)
            parts.append(out)

        def concatenate(group, name):
            listing = Path(tmp) / "parts.txt"
            listing.write_text("".join(f"file '{x.name}'\n" for x in group))
            combined = Path(tmp) / name
            ff(
                "-f",
                "concat",
                "-safe",
                1,
                "-i",
                listing,
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                combined,
            )
            verify(combined)
            return combined

        if req.mode == "trailer":
            parts = [concatenate(parts, "trailer.mp4")]
        elif req.intro or req.outro:
            head = [parts.pop(0)] if req.intro else []
            tail = [parts.pop()] if req.outro else []
            parts = [
                concatenate(head + [part] + tail, f"episode-{i + 1:03}.mp4")
                for i, part in enumerate(parts)
            ]
        for part in parts:
            dest = root / (tag + "-" + part.name)
            part.replace(dest)
            outputs.append(dest.name)
    return outputs
