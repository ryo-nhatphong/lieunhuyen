from backend.tab_context import storage_dir
from backend import cancellation, douyin_service
import concurrent.futures
import re
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from backend.bilibili_service import bili_svc, parallel_range_download
from backend.config import FFMPEG_EXE
from backend.hongguo_service import hongguo_svc
from capcut_tts_api.models import SubtitleResult

try:
    import yt_dlp
except ImportError:  # pragma: no cover - installed by Cai_Dat_Tat_Ca.bat / requirements.txt
    yt_dlp = None  # type: ignore


CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _ensure_yt_dlp() -> None:
    if yt_dlp is None:
        raise RuntimeError(
            "Chưa cài đặt thư viện yt-dlp. Hãy chạy 'pip install yt-dlp' hoặc Cai_Dat_Tat_Ca.bat."
        )


def _ensure_ca_bundle() -> None:
    """Point SSL_CERT_FILE to certifi's CA bundle if missing/broken (common on Linux cloud venvs)."""
    try:
        cur = os.environ.get("SSL_CERT_FILE", "").strip()
        if cur and Path(cur).is_file():
            return
        import certifi
        ca = certifi.where()
        if ca and Path(ca).is_file():
            os.environ["SSL_CERT_FILE"] = ca
    except Exception:
        pass


def _is_ssl_cert_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in (
        "certificate_verify_failed",
        "certificate verify failed",
        "unable to get local issuer",
        "ssl:",
        "sslerror",
        "self-signed certificate",
    ))


def normalize_input_url(raw_token: str) -> str:
    """Normalize BV IDs, Hongguo share text/IDs, and raw URLs into full target URLs."""
    token = (raw_token or "").strip()
    if not token:
        return ""
    if hongguo_svc.is_hongguo_input(token):
        return hongguo_svc.extract_canonical_token(token)
    match = re.search(r"https?://[^\s\u3000【】\"'<>]+", token, re.IGNORECASE)
    url = match.group(0).rstrip("。），,；;") if match else token
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if douyin_service.matches(url):
        video_id = douyin_service.video_id(url)
        if video_id:
            return 'https://www.douyin.com/video/'+video_id
        return 'https://'+host+parsed.path+('?'+parsed.query if parsed.query else '')
    if host == "bilibili.com" or host.endswith(".bilibili.com") or not match:
        bv = re.search(r"(?<![A-Za-z0-9])(BV[a-zA-Z0-9]{10})(?![A-Za-z0-9])", parsed.path)
        if bv:
            canonical = f"https://www.bilibili.com/video/{bv.group(1)}"
            page = parse_qs(parsed.query).get("p", ["1"])[0]
            if page.isascii() and page.isdigit() and int(page) > 1:
                canonical += f"?p={int(page)}"
            return canonical
    return url


def parse_input_urls(raw_text: str) -> List[str]:
    """Extract unique non-empty URLs/BV IDs from multi-line text."""
    seen = set()
    urls: List[str] = []
    for raw_line in (raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        norm = normalize_input_url(line)
        if norm and norm not in seen:
            seen.add(norm)
            urls.append(norm)
    return urls


def _auto_tune_platform_speed(url: str) -> Dict[str, Any]:
    """Automatically select optimal threads & chunk size per platform."""
    u = (url or "").lower()
    if "bilibili.com" in u or "b23.tv" in u:
        return {"threads": 16, "chunk_size": 4 * 1024 * 1024, "label": "Bilibili"}
    if "youtube.com" in u or "youtu.be" in u:
        return {"threads": 16, "chunk_size": 4 * 1024 * 1024, "label": "YouTube"}
    if "douyin.com" in u or "tiktok.com" in u:
        return {"threads": 16, "chunk_size": 2 * 1024 * 1024, "label": "Douyin/TikTok"}
    if hongguo_svc.is_hongguo_input(u):
        return {"threads": 8, "chunk_size": 2 * 1024 * 1024, "label": "Hongguo"}
    return {"threads": 16, "chunk_size": 4 * 1024 * 1024, "label": "Web"}


def _clean_vtt_text(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", "", raw or "")
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    return " ".join(lines).strip()


def _ts_to_ms(ts_str: str) -> int:
    clean = ts_str.strip().replace(",", ".")
    parts = clean.split(":")
    if len(parts) == 2:
        m, s = float(parts[0]), float(parts[1])
        return int(round((m * 60 + s) * 1000))
    if len(parts) == 3:
        h, m, s = float(parts[0]), float(parts[1]), float(parts[2])
        return int(round((h * 3600 + m * 60 + s) * 1000))
    return 0


def _parse_vtt_cues(vtt_path: Path) -> List[Dict[str, Any]]:
    content = vtt_path.read_text(encoding="utf-8-sig", errors="ignore")
    blocks = re.split(r"\r?\n\r?\n+", content)
    raw_cues: List[Dict[str, Any]] = []
    ts_re = re.compile(r"((?:\d+:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*((?:\d+:)?\d{2}:\d{2}[.,]\d{3})")

    for blk in blocks:
        lines = blk.splitlines()
        m = None
        text_start = 0
        for idx, ln in enumerate(lines):
            found = ts_re.search(ln)
            if found:
                m = found
                text_start = idx + 1
                break
        if not m:
            continue
        s_ms = _ts_to_ms(m.group(1))
        e_ms = max(s_ms + 300, _ts_to_ms(m.group(2)))
        txt = _clean_vtt_text("\n".join(lines[text_start:]))
        if not txt:
            continue
        if raw_cues and raw_cues[-1]["source_text"] == txt and s_ms - raw_cues[-1]["end_ms"] <= 400:
            raw_cues[-1]["end_ms"] = max(raw_cues[-1]["end_ms"], e_ms)
            continue
        raw_cues.append({"start_ms": s_ms, "end_ms": e_ms, "source_text": txt})

    cues: List[Dict[str, Any]] = []
    for idx, rc in enumerate(raw_cues, 1):
        cues.append(
            {
                "id": f"cue-{idx:04d}",
                "index": idx,
                "start_ms": rc["start_ms"],
                "end_ms": rc["end_ms"],
                "source_text": rc["source_text"],
                "translated_text": "",
                "speaker": "",
                "voice_type": "BV074_streaming",
                "tts_file": None,
                "tts_audio_url": None,
                "tts_duration_ms": 0,
                "tts_speed": 1.0,
                "volume": 1.0,
            }
        )
    return cues


def _parse_subtitle_file_to_cues(sub_path: Path, lang_hint: str = "") -> List[Dict[str, Any]]:
    ext = sub_path.suffix.lower()
    is_vi = "vi" in lang_hint.lower() or ".vi." in sub_path.name.lower()
    cues: List[Dict[str, Any]] = []

    if ext == ".srt":
        sub_res = SubtitleResult.from_srt(sub_path)
        for idx, u in enumerate(sub_res.utterances, 1):
            txt = (u.text or "").strip()
            if not txt:
                continue
            cues.append(
                {
                    "id": f"cue-{idx:04d}",
                    "index": idx,
                    "start_ms": int(u.start_time),
                    "end_ms": max(int(u.start_time) + 300, int(u.end_time)),
                    "source_text": "" if is_vi else txt,
                    "translated_text": txt if is_vi else "",
                    "speaker": "",
                    "voice_type": "BV074_streaming",
                    "tts_file": None,
                    "tts_audio_url": None,
                    "tts_duration_ms": 0,
                    "tts_speed": 1.0,
                    "volume": 1.0,
                }
            )
        return cues

    if ext == ".vtt":
        parsed = _parse_vtt_cues(sub_path)
        if is_vi:
            for c in parsed:
                c["translated_text"] = c["source_text"]
                c["source_text"] = ""
        return parsed

    return []


def _format_selector_for_quality(quality: str) -> str:
    q = (quality or "1080").strip().lower()
    if q in ("best", "2160", "4k"):
        cap = 2160
    elif q in ("1080", "80", "hd"):
        cap = 1080
    elif q in ("720", "64"):
        cap = 720
    elif q in ("480", "32"):
        cap = 480
    elif q in ("360", "16"):
        cap = 360
    else:
        cap = 1080
    if cap >= 1080:
        return (
            f"best[height>=1080][height<={cap}][vcodec!=none][acodec!=none][ext=mp4]/"
            f"bestvideo[height<={cap}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={cap}]+bestaudio/"
            f"best[height<={cap}][vcodec!=none][acodec!=none][ext=mp4]/"
            f"best[height<={cap}][vcodec!=none][acodec!=none]/"
            f"best[height<={cap}]/best"
        )
    return (
        f"best[height<={cap}][vcodec!=none][acodec!=none][ext=mp4]/"
        f"best[height<={cap}][vcodec!=none][acodec!=none]/"
        f"best[vcodec!=none][acodec!=none][ext=mp4]/"
        f"best[vcodec!=none][acodec!=none]/"
        f"best[height<={cap}][ext=mp4]/"
        f"best[height<={cap}]/"
        f"bestvideo[height<={cap}][fps<=30][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={cap}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={cap}]+bestaudio/best"
    )


class MediaDownloaderService:
    """
    Unified high-speed multi-platform downloader powered by yt-dlp + FFmpeg + pooled HTTP Range.
    Automatically optimizes thread concurrency & chunk size per platform.
    """

    def probe_urls(
        self,
        raw_input: str,
        max_playlist_items: int = 200,
    ) -> Dict[str, Any]:
        urls = parse_input_urls(raw_input)
        if not urls:
            raise ValueError("Vui lòng nhập ít nhất 1 đường link Video hoặc Playlist.")

        entries: List[Dict[str, Any]] = []
        non_hg_urls: List[str] = []
        seen_douyin = set()
        for root_url in urls:
            if douyin_service.matches(root_url):
                result = douyin_service.scan(root_url)
                if result is None:
                    non_hg_urls.append(root_url)
                    continue
                entry, _ = result
                if entry["url"] not in seen_douyin:
                    entries.append(entry)
                    seen_douyin.add(entry["url"])
            elif hongguo_svc.is_hongguo_input(root_url):
                hg_items = hongguo_svc.probe_series(root_url, max_items=max_playlist_items)
                entries.extend(hg_items)
            elif bili_svc.is_space_list_url(root_url):
                entries.extend(bili_svc.probe_space_list(root_url, max_items=max_playlist_items))
            else:
                non_hg_urls.append(root_url)

        if non_hg_urls:
            _ensure_yt_dlp()
            _ensure_ca_bundle()
            ydl_opts: Dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": "in_playlist",
                "playlistend": max_playlist_items,
                "socket_timeout": 35,
                "http_headers": {"User-Agent": CHROME_UA},
            }

            cookie_file = storage_dir(Path(__file__).resolve().parent.parent / "data/cookies") / "downloader.txt"
            if cookie_file.exists():
                ydl_opts["cookiefile"] = str(cookie_file)

            def _extract_probe(opts: Dict[str, Any]) -> List[Dict[str, Any]]:
                out_entries: List[Dict[str, Any]] = []
                with yt_dlp.YoutubeDL(opts) as ydl:
                    for root_url in non_hg_urls:
                        info = ydl.extract_info(root_url, download=False)
                        if not info:
                            continue
                        if "entries" in info and info["entries"]:
                            pl_title = info.get("title") or "Playlist"
                            for item in info["entries"]:
                                if not item:
                                    continue
                                item_url = item.get("webpage_url") or item.get("url") or ""
                                if not item_url:
                                    continue
                                if not item_url.startswith("http") and info.get("extractor_key") == "YoutubeTab":
                                    item_url = f"https://www.youtube.com/watch?v={item_url}"
                                out_entries.append(
                                    {
                                        "title": item.get("title") or item_url,
                                        "thumbnail": item.get("thumbnail") or "",
                                        "url": item_url,
                                        "duration_sec": int(item.get("duration") or 0),
                                        "extractor": item.get("extractor_key") or info.get("extractor_key") or "Web",
                                        "playlist_title": pl_title,
                                        "selected": True,
                                    }
                                )
                        else:
                            out_entries.append(
                                {
                                    "title": info.get("title") or root_url,
                                    "thumbnail": info.get("thumbnail") or "",
                                    "url": info.get("webpage_url") or root_url,
                                    "duration_sec": int(info.get("duration") or 0),
                                    "extractor": info.get("extractor_key") or "Web",
                                    "playlist_title": "",
                                    "selected": True,
                                }
                            )
                return out_entries

            try:
                entries.extend(_extract_probe(ydl_opts))
            except Exception as exc:
                if not _is_ssl_cert_error(exc):
                    raise
                retry_opts = dict(ydl_opts)
                retry_opts["nocheckcertificate"] = True
                entries.extend(_extract_probe(retry_opts))

        return {"items": entries, "total": len(entries)}

    def download_media(
        self,
        raw_url: str,
        output_mp4: Path,
        quality: str = "1080",
        fetch_subs: bool = False,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Any]:
        target_url = normalize_input_url(raw_url)
        if not target_url:
            raise ValueError("Đường link tải video không hợp lệ.")

        tuned = _auto_tune_platform_speed(target_url)
        fast_threads = int(tuned["threads"])
        chunk_size = int(tuned["chunk_size"])

        # Fast path 1: Hongguo Short Drama (红果免费短剧) HD + native CENC-AES-CTR decryption
        if hongguo_svc.is_hongguo_input(target_url):
            return hongguo_svc.download_episode(
                raw_url=target_url,
                output_mp4=output_mp4,
                quality=quality,
                progress_callback=progress_callback,
            )

        # Fast path 2: Bilibili single combined MP4 (video + audio muxed together, no splitting) via 16-thread HTTP Range
        is_bili = "bilibili.com/video/" in target_url or "b23.tv/" in target_url
        if is_bili:
            q_str = (quality or "1080").strip().lower()
            if q_str in ("16", "360"):
                qn = 16
            elif q_str in ("32", "480"):
                qn = 32
            elif q_str in ("64", "720"):
                qn = 64
            else:
                qn = 80
            try:
                bili_res = bili_svc.download_bilibili_video(
                    raw_input=target_url,
                    output_mp4=output_mp4,
                    qn=qn,
                    page=int(parse_qs(urlsplit(target_url).query).get("p", ["1"])[0]),
                    progress_callback=progress_callback,
                )
                cues = (bili_res.get("cc_cues") or []) if fetch_subs else []
                return {
                    "title": bili_res["title"],
                    "metadata": bili_res.get("metadata"),
                    "platform": "Bilibili",
                    "source_url": target_url,
                    "bvid": bili_res.get("bvid"),
                    "cues": cues,
                    "sub_source": "bilibili_cc" if cues else "none",
                }
            except Exception as exc:
                print(f"[MediaDownloader] Bilibili combined MP4 fallback: {exc}")

        # Keep yt-dlp's subtitle extraction and lower resolution selectors.
        if (douyin_service.matches(target_url) and not fetch_subs
                and (quality or "1080").lower() in ("1080", "80", "hd", "best", "2160", "4k")):
            info = douyin_service.scan(target_url)
            if info:
                try:
                    return douyin_service.download(info, output_mp4, progress_callback)
                except cancellation.TaskCancelled:
                    raise
                except (requests.RequestException, ValueError, subprocess.SubprocessError):
                    if progress_callback:
                        progress_callback(5, 100, "Đang thử tải Douyin bằng yt-dlp...")

        _ensure_yt_dlp()
        _ensure_ca_bundle()
        work_dir = output_mp4.parent
        temp_prefix = work_dir / "_dl_media"
        fmt_selector = _format_selector_for_quality(quality)

        if progress_callback:
            progress_callback(6, 100, f"🔍 Đang tối ưu luồng tải ({tuned['label']})...")

        def _hook(d: Dict[str, Any]) -> None:
            if not progress_callback:
                return
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                spd = d.get("speed") or 0
                spd_mb = f" · {spd / (1024 * 1024):.1f} MB/s" if spd else ""
                if total > 0:
                    pct = 10 + int((done / total) * 75)
                    mb_d = done / (1024 * 1024)
                    mb_t = total / (1024 * 1024)
                    progress_callback(
                        min(86, pct),
                        100,
                        f"⚡ Đang tải tốc độ cao: {mb_d:.1f} / {mb_t:.1f} MB{spd_mb}",
                    )
                else:
                    frag_idx = d.get("fragment_index") or 0
                    frag_cnt = d.get("fragment_count") or 0
                    if frag_cnt:
                        pct = 10 + int((frag_idx / frag_cnt) * 75)
                        progress_callback(
                            min(86, pct),
                            100,
                            f"⚡ Đang tải mảnh {frag_idx}/{frag_cnt}{spd_mb}",
                        )
            elif status == "finished":
                progress_callback(88, 100, "🔧 Đang đóng gói Video + Audio bằng FFmpeg...")

        http_headers: Dict[str, str] = {"User-Agent": CHROME_UA}
        if is_bili:
            bili_cookie = bili_svc._load_user_cookie_header()
            if bili_cookie:
                http_headers["Cookie"] = bili_cookie
            http_headers["Referer"] = "https://www.bilibili.com/"

        ydl_opts: Dict[str, Any] = {
            "format": fmt_selector,
            "outtmpl": f"{temp_prefix}.%(ext)s",
            "merge_output_format": "mp4",
            "ffmpeg_location": FFMPEG_EXE,
            "concurrent_fragment_downloads": fast_threads,
            "http_chunk_size": chunk_size,
            "throttledratelimit": 102400,
            "retries": 6,
            "fragment_retries": 6,
            "socket_timeout": 35,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "http_headers": http_headers,
            "progress_hooks": [_hook],
        }

        if fetch_subs:
            ydl_opts.update(
                {
                    "writesubtitles": True,
                    "writeautomaticsub": True,
                    "subtitleslangs": ["zh-Hans", "zh-CN", "zh", "zh-TW", "vi", "en"],
                    "subtitlesformat": "srt/vtt/best",
                }
            )

        info: Optional[Dict[str, Any]] = None
        turbo_done = False

        cookie_file = storage_dir(Path(__file__).resolve().parent.parent / "data/cookies") / "downloader.txt"
        if cookie_file.exists():
            ydl_opts["cookiefile"] = str(cookie_file)

        def _run_ytdlp_download(opts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            nonlocal turbo_done
            turbo_done = False
            with yt_dlp.YoutubeDL(opts) as ydl:
                extracted = ydl.extract_info(target_url, download=False)
                if not extracted:
                    raise RuntimeError("Không trích xuất được thông tin video từ URL.")

                req_streams = list(
                    extracted.get("requested_formats")
                    or extracted.get("requested_downloads")
                    or ([extracted] if extracted.get("url") else [])
                )
                can_turbo_range = bool(req_streams) and all(
                    s.get("url")
                    and str(s.get("protocol", "")).lower() in ("http", "https")
                    and not s.get("fragments")
                    for s in req_streams
                )

                if can_turbo_range:
                    extractor_lbl = str(extracted.get("extractor_key") or tuned["label"])
                    stream_files: List[Path] = []
                    try:
                        def _dl_stream(idx_s: Tuple[int, Dict[str, Any]]) -> Path:
                            idx, s = idx_s
                            ext = str(s.get("ext") or "mp4").lstrip(".")
                            out_part = work_dir / f"_dl_stream_{idx}.{ext}"
                            s_headers = dict(opts["http_headers"])
                            s_headers.update(extracted.get("http_headers") or {})
                            s_headers.update(s.get("http_headers") or {})
                            workers_here = fast_threads if idx == 0 else 8
                            parallel_range_download(
                                url=str(s["url"]),
                                headers=s_headers,
                                output_path=out_part,
                                progress_callback=progress_callback if idx == 0 else None,
                                max_workers=workers_here,
                                part_size=chunk_size,
                                label=extractor_lbl,
                                cookiejar=getattr(ydl, "cookiejar", None),
                            )
                            return out_part

                        with concurrent.futures.ThreadPoolExecutor(max_workers=min(2, len(req_streams))) as sp:
                            stream_files = list(sp.map(_dl_stream, enumerate(req_streams)))

                        if fetch_subs and extracted.get("requested_subtitles"):
                            sub_sess = requests.Session()
                            sub_sess.headers.update(opts["http_headers"])
                            for lang_key, sub_meta in (extracted.get("requested_subtitles") or {}).items():
                                sub_url = sub_meta.get("url") if isinstance(sub_meta, dict) else None
                                sub_ext = (sub_meta.get("ext") or "vtt") if isinstance(sub_meta, dict) else "vtt"
                                if not sub_url:
                                    continue
                                try:
                                    sr = sub_sess.get(sub_url, timeout=15)
                                    if sr.ok and sr.content:
                                        (work_dir / f"_dl_media.{lang_key}.{sub_ext}").write_bytes(sr.content)
                                except Exception:
                                    pass

                        if progress_callback:
                            progress_callback(89, 100, "🔧 Đang đóng gói luồng Video + Audio gốc bằng FFmpeg...")

                        merged_tmp = work_dir / "_dl_media.mp4"
                        if len(stream_files) == 1 and stream_files[0].suffix.lower() == ".mp4":
                            shutil.move(str(stream_files[0]), str(merged_tmp))
                            turbo_done = True
                        elif stream_files:
                            mux_cmd = [FFMPEG_EXE, "-y"]
                            for sf in stream_files:
                                mux_cmd.extend(["-i", str(sf)])
                            mux_cmd.extend(["-c", "copy", "-movflags", "+faststart", str(merged_tmp)])
                            mux_res = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=600)
                            if mux_res.returncode == 0 and merged_tmp.exists():
                                turbo_done = True
                            for sf in stream_files:
                                sf.unlink(missing_ok=True)
                    except Exception as exc:
                        print(f"[MediaDownloader] Turbo Range fallback: {exc}")
                        for sf in work_dir.glob("_dl_stream_*"):
                            sf.unlink(missing_ok=True)
                        turbo_done = False

                if not turbo_done:
                    extracted = ydl.extract_info(target_url, download=True)
                return extracted

        try:
            info = _run_ytdlp_download(ydl_opts)
        except Exception as exc:
            if not _is_ssl_cert_error(exc):
                raise
            print(f"[MediaDownloader] yt-dlp SSL cert error, retrying with nocheckcertificate: {exc}")
            retry_opts = dict(ydl_opts)
            retry_opts["nocheckcertificate"] = True
            info = _run_ytdlp_download(retry_opts)

        if not info:
            raise RuntimeError("Không trích xuất được thông tin video từ URL.")

        title = str(info.get("title") or output_mp4.stem)
        extractor = str(info.get("extractor_key") or "Web")

        downloaded_video: Optional[Path] = None
        for candidate in work_dir.glob("_dl_media.*"):
            if candidate.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov", ".flv"):
                downloaded_video = candidate
                break

        if not downloaded_video or not downloaded_video.exists():
            raise RuntimeError("Tải xong nhưng không tìm thấy file video đầu ra.")

        if downloaded_video.suffix.lower() == ".mp4":
            shutil.move(str(downloaded_video), str(output_mp4))
        else:
            proc = subprocess.run(
                [FFMPEG_EXE, "-y", "-i", str(downloaded_video), "-c", "copy", str(output_mp4)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode != 0 or not output_mp4.exists():
                subprocess.run(
                    [FFMPEG_EXE, "-y", "-i", str(downloaded_video), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", str(output_mp4)],
                    check=True,
                    capture_output=True,
                    timeout=900,
                )
            downloaded_video.unlink(missing_ok=True)

        if douyin_service.matches(target_url):
            from backend.studio_clip import verify
            from backend.ffmpeg_utils import ff
            remux=output_mp4.with_suffix('.remux.mp4')
            try:
                ff('-i',output_mp4,'-map','0:v:0','-map','0:a:0','-c','copy','-movflags','+faststart',remux)
                verify(remux)
                remux.replace(output_mp4)
            finally:
                remux.unlink(missing_ok=True)
        cues: List[Dict[str, Any]] = []
        sub_source = "none"
        sub_files = sorted(
            [p for p in work_dir.glob("_dl_media*.srt")] + [p for p in work_dir.glob("_dl_media*.vtt")]
        )
        if fetch_subs and sub_files:
            sub_files.sort(
                key=lambda p: (
                    0 if "zh" in p.name.lower() else (1 if ".vi." in p.name.lower() else 2),
                    0 if p.suffix.lower() == ".srt" else 1,
                )
            )
            for sf in sub_files:
                try:
                    parsed = _parse_subtitle_file_to_cues(sf, sf.name)
                    if parsed and not cues:
                        cues = parsed
                        sub_source = f"ytdlp_{sf.suffix.lstrip('.')}"
                except Exception:
                    pass
                finally:
                    sf.unlink(missing_ok=True)
        else:
            for sf in sub_files:
                sf.unlink(missing_ok=True)

        return {
            "title": title,
            "platform": extractor,
            "source_url": target_url,
            "bvid": info.get("id") if "Bili" in extractor else None,
            "metadata": {"title": title, "description": info.get("description", ""), "tags": info.get("tags") or [], "thumbnail_url": info.get("thumbnail", ""), "source_url": target_url},
            "cues": cues,
            "sub_source": sub_source,
        }


downloader_svc = MediaDownloaderService()
