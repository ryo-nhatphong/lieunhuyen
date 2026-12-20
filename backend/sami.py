"""Optional SAMI adapter. Endpoint and credentials are operator-owned."""

import os

import requests

from backend import cancellation


def is_configured() -> bool:
    return os.getenv("CW_SAMI_URL", "").startswith("https://") and bool(
        os.getenv("CW_SAMI_TOKEN", "").strip()
    )


def synthesize(text, voice):
    url = os.getenv("CW_SAMI_URL", "")
    key = os.getenv("CW_SAMI_TOKEN")
    if not is_configured():
        raise ValueError("Thiếu cấu hình SAMI")
    cancellation.check_cancelled()
    response = requests.post(
        url,
        json={"text": text, "voice": voice, "format": "mp3", "sample_rate": 24000},
        headers={"Authorization": "Bearer " + key},
        timeout=(5, 45),
        allow_redirects=False,
    )
    if (
        response.status_code != 200
        or not response.content
        or "audio/mpeg" not in response.headers.get("Content-Type", "")
    ):
        raise ValueError("SAMI không trả về MP3")
    return {"speech_url": "sami", "mp3": response.content}
