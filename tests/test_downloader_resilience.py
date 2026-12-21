from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from backend import bilibili_service as bs
from backend import media_downloader as md


def test_collect_stream_urls_dedupes_base_and_backups():
    item = {
        "baseUrl": "https://cdn-primary.example/v.m4s",
        "base_url": "https://cdn-primary.example/v.m4s",
        "backupUrl": ["https://cdn-backup1.example/v.m4s", "https://cdn-backup2.example/v.m4s"],
        "backup_url": ["https://cdn-backup2.example/v.m4s", "https://cdn-backup3.example/v.m4s"],
    }
    assert bs._collect_stream_urls(item) == [
        "https://cdn-primary.example/v.m4s",
        "https://cdn-backup1.example/v.m4s",
        "https://cdn-backup2.example/v.m4s",
        "https://cdn-backup3.example/v.m4s",
    ]


def test_download_any_url_rotates_on_timeout(tmp_path, monkeypatch):
    svc = bs.BilibiliService()
    tried = []

    def fake_download_fast(url, headers, out, cb, max_workers=16, part_size=4 * 1024 * 1024):
        tried.append(url)
        if "primary" in url:
            raise requests.exceptions.ConnectTimeout("timed out")
        out.write_bytes(b"ok-mp4")

    monkeypatch.setattr(svc, "_download_fast", fake_download_fast)
    target = tmp_path / "video.m4s"
    svc._download_any_url(
        ["https://primary.example/a", "https://backup.example/a"],
        {"User-Agent": svc.UA},
        target,
        None,
    )
    assert tried == ["https://primary.example/a", "https://backup.example/a"]
    assert target.read_bytes() == b"ok-mp4"


def test_is_ssl_cert_error_detection():
    assert md._is_ssl_cert_error(RuntimeError("SSL: CERTIFICATE_VERIFY_FAILED"))
    assert md._is_ssl_cert_error(RuntimeError("unable to get local issuer certificate"))
    assert not md._is_ssl_cert_error(RuntimeError("HTTP 404 Not Found"))


def test_probe_urls_retries_with_nocheckcertificate_on_ssl_error(monkeypatch):
    seen_opts = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            seen_opts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            if not self.opts.get("nocheckcertificate"):
                raise RuntimeError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
            return {"title": "OK Video", "webpage_url": url, "duration": 60, "extractor_key": "BiliBili"}

    monkeypatch.setattr(md, "yt_dlp", MagicMock(YoutubeDL=FakeYDL))
    svc = md.MediaDownloaderService()
    res = svc.probe_urls("https://www.bilibili.com/video/BV1test123456")
    assert res["total"] == 1
    assert res["items"][0]["title"] == "OK Video"
    assert seen_opts[0].get("nocheckcertificate") is None
    assert seen_opts[1].get("nocheckcertificate") is True
