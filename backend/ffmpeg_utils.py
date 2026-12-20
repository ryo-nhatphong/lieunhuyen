"""Shared FFmpeg subprocess runner with cancellation support."""

from backend import cancellation
from backend.config import FFMPEG_EXE


def ff(*args):
    return cancellation.run(
        [FFMPEG_EXE, "-loglevel", "error", "-y", *map(str, args)],
        capture_output=True,
        check=True,
        timeout=3600,
    )
