"""Read public Douyin share pages and stream their advertised MP4."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

from backend import cancellation


SITES = ("douyin.com", "iesdouyin.com")
MEDIA = SITES + ("snssdk.com", "douyinvod.com", "bytecdn.cn", "byteoversea.com")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_5 like Mac OS X) "
      "AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1")


def matches(url, domains=SITES):
    host = urlsplit(url).hostname or ""
    return any(host == d or host.endswith("." + d) for d in domains)


def video_id(url):
    parsed = urlsplit(url)
    match = re.search(r"/(?:video|note)/([0-9]+)(?:/|$)", parsed.path)
    if match:
        return match[1]
    query = parse_qs(parsed.query)
    for key in ("modal_id", "aweme_id"):
        value = query.get(key, [""])[0]
        if value.isascii() and value.isdigit():
            return value
    return None


def _get(url, domains):
    for _ in range(6):
        cancellation.check_cancelled()
        if not matches(url, domains) or urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("Địa chỉ chuyển hướng ngoài Douyin.")
        response = requests.get(url, headers={"User-Agent": UA}, timeout=(5, 15),
                                allow_redirects=False, stream=True)
        if response.status_code == 200:
            return response
        with response:
            response.raise_for_status()
            if not response.is_redirect:
                raise ValueError("Douyin không trả về nội dung.")
            url = urljoin(url, response.headers["Location"])
    raise ValueError("Douyin chuyển hướng quá nhiều lần.")


def scan(url):
    if not matches(url):
        return None
    try:
        if urlsplit(url).hostname == "v.douyin.com":
            with _get(url, SITES) as page:
                url = page.url
        vid = video_id(url)
        if not vid:
            return None
        with _get(f"https://www.iesdouyin.com/share/video/{vid}/", SITES) as page:
            html = page.content.decode("utf-8")
        marker = re.search(r"window\._ROUTER_DATA\s*=\s*", html)
        if not marker:
            return None
        data, _ = json.JSONDecoder().raw_decode(html, marker.end())
        for block in data["loaderData"].values():
            if not isinstance(block, dict):
                continue
            for item in block.get("videoInfoRes", {}).get("item_list", []):
                if str(item.get("aweme_id")) != vid or item.get("images"):
                    continue
                video = item["video"]
                stream = next((u for u in video["play_addr"]["url_list"] if matches(u, MEDIA)), None)
                if stream:
                    entry = {
                        "title": item.get("desc") or f"Douyin {vid}",
                        "thumbnail": (video.get("cover", {}).get("url_list") or [""])[0],
                        "duration_sec": round(int(video.get("duration") or 0) / 1000),
                        "url": f"https://www.douyin.com/video/{vid}",
                        "extractor": "Douyin", "playlist_title": "", "selected": True,
                    }
                    return entry, stream
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        return None
    return None


def download(info, output, progress):
    from backend.audio_studio import ff
    from backend.studio_clip import verify

    entry, stream = info
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix="_douyin_") as folder:
        raw = Path(folder) / "stream.mp4"
        ready = Path(folder) / "ready.mp4"
        with _get(stream, MEDIA) as response, raw.open("wb") as dest:
            size = int(response.headers.get("Content-Length") or 0)
            last = -1
            for chunk in response.iter_content(256 * 1024):
                cancellation.check_cancelled()
                dest.write(chunk)
                pct = min(90, 6 + dest.tell() * 84 // size) if size else 6
                if progress and pct != last:
                    progress(pct, 100, "Đang tải trực tiếp từ Douyin...")
                    last = pct
            if not dest.tell() or (size and dest.tell() != size):
                raise ValueError("Tệp Douyin chưa tải đủ.")
        cancellation.check_cancelled()
        ff("-protocol_whitelist", "file", "-f", "mov", "-i", raw, "-map", "0:v:0",
           "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", ready)
        verify(ready)
        cancellation.check_cancelled()
        ready.replace(output)
    return {
        "title": entry["title"], "platform": "Douyin", "source_url": entry["url"],
        "bvid": None, "cues": [], "sub_source": "none",
        "metadata": {"title": entry["title"], "description": entry["title"],
                     "thumbnail_url": entry["thumbnail"], "source_url": entry["url"], "tags": []},
    }
