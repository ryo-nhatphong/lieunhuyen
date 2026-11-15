import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import requests


class BilibiliService:
    """
    Fetches Bilibili video metadata, official CC subtitles (if available),
    and downloads the MP4 stream directly into a CineWeave Studio project.
    """

    UA = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )

    def __init__(self) -> None:
        self._cached_buvid: Optional[str] = None

    def get_buvid_cookie(self) -> str:
        if self._cached_buvid:
            return self._cached_buvid
        try:
            resp = requests.get(
                "https://api.bilibili.com/x/frontend/finger/spi",
                headers={"User-Agent": self.UA},
                timeout=8,
            )
            data = resp.json().get("data") or {}
            b3 = data.get("b_3")
            b4 = data.get("b_4", "")
            if b3:
                self._cached_buvid = f"buvid3={b3}; buvid4={b4}; b_nut=1710000000"
                return self._cached_buvid
        except Exception:
            pass
        return "buvid3=003DF2F7-D27B-BB6D-2702-5F6F1EB9BBA845755infoc"

    def extract_bvid(self, raw_input: str) -> str:
        val = (raw_input or "").strip()
        if not val:
            return ""
        if "b23.tv/" in val:
            try:
                r = requests.get(
                    val,
                    headers={"User-Agent": self.UA},
                    allow_redirects=False,
                    timeout=8,
                )
                loc = r.headers.get("Location")
                if loc:
                    val = loc
            except Exception:
                pass
        m = re.search(r"(BV[a-zA-Z0-9]{10})", val)
        return m.group(1) if m else val

    def download_bilibili_video(
        self,
        raw_input: str,
        output_mp4: Path,
        page: int = 1,
        qn: int = 32,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Any]:
        bvid = self.extract_bvid(raw_input)
        if not bvid or not bvid.startswith("BV"):
            raise ValueError(f"Không nhận diện được mã BV hợp lệ từ: {raw_input}")

        if progress_callback:
            progress_callback(8, 100, f"📺 Đang lấy thông tin video Bilibili ({bvid})...")

        cookie = self.get_buvid_cookie()
        referer = f"https://www.bilibili.com/video/{bvid}"
        headers = {
            "User-Agent": self.UA,
            "Referer": referer,
            "Cookie": cookie,
        }

        view_resp = requests.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": bvid},
            headers=headers,
            timeout=12,
        ).json()
        if view_resp.get("code") != 0:
            raise RuntimeError(
                f"Bilibili API báo lỗi ({view_resp.get('code')}): {view_resp.get('message', '')}"
            )

        vdata = view_resp.get("data") or {}
        aid = str(vdata.get("aid", ""))
        cid = str(vdata.get("cid", ""))
        title = vdata.get("title") or bvid
        duration_sec = int(vdata.get("duration") or 60)

        pages = vdata.get("pages") or []
        if page > 1 and page <= len(pages):
            p_obj = pages[page - 1]
            cid = str(p_obj.get("cid", cid))
            duration_sec = int(p_obj.get("duration") or duration_sec)

        # Extract official Bilibili CC subtitles if available
        cc_cues: List[Dict[str, Any]] = []
        try:
            sub_list = (vdata.get("subtitle") or {}).get("list") or []
            if sub_list:
                sub_url = sub_list[0].get("subtitle_url") or ""
                if sub_url.startswith("//"):
                    sub_url = "https:" + sub_url
                if sub_url:
                    sub_json = requests.get(sub_url, headers=headers, timeout=10).json()
                    for idx, item in enumerate(sub_json.get("body") or [], start=1):
                        content = str(item.get("content") or "").strip()
                        if not content:
                            continue
                        s_ms = int(float(item.get("from", 0)) * 1000)
                        e_ms = max(s_ms + 600, int(float(item.get("to", 0)) * 1000))
                        cc_cues.append(
                            {
                                "id": f"cue-{idx:04d}",
                                "index": idx,
                                "start_ms": s_ms,
                                "end_ms": e_ms,
                                "speaker": "Nhân vật",
                                "source_text": content,
                                "translated_text": "",
                                "voice_type": "BV074_streaming",
                                "tts_file": None,
                                "tts_audio_url": None,
                                "tts_duration_ms": None,
                                "tts_speed": 1.0,
                                "volume": 1.0,
                            }
                        )
        except Exception:
            pass

        if progress_callback:
            progress_callback(18, 100, f"🔗 Đang lấy luồng MP4 CDN cho: {title[:40]}...")

        cdn_url = None
        for try_qn in [qn, 32, 16, 64]:
            play_resp = requests.get(
                "https://api.bilibili.com/x/player/playurl",
                params={
                    "avid": aid,
                    "cid": cid,
                    "qn": try_qn,
                    "fnval": 0,
                    "fnver": 0,
                    "fourk": 0,
                },
                headers=headers,
                timeout=12,
            ).json()
            if play_resp.get("code") == 0:
                durls = (play_resp.get("data") or {}).get("durl") or []
                if durls and durls[0].get("url"):
                    cdn_url = durls[0]["url"]
                    break

        if not cdn_url:
            raise RuntimeError("Không lấy được luồng MP4 trực tiếp từ Bilibili playurl API.")

        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(cdn_url, headers=headers, stream=True, timeout=60) as dl:
            dl.raise_for_status()
            total_bytes = int(dl.headers.get("Content-Length") or 0)
            downloaded = 0
            with output_mp4.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=131072):
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total_bytes > 0 and progress_callback:
                        pct = 20 + int((downloaded / total_bytes) * 70)
                        mb_done = downloaded / (1024 * 1024)
                        mb_tot = total_bytes / (1024 * 1024)
                        progress_callback(
                            min(92, pct),
                            100,
                            f"⬇️ Đang tải Bilibili MP4: {mb_done:.1f} / {mb_tot:.1f} MB...",
                        )

        return {
            "bvid": bvid,
            "aid": aid,
            "cid": cid,
            "title": title,
            "duration_sec": duration_sec,
            "cc_cues": cc_cues,
            "video_path": output_mp4,
        }


bili_svc = BilibiliService()
