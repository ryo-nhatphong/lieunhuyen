import concurrent.futures
import re
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import requests
from requests.adapters import HTTPAdapter

from backend.config import DATA_DIR, FFMPEG_EXE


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


def _http_get_retry(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: Tuple[int, int] = (15, 30),
    retries: int = 3,
    allow_redirects: bool = True,
) -> requests.Response:
    last_exc: Optional[Exception] = None
    for attempt in range(max(1, retries)):
        if _is_active_download_cancelled():
            raise InterruptedError("Đã hủy tải video theo yêu cầu.")
        try:
            return requests.get(
                url,
                params=params,
                headers=headers,
                timeout=timeout,
                allow_redirects=allow_redirects,
            )
        except requests.RequestException as exc:
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(1.0 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _collect_stream_urls(item: Dict[str, Any]) -> List[str]:
    urls: List[str] = []
    for k in ("baseUrl", "base_url", "url"):
        val = item.get(k)
        if isinstance(val, str) and val.strip() and val.strip() not in urls:
            urls.append(val.strip())
    for k in ("backupUrl", "backup_url"):
        vals = item.get(k)
        if isinstance(vals, list):
            for val in vals:
                if isinstance(val, str) and val.strip() and val.strip() not in urls:
                    urls.append(val.strip())
    return urls


def probe_range_total(session: requests.Session, url: str) -> Optional[int]:
    try:
        with session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=(15, 25)) as resp:
            if resp.status_code != 206:
                return None
            cr = resp.headers.get("Content-Range", "")
            m = re.search(r"/(\d+)$", cr)
            return int(m.group(1)) if m else None
    except Exception:
        return None


def _is_active_download_cancelled() -> bool:
    """Return True if the current workspace download job has been cancelled by the user."""
    try:
        from backend import workspace_store as store
        ctx = store.DOWNLOAD_CONTEXT.get()
        if ctx and ctx[0]:
            return bool(store.get_task(ctx[0]).get("cancel"))
    except Exception:
        pass
    return False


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
        with sess.get(url, stream=True, timeout=(15, 90)) as dl:
            dl.raise_for_status()
            tot = int(dl.headers.get("Content-Length") or 0)
            done = 0
            with output_path.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=262144):
                    if _is_active_download_cancelled():
                        raise InterruptedError("Đã hủy tải video theo yêu cầu.")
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

    with output_path.open("r+b") as fh:
        def _fetch_part(byte_range: Tuple[int, int]) -> None:
            nonlocal downloaded, last_report
            start, end = byte_range
            cursor = start
            for attempt in range(5):
                if _is_active_download_cancelled():
                    raise InterruptedError("Đã hủy tải video theo yêu cầu.")
                try:
                    with sess.get(url, headers={"Range": f"bytes={cursor}-{end}"}, stream=True, timeout=(15, 45)) as resp:
                        if resp.status_code in (429, 503):
                            raise RuntimeError(f"CDN throttled ({resp.status_code})")
                        if resp.status_code != 206:
                            resp.raise_for_status()
                            raise RuntimeError(f"Expected 206 Partial Content, got {resp.status_code}")
                        for block in resp.iter_content(chunk_size=262144):
                            if _is_active_download_cancelled():
                                raise InterruptedError("Đã hủy tải video theo yêu cầu.")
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
                except InterruptedError:
                    raise
                except Exception as exc:
                    if _is_active_download_cancelled():
                        raise InterruptedError("Đã hủy tải video theo yêu cầu.") from exc
                    if attempt == 4:
                        raise
                    is_throttle = any(code in str(exc) for code in ("429", "503", "403", "throttled"))
                    base_wait = (0.75 if is_throttle else 0.35) * (1.8 ** attempt)
                    jitter = ((hash((start, attempt)) & 0xFF) / 255.0) * 0.35
                    time.sleep(min(5.0, base_wait + jitter))

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_fetch_part, r) for r in ranges]
            try:
                for fut in concurrent.futures.as_completed(futures):
                    fut.result()
            except BaseException:
                for f in futures:
                    f.cancel()
                raise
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

    @staticmethod
    def parse_space_list_url(url: str) -> Optional[Dict[str, str]]:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        if host not in {"space.bilibili.com", "www.bilibili.com", "bilibili.com"}:
            return None
        path = re.sub(r"^/[a-z]{2}(?:-[A-Za-z]{2,4})?(?=/)", "", parsed.path).rstrip("/")
        query = parse_qs(parsed.query)
        kind = query.get("type", [""])[0]
        kind = kind if kind in {"season", "series"} else ""
        if host == "space.bilibili.com":
            match = re.fullmatch(r"/(\d+)/(lists(?:/\d+)?|channel/(?:collectiondetail|seriesdetail))", path)
            if not match:
                return None
            mid, suffix = match.groups()
            sid = suffix.split("/")[1] if suffix.startswith("lists/") else query.get("sid", [""])[0]
            if suffix == "channel/collectiondetail":
                kind = "season"
            elif suffix == "channel/seriesdetail":
                kind = "series"
        else:
            match = re.fullmatch(r"/list/(\d+)", path)
            if not match:
                return None
            mid, sid = match.group(1), query.get("sid", [""])[0]
        if not re.fullmatch(r"[0-9]+", sid) or int(sid) <= 0 or int(mid) <= 0:
            return None
        return {"mid": mid, "sid": sid, "kind": kind}

    def is_space_list_url(self, url: str) -> bool:
        return self.parse_space_list_url(url) is not None

    def probe_space_list(self, url: str, max_items: int = 200) -> List[Dict[str, Any]]:
        spec = self.parse_space_list_url(url)
        if not spec:
            raise ValueError("Link danh sách Bilibili không hợp lệ.")
        limit = max(0, min(200, int(max_items)))
        if not limit:
            return []
        cookie = "; ".join(filter(None, [self._load_user_cookie_header(), self.get_buvid_cookie()]))
        headers = {"User-Agent": self.UA, "Referer": f"https://space.bilibili.com/{spec['mid']}", "Cookie": cookie}
        kinds = [spec["kind"]] if spec["kind"] else ["season", "series"]
        for kind in kinds:
            entries, seen = [], set()
            title = f"Bilibili {kind} {spec['sid']}"
            # Bound pagination even if an upstream response repeats or contains invalid IDs.
            for page in range(1, 201):
                if kind == "season":
                    endpoint = "x/polymer/web-space/seasons_archives_list"
                    params = {"mid": spec["mid"], "season_id": spec["sid"], "page_num": page, "page_size": 30}
                else:
                    endpoint = "x/series/archives"
                    params = {"mid": spec["mid"], "series_id": spec["sid"], "pn": page, "ps": 30, "sort": "asc"}
                response = requests.get(f"https://api.bilibili.com/{endpoint}", params=params, headers=headers, timeout=25)
                response.raise_for_status()
                result = response.json()
                code = result.get("code")
                if code != 0:
                    # Only a missing/invalid season can justify probing the series endpoint.
                    if page == 1 and not spec["kind"] and kind == "season" and code in {-400, -404, 10004}:
                        break
                    raise RuntimeError(f"Bilibili {kind}: API code {code} (page {page})")
                data = result.get("data") or {}
                rows = data.get("archives") or []
                title = (data.get("meta") or {}).get("name") or title
                if not rows:
                    if entries or kind == kinds[-1]:
                        return entries
                    break
                before = len(entries)
                for row in rows:
                    bvid = row.get("bvid", "")
                    if not re.fullmatch(r"BV[A-Za-z0-9]{10}", bvid) or bvid in seen:
                        continue
                    seen.add(bvid)
                    entries.append({"title": row.get("title") or bvid,
                                    "url": f"https://www.bilibili.com/video/{bvid}",
                                    "duration_sec": int(row.get("duration") or 0), "extractor": "Bilibili",
                                    "playlist_title": title, "selected": True})
                    if len(entries) >= limit:
                        return entries
                total = (data.get("page") or {}).get("total")
                if total is not None and page * 30 >= int(total):
                    return entries
                if len(rows) < 30:
                    return entries
                if len(entries) == before:
                    raise RuntimeError("Bilibili trả trang lặp; không thể đọc đầy đủ danh sách.")
            else:
                raise RuntimeError("Danh sách Bilibili vượt giới hạn phân trang.")
        return []

    def extract_bvid(self, raw_input: str) -> str:
        val = (raw_input or "").strip()
        if not val:
            return ""
        if "b23.tv/" in val:
            try:
                r = _http_get_retry(
                    val,
                    headers={"User-Agent": self.UA},
                    allow_redirects=False,
                    timeout=(15, 25),
                    retries=3,
                )
                loc = r.headers.get("Location")
                if loc:
                    val = loc
            except Exception:
                pass
        m = re.search(r"(BV[a-zA-Z0-9]{10})", val)
        return m.group(1) if m else val

    def _load_user_cookie_header(self) -> str:
        """Read optional user Bilibili cookie (Netscape cookies.txt or raw SESSDATA=...) from data/cookies/."""
        from backend.tab_context import storage_dir
        cookie_dir = storage_dir(DATA_DIR / "cookies")
        candidates = [
            cookie_dir / "bilibili.txt",
            cookie_dir / "bilibili_cookies.txt",
            cookie_dir / "cookies.txt",
        ]
        for p in candidates:
            if not p.exists() or not p.is_file():
                continue
            try:
                from backend.key_vault import read_local_secret
                raw = read_local_secret(p).strip()
                if not raw:
                    continue
                pairs: List[str] = []
                for line in raw.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "\t" in line:
                        parts = line.split("\t")
                        if len(parts) >= 7 and "bilibili" in parts[0].lower():
                            pairs.append(f"{parts[5]}={parts[6]}")
                    elif "=" in line:
                        pairs.append(line)
                if pairs:
                    return "; ".join(pairs)
            except Exception:
                continue
        return ""

    def _try_download_dash_1080p(
        self,
        aid: str,
        cid: str,
        qn: int,
        headers: Dict[str, str],
        output_mp4: Path,
        progress_callback: Optional[Callable[[int, int, str], None]],
    ) -> Optional[Dict[str, Any]]:
        """Attempt Bilibili DASH (fnval=16) download to unlock true 1080p+ (qn>=80) and mux losslessly."""
        play_resp = _http_get_retry(
            "https://api.bilibili.com/x/player/playurl",
            params={
                "avid": aid,
                "cid": cid,
                "qn": qn,
                "fnval": 16,
                "fnver": 0,
                "fourk": 1 if qn >= 120 else 0,
            },
            headers=headers,
            timeout=(15, 30),
            retries=3,
        ).json()
        if play_resp.get("code") != 0:
            return None
        dash = (play_resp.get("data") or {}).get("dash") or {}
        videos = dash.get("video") or []
        audios = dash.get("audio") or []
        if not videos or not audios:
            return None

        # Prefer <= requested qn, highest resolution first, H.264 (codecid=7) before HEVC (12)
        eligible = [v for v in videos if int(v.get("id") or 0) <= qn] or videos
        eligible.sort(
            key=lambda v: (
                int(v.get("height") or 0),
                int(v.get("id") or 0),
                1 if int(v.get("codecid") or 0) == 7 else 0,
                int(v.get("bandwidth") or 0),
            ),
            reverse=True,
        )
        best_v = eligible[0]
        v_height = int(best_v.get("height") or 0)
        v_qn = int(best_v.get("id") or 0)
        # Only use DASH path if it actually delivers >= 1080p (or higher than 720p single-file)
        if v_height < 1000 and v_qn < 80:
            return None

        v_urls = _collect_stream_urls(best_v)
        audios_sorted = sorted(audios, key=lambda a: int(a.get("bandwidth") or 0), reverse=True)
        best_a = audios_sorted[0]
        a_urls = _collect_stream_urls(best_a)
        if not v_urls or not a_urls:
            return None

        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        tmp_v = output_mp4.parent / "_v.m4s"
        tmp_a = output_mp4.parent / "_a.m4s"
        try:
            if progress_callback:
                progress_callback(18, 100, f"⚡ Đang tải Bilibili DASH {v_height}p (Video + Audio 16 luồng)...")

            def _v_prog(cur: int, tot: int, desc: str) -> None:
                if progress_callback:
                    pct = 18 + int((cur / max(1, tot)) * 62)
                    progress_callback(min(82, pct), 100, desc)

            # Download DASH video + audio simultaneously, rotating through backupUrl mirrors on timeout
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as dash_pool:
                fut_v = dash_pool.submit(self._download_any_url, v_urls, headers, tmp_v, _v_prog, 16)
                fut_a = dash_pool.submit(self._download_any_url, a_urls, headers, tmp_a, None, 8)
                fut_v.result()
                fut_a.result()

            if progress_callback:
                progress_callback(88, 100, f"🎬 Đang ghép luồng {v_height}p siêu tốc (-c copy)...")
            mux_cmd = [
                FFMPEG_EXE,
                "-y",
                "-i",
                str(tmp_v),
                "-i",
                str(tmp_a),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ]
            res = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=300)
            if res.returncode != 0 or not output_mp4.exists():
                raise RuntimeError(f"FFmpeg mux DASH 1080p thất bại: {(res.stderr or '')[-300:]}")
            return {"height": v_height, "qn": v_qn}
        finally:
            tmp_v.unlink(missing_ok=True)
            tmp_a.unlink(missing_ok=True)

    def download_bilibili_video(
        self,
        raw_input: str,
        output_mp4: Path,
        page: int = 1,
        qn: int = 80,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Any]:
        bvid = self.extract_bvid(raw_input)
        if not bvid or not bvid.startswith("BV"):
            raise ValueError(f"Không nhận diện được mã BV hợp lệ từ: {raw_input}")

        if progress_callback:
            progress_callback(8, 100, f"📺 Đang lấy thông tin video Bilibili ({bvid})...")

        buvid_cookie = self.get_buvid_cookie()
        user_cookie = self._load_user_cookie_header()
        cookie = f"{user_cookie}; {buvid_cookie}".strip("; ") if user_cookie else buvid_cookie
        referer = f"https://www.bilibili.com/video/{bvid}"
        headers = {
            "User-Agent": self.UA,
            "Referer": referer,
            "Cookie": cookie,
        }

        view_resp = _http_get_retry(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": bvid},
            headers=headers,
            timeout=(15, 30),
            retries=3,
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
                    sub_json = _http_get_retry(sub_url, headers=headers, timeout=(10, 20), retries=2).json()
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
            progress_callback(16, 100, f"🔗 Đang lấy luồng CDN ({'1080p DASH' if qn >= 80 else 'MP4'}) cho: {title[:40]}...")

        # 1. If user requested 1080p+ (qn >= 80), try DASH first (only path that delivers true 1080p on Bilibili)
        dash_info = None
        if qn >= 80:
            try:
                dash_info = self._try_download_dash_1080p(
                    aid=aid,
                    cid=cid,
                    qn=qn,
                    headers=headers,
                    output_mp4=output_mp4,
                    progress_callback=progress_callback,
                )
            except OSError:
                # Never silently downgrade to 720p on filesystem/MAX_PATH/disk errors
                raise
            except Exception as dash_err:
                print(f"[BilibiliService] DASH 1080p fallback to single MP4: {dash_err}")
                dash_info = None

        if not dash_info:
            cdn_urls: List[str] = []
            qn_candidates: List[int] = []
            for q_try in (qn, 80, 64, 32, 16):
                if q_try not in qn_candidates:
                    qn_candidates.append(q_try)
            for try_qn in qn_candidates:
                play_resp = _http_get_retry(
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
                    timeout=(15, 30),
                    retries=3,
                ).json()
                if play_resp.get("code") == 0:
                    durls = (play_resp.get("data") or {}).get("durl") or []
                    if durls:
                        cdn_urls = _collect_stream_urls(durls[0])
                        if cdn_urls:
                            break

            if not cdn_urls:
                raise RuntimeError("Không lấy được luồng MP4 trực tiếp từ Bilibili playurl API.")

            output_mp4.parent.mkdir(parents=True, exist_ok=True)
            self._download_any_url(cdn_urls, headers, output_mp4, progress_callback)

        return {
            "bvid": bvid,
            "aid": aid,
            "cid": cid,
            "title": title,
            "metadata": {"title": title, "description": vdata.get("desc", ""), "thumbnail_url": vdata.get("pic", ""), "tags": [], "source_url": f"https://www.bilibili.com/video/{bvid}"},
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
        with requests.get(url, headers=headers, stream=True, timeout=(15, 90)) as dl:
            dl.raise_for_status()
            total_bytes = int(dl.headers.get("Content-Length") or 0)
            downloaded = 0
            with output_mp4.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=131072):
                    if _is_active_download_cancelled():
                        raise InterruptedError("Đã hủy tải video theo yêu cầu.")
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
        except InterruptedError:
            raise
        except Exception:
            self._download_single_stream(url, headers, output_mp4, progress_callback)

    def _download_any_url(
        self,
        urls: List[str],
        headers: Dict[str, str],
        output_mp4: Path,
        progress_callback: Optional[Callable[[int, int, str], None]],
        max_workers: int = 16,
        part_size: int = 4 * 1024 * 1024,
    ) -> None:
        last_exc: Optional[Exception] = None
        for idx, url in enumerate(urls):
            if _is_active_download_cancelled():
                raise InterruptedError("Đã hủy tải video theo yêu cầu.")
            try:
                self._download_fast(url, headers, output_mp4, progress_callback, max_workers=max_workers, part_size=part_size)
                return
            except InterruptedError:
                raise
            except Exception as exc:
                last_exc = exc
                print(f"[BilibiliService] CDN mirror {idx + 1}/{len(urls)} failed: {exc}")
                output_mp4.unlink(missing_ok=True)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Không có URL CDN hợp lệ để tải Bilibili.")


bili_svc = BilibiliService()
