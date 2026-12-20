"""CapCut SAMI direct client and optional operator-owned Bearer proxy."""

import base64
import hashlib
import hmac
import itertools
import json
import os
import random
import re
import time
import uuid
from urllib.parse import urlencode, urlsplit

import requests
from requests.adapters import HTTPAdapter

from backend import cancellation

HOST_URL = "https://sami-normal-sg.capcutapi.com/internal/api/v1/tts"
APP_ID = os.getenv("CW_SAMI_APP_ID", "7867588538")
_session = requests.Session()
_session.mount("https://", HTTPAdapter(pool_connections=24, pool_maxsize=24))
_cursor = itertools.count()


class SamiError(RuntimeError):
    pass


class SamiRateLimitError(SamiError):
    pass


class SamiAuthError(SamiError):
    pass


class SamiUnsupportedVoiceError(SamiError):
    pass


class SamiTransientError(SamiError):
    pass


def _vault_settings() -> dict:
    try:
        from backend.config import DATA_DIR
        from backend.key_vault import read_local_secret
        from backend import tab_context

        settings_file = DATA_DIR / "settings.json"
        base: dict = {}
        if settings_file.exists():
            loaded = json.loads(read_local_secret(settings_file))
            if isinstance(loaded, dict):
                base.update(loaded)
        return tab_context.settings(base)
    except Exception:
        return {}


def _config():
    if os.getenv("CW_SAMI_DISABLE", "").strip().lower() in {"1", "true", "yes"}:
        return None
    url = os.getenv("CW_SAMI_URL", "").strip()
    token = os.getenv("CW_SAMI_TOKEN", "").strip()
    if url and url != HOST_URL:
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").rstrip(".")
        except ValueError:
            return None
        if (
            parsed.scheme == "https"
            and host
            and not parsed.username
            and token
            and host != "capcutapi.com"
            and not host.endswith(".capcutapi.com")
        ):
            return url, [token], None, None
        return None
    tokens = [
        s.strip() for s in os.getenv("CW_SAMI_TOKENS", "").split(",") if s.strip()
    ]
    if token and token not in tokens:
        tokens.append(token)
    key = os.getenv("CW_SAMI_APP_KEY", "").strip()
    secret = os.getenv("CW_SAMI_SECRET_KEY", "").strip()
    if not (tokens and key and secret):
        saved = _vault_settings()
        if not tokens:
            tokens = [
                str(s).strip()
                for s in (saved.get("sami_tokens") or [])
                if str(s).strip()
            ]
        if not key:
            key = str(saved.get("sami_app_key") or "").strip()
        if not secret:
            secret = str(saved.get("sami_secret_key") or "").strip()
    if tokens and key and secret:
        return HOST_URL, tokens, key, secret
    return None


def is_configured() -> bool:
    return _config() is not None


def _signed_url(token, secret):
    params = dict(
        aid=APP_ID,
        app_id=APP_ID,
        device_id=str(random.randrange(10**18, 10**19)),
        device_platform="win",
        nonce=uuid.uuid4().hex[:16],
        timestamp=str(int(time.time())),
        version_code="14.0.0",
    )
    query = urlencode(sorted(params.items()))
    sig = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    return (
        HOST_URL
        + "?"
        + query
        + "&"
        + urlencode(dict(signature=sig, access_token=token, sign=sig))
    )


def _language(voice):
    prefix = re.split("[-_]", voice.lower(), maxsplit=1)[0]
    return {"zh": "zh-CN", "en": "en-US", "ja": "ja-JP", "ko": "ko-KR"}.get(
        prefix, "vi-VN"
    )


def _error(status, body):
    code = str(body.get("status_code", ""))
    msg = str(
        body.get("status_text") or body.get("message") or body.get("msg") or ""
    ).lower()
    if (
        status in (429, 503)
        or code in {"429", "503", "3100"}
        or re.search(r"rate.?limit|too many|throttl|quota|限流", msg)
    ):
        raise SamiRateLimitError("SAMI giới hạn tần suất")
    if (
        status in (401, 403)
        or code in {"401", "403"}
        or re.search(r"token|unauthor|forbidden|signature|auth|app.?key", msg)
    ):
        raise SamiAuthError("SAMI từ chối xác thực")
    if re.search(r"voice|speaker|音色", msg):
        raise SamiUnsupportedVoiceError("SAMI không hỗ trợ giọng này")
    raise SamiTransientError("SAMI không trả âm thanh hợp lệ")


def synthesize(text, voice, language=None):
    cancellation.check_cancelled()
    cfg = _config()
    if not cfg:
        raise SamiAuthError("Thiếu cấu hình SAMI")
    url, tokens, key, secret = cfg
    token = tokens[next(_cursor) % len(tokens)]
    headers = {}
    if secret:
        url = _signed_url(token, secret)
        payload = dict(
            appkey=key,
            text=text,
            speaker=voice,
            audio_config=dict(
                format="mp3", sample_rate=24000, language=language or _language(voice)
            ),
        )
    else:
        headers["Authorization"] = "Bearer " + token
        payload = dict(text=text, voice=voice, format="mp3", sample_rate=24000)
    try:
        response = _session.post(
            url, json=payload, headers=headers, timeout=(5, 30), allow_redirects=False
        )
    except requests.RequestException:
        # Requests exceptions can contain the signed URL.
        raise SamiTransientError("Không kết nối được SAMI") from None
    cancellation.check_cancelled()
    if (
        not secret
        and response.status_code == 200
        and "audio/mpeg" in response.headers.get("Content-Type", "")
    ):
        audio = response.content
    else:
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if (
            not secret
            or response.status_code != 200
            or str(body.get("status_code")) != "20000000"
        ):
            _error(response.status_code, body)
        try:
            audio = base64.b64decode(body.get("data"), validate=True)
        except (TypeError, ValueError):
            raise SamiTransientError("Dữ liệu SAMI bị hỏng") from None
    if not audio or not audio.startswith(
        (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa")
    ):
        raise SamiTransientError("SAMI không trả về MP3")
    return {"speech_url": "sami", "mp3": audio}
