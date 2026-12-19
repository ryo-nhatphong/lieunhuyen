"""Reversible audio edits. Keep PCM channels and the source timeline intact."""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import shutil
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import requests

from backend import cancellation
from backend.config import FFMPEG_EXE
from backend.subtitle_engine import source_id


def ff(*args):
    return cancellation.run(
        [FFMPEG_EXE, "-loglevel", "error", "-y", *map(str, args)],
        capture_output=True,
        check=True,
        timeout=3600,
    )


def split(source, root, duration, progress):
    if (root / "vocals.wav").is_file() and (root / "no_vocals.wav").is_file():
        return
    if shutil.disk_usage(root).free < duration * 360000 + 800 * 1024**2:
        raise ValueError("Thiếu dung lượng cho hai track tách giọng.")
    import importlib.util

    if not importlib.util.find_spec("demucs"):
        raise ValueError("Chưa cài Demucs. Dùng quét nhanh hoặc cài thư viện tùy chọn.")
    with tempfile.TemporaryDirectory(dir=root) as t:
        base = Path(t)
        stems = ["vocals", "no_vocals"]
        with (
            wave.open(str(base / "vocals.wav"), "wb") as v,
            wave.open(str(base / "no_vocals.wav"), "wb") as n,
        ):
            for w in (v, n):
                w.setparams((2, 2, 44100, 0, "NONE", ""))
            for start in range(0, int(np.ceil(duration)), 300):
                progress(round(start / duration * 75), "Đang tách giọng và nền")
                pad = min(start, 2)
                ff(
                    "-ss",
                    start - pad,
                    "-i",
                    source,
                    "-t",
                    302 + pad,
                    "-ac",
                    2,
                    "-ar",
                    44100,
                    base / "part.wav",
                )
                cancellation.run(
                    [
                        sys.executable,
                        "-m",
                        "demucs",
                        "-n",
                        "htdemucs",
                        "--two-stems",
                        "vocals",
                        "--segment",
                        "6",
                        "-o",
                        t,
                        str(base / "part.wav"),
                    ],
                    capture_output=True,
                    check=True,
                    timeout=7200,
                )
                for stem, w in zip(stems, (v, n)):
                    with wave.open(
                        str(base / "htdemucs" / "part" / (stem + ".wav")), "rb"
                    ) as r:
                        if (r.getnchannels(), r.getsampwidth(), r.getframerate()) != (
                            2,
                            2,
                            44100,
                        ):
                            raise ValueError("Định dạng Demucs không tương thích.")
                        r.setpos(pad * 44100)
                        w.writeframes(r.readframes(300 * 44100))
        for name in stems:
            (base / (name + ".wav")).replace(root / (name + ".wav"))


def identify(track, region, provider):
    if provider == "offline":
        return
    sample = ff(
        "-ss",
        region["start"],
        "-i",
        track,
        "-t",
        min(12, region["end"] - region["start"]),
        "-ar",
        16000,
        "-ac",
        1,
        "-f",
        "wav",
        "pipe:1",
    ).stdout
    try:
        if provider == "shazam":
            from shazamio import Shazam

            async def recognize():
                return await asyncio.wait_for(Shazam().recognize(sample), timeout=25)

            song = asyncio.run(recognize()).get("track", {})
            title, artist = song.get("title"), song.get("subtitle")
        else:
            host = os.environ["ACR_HOST"]
            if not host.endswith(".acrcloud.com") or "/" in host:
                raise ValueError()
            key = os.environ["ACR_KEY"]
            ts = str(int(time.time()))
            msg = "\n".join(["POST", "/v1/identify", key, "audio", "1", ts])
            sig = base64.b64encode(
                hmac.new(
                    os.environ["ACR_SECRET"].encode(), msg.encode(), hashlib.sha1
                ).digest()
            ).decode()
            r = requests.post(
                "https://" + host + "/v1/identify",
                files={"sample": ("sample.wav", sample)},
                data=dict(
                    access_key=key,
                    timestamp=ts,
                    signature=sig,
                    signature_version=1,
                    data_type="audio",
                    sample_bytes=len(sample),
                ),
                timeout=25,
            )
            info = r.json()
            if info["status"]["code"] == 1001:
                return
            song = info["metadata"]["music"][0]
            title, artist = song["title"], song["artists"][0]["name"]
        if title:
            region.update(
                status="match",
                title=title,
                artist=artist,
                album=song.get("album", {}).get("name", "")
                if isinstance(song.get("album"), dict)
                else "",
            )
    except Exception:
        region["status"] = "error"


def scan(source, root, duration, deep, provider, progress):
    if deep:
        split(source, root, duration, progress)
    track = root / "no_vocals.wav" if deep else source
    cache = root / f"{source_id(track)}-{provider}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    levels = []
    regions = []
    for t in range(0, int(np.ceil(duration)), 120):
        progress(75 + int(15 * t / duration), "Đang phân tích âm thanh")
        raw = ff(
            "-ss",
            t,
            "-i",
            track,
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
        audio = np.frombuffer(raw, dtype="<f4")
        for i in range(0, len(audio), 4000):
            part = audio[i : i + 4000]
            rms = float(np.sqrt(np.mean(part**2)))
            levels.append(round(min(1, rms * 5), 3))
            if rms < 0.009 or len(part) < 2048:
                continue
            spectrum = abs(np.fft.rfft(part * np.hanning(len(part))))[3:]
            flat = np.exp(np.mean(np.log(spectrum + 1e-8))) / (spectrum.mean() + 1e-8)
            if flat > 0.55:
                continue
            at = t + i / 8000
            if regions and at - regions[-1]["end"] <= 1:
                regions[-1]["end"] = min(duration, at + 0.5)
            else:
                regions.append(
                    dict(start=at, end=min(duration, at + 0.5), status="suspect")
                )
    regions = [r for r in regions if r["end"] - r["start"] >= 8]
    for i, region in enumerate(regions):
        cancellation.check_cancelled()
        progress(90 + int(9 * i / len(regions)), "Đang đối chiếu bài hát")
        identify(track, region, provider)
    result = dict(levels=levels, regions=regions, deep=deep, duration=duration)
    if not any(r["status"] == "error" for r in regions):
        cache.write_text(json.dumps(result))
    return result


def apply(source, root, duration, regions, mode, gain, progress):
    if not regions:
        raise ValueError("Chưa chọn vùng xử lý.")
    target = root / "cleaned_audio.wav"
    if shutil.disk_usage(root).free < duration * 192000 + 64 * 1024**2:
        raise ValueError("Thiếu dung lượng cho âm thanh đã lọc.")
    if mode != "duck":
        split(source, root, duration, progress)
    with tempfile.TemporaryDirectory(dir=root) as t:
        tmp = Path(t) / "out.wav"
        with wave.open(str(tmp), "wb") as w:
            w.setparams((2, 2, 44100, 0, "NONE", ""))
            for start in range(0, int(np.ceil(duration)), 30):
                progress(75 + int(24 * start / duration), "Đang trộn vùng chọn")

                def pcm(path):
                    data = ff(
                        "-ss",
                        start,
                        "-i",
                        path,
                        "-t",
                        min(duration - start, 30),
                        "-ar",
                        44100,
                        "-ac",
                        2,
                        "-f",
                        "f32le",
                        "pipe:1",
                    ).stdout
                    return np.frombuffer(data, dtype="<f4").reshape(-1, 2)

                raw = pcm(source)
                seconds = np.arange(len(raw)) / 44100 + start
                mask = np.zeros(len(raw))
                for region in regions:
                    a, b = region["start"], region["end"]
                    if b > start and a < start + 30:
                        mask = np.maximum(
                            mask,
                            np.clip(np.minimum(seconds - a, b - seconds) / 0.15, 0, 1),
                        )
                new = raw * gain
                if mode != "duck":
                    track = pcm(
                        root / ("vocals.wav" if mode == "erase" else "no_vocals.wav")
                    )
                    new[: len(track)] = track[: len(new)]
                out = raw + (new - raw) * mask[:, None]
                w.writeframes((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
        tmp.replace(target)
