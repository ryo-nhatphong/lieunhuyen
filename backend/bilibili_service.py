import concurrent.futures
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import requests
from requests.adapters import HTTPAdapter


def _build_pooled_session(
    headers: Dict[str, str],
    pool_size: int = 32,
    cookiejar: Any = None,
) -> requests.Session:
    sess = requests.Session()
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    sess.headers.update(headers)
    if cookiejar is not None:
        try:
            sess.cookies = cookiejar
        except Exception:
            pass
    return sess


def probe_range_total(session: requests.Session, url: str) -> Optional[int]:
    try:
        with session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=12) as resp:
            if resp.status_code != 206:
                return None
            cr = resp.headers.get("Content-Range", "")
            m = re.search(r"/(\d+)$", cr)
            return int(m.group(1)) if m else None
    except Exception:
        return None


def parallel_range_download(
    url: str,
    headers: Dict[str, str],
    output_path: Path,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    max_workers: int = 16,
    part_size: int = 4 * 1024 * 1024,
    label: str = "đa luồng",
    cookiejar: Any = None,
) -> bool:
    """
    Download any direct HTTP/HTTPS file using pooled multi-threaded HTTP Range requests.
    Returns True if downloaded via Range or single-stream, False if Range wasn't supported and caller prefers fallback.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(32, int(max_workers or 16)))
    sess = _build_pooled_session(headers, pool_size=max(32, workers * 2), cookiejar=cookiejar)
    t0 = time.time()

    def _report(done_bytes: int, total_bytes: int) -> None:
        if total_bytes > 0 and progress_callback:
            pct = 15 + int((done_bytes / total_bytes) * 73)
            mb_done = done_bytes / (1024 * 1024)
            mb_tot = total_bytes / (1024 * 1024)
            elapsed = max(0.15, time.time() - t0)
            spd_mb = (done_bytes / (1024 * 1024)) / elapsed
            progress_callback(
                min(90, pct),
                100,
                f"⚡ Tải nhanh ({label} · {workers} luồng): {mb_done:.1f} / {mb_tot:.1f} MB ({spd_mb:.1f} MB/s)",
            )

    total_bytes = probe_range_total(sess, url)
    if not total_bytes or total_bytes < 1024 * 1024:
        # Fallback single pooled stream if small (<1MB) or server ignores Range 206
        with sess.get(url, stream=True, timeout=60) as dl:
            dl.raise_for_status()
            tot = int(dl.headers.get("Content-Length") or 0)
            done = 0
            with output_path.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=262144):
                    if not chunk:
                        continue
                    f.write(chunk)
                    done += len(chunk)
                    if tot:
                        _report(done, tot)
        return True

    ranges: List[Tuple[int, int]] = []
    offset = 0
    while offset < total_bytes:
        end = min(total_bytes - 1, offset + part_size - 1)
        ranges.append((offset, end))
        offset = end + 1

    with output_path.open("wb") as f:
        f.truncate(total_bytes)

    lock = threading.Lock()
    downloaded = 0
    last_report = 0

    def _fetch_part(byte_range: Tuple[int, int]) -> None:
        nonlocal downloaded, last_report
        start, end = byte_range
        cursor = start
        for attempt in range(4):
            try:
                with sess.get(url, headers={"Range": f"bytes={cursor}-{end}"}, stream=True, timeout=30) as resp:
                    if resp.status_code != 206:
                        resp.raise_for_status()
                        raise RuntimeError(f"Expected 206 Partial Content, got {resp.status_code}")
                    with output_path.open("r+b") as fh:
                        for block in resp.iter_content(chunk_size=262144):
                            if not block:
                                continue
                            remain = end - cursor + 1
                            if remain <= 0:
                                break
                            if len(block) > remain:
                                block = block[:remain]
                            with lock:
                                fh.seek(cursor)
                                fh.write(block)
                                cursor += len(block)
                                downloaded += len(block)
                                if downloaded - last_report >= 512 * 1024 or downloaded >= total_bytes:
                                    last_report = downloaded
                                    _report(downloaded, total_bytes)
                if cursor > end:
                    return
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(0.35 * (attempt + 1))

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_fetch_part, r) for r in ranges]
        for fut in concurrent.futures.as_completed(futures):
            fut.result()
    return True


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
        self._download_fast(cdn_url, headers, output_mp4, progress_callback)

        return {
            "bvid": bvid,
            "aid": aid,
            "cid": cid,
            "title": title,
            "duration_sec": duration_sec,
            "cc_cues": cc_cues,
            "video_path": output_mp4,
        }

    def _report_download_progress(
        self,
        downloaded: int,
        total_bytes: int,
        progress_callback: Optional[Callable[[int, int, str], None]],
    ) -> None:
        if total_bytes > 0 and progress_callback:
            pct = 20 + int((downloaded / total_bytes) * 70)
            mb_done = downloaded / (1024 * 1024)
            mb_tot = total_bytes / (1024 * 1024)
            progress_callback(
                min(92, pct),
                100,
                f"⚡ Đang tải Bilibili đa luồng: {mb_done:.1f} / {mb_tot:.1f} MB...",
            )

    def _probe_range_total(self, url: str, headers: Dict[str, str]) -> Optional[int]:
        try:
            probe_headers = {**headers, "Range": "bytes=0-0"}
            with requests.get(url, headers=probe_headers, stream=True, timeout=12) as resp:
                if resp.status_code != 206:
                    return None
                cr = resp.headers.get("Content-Range", "")
                m = re.search(r"/(\d+)$", cr)
                return int(m.group(1)) if m else None
        except Exception:
            return None

    def _download_single_stream(
        self,
        url: str,
        headers: Dict[str, str],
        output_mp4: Path,
        progress_callback: Optional[Callable[[int, int, str], None]],
    ) -> None:
        with requests.get(url, headers=headers, stream=True, timeout=60) as dl:
            dl.raise_for_status()
            total_bytes = int(dl.headers.get("Content-Length") or 0)
            downloaded = 0
            with output_mp4.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=131072):
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)
                    self._report_download_progress(downloaded, total_bytes, progress_callback)

    def _download_fast(
        self,
        url: str,
        headers: Dict[str, str],
        output_mp4: Path,
        progress_callback: Optional[Callable[[int, int, str], None]],
        max_workers: int = 16,
        part_size: int = 4 * 1024 * 1024,
    ) -> None:
        try:
            parallel_range_download(
                url=url,
                headers=headers,
                output_path=output_mp4,
                progress_callback=progress_callback,
                max_workers=max_workers,
                part_size=part_size,
                label="Bilibili",
            )
        except Exception:
            self._download_single_stream(url, headers, output_mp4, progress_callback)


bili_svc = BilibiliService()
