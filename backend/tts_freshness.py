"""Compare audio provenance without storing duplicate subtitle or provider credentials."""
import hashlib
import json
import re
from pathlib import Path

from backend.capcut_service import sanitize_vietnamese_tts_text

TEXT_RULES_VERSION = 1  # Increase when normalization or TTS treatment changes.


def spoken(text):
    return sanitize_vietnamese_tts_text(re.sub(r"\s+", " ", (text or "").strip()))


def cue_text(cue):
    return (cue.get("translated_text") or "").strip() or (cue.get("source_text") or "").strip()


def content_key(text, voice):
    data = json.dumps([TEXT_RULES_VERSION, spoken(text), voice, "capcut+trim"], ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def timing_key(cue, next_start, auto_fit):
    return [cue.get("start_ms"), cue.get("end_ms"), next_start, bool(auto_fit)]


def audio_present(folder, rel):
    if not rel:
        return False
    try:
        path = (folder / rel).resolve()
        return path.is_relative_to(folder.resolve()) and path.is_file() and path.stat().st_size > 0
    except (OSError, ValueError, RuntimeError):
        return False


def status(cue, folder: Path, text, voice, *, allow_edge=True, timing=None):
    if cue.get("tts_retry"):
        return "failed"
    if not audio_present(folder, cue.get("tts_file")):
        return "missing"
    if (cue.get("voice_type") and cue["voice_type"] != voice) or (
        not allow_edge and "edge" in str(cue.get("tts_engine") or "").lower()
    ) or cue.get("tts_legacy_edited"):
        return "stale"
    key = cue.get("tts_content_key")
    if not key:
        return "unverified"
    if key != content_key(text, voice):
        return "stale"
    if timing is not None and cue.get("tts_timing_key") != timing:
        if timing[-1]:
            return "timing"
        if float(cue.get("tts_baked_speed") or 1.0) != 1.0:
            return "stale"
    return "current"


def next_active_starts(cues):
    times = [None] * len(cues)
    next_start = None
    for i in range(len(cues) - 1, -1, -1):
        times[i] = next_start
        if not cues[i].get("is_merged_duplicate"):
            next_start = cues[i].get("start_ms")
    return times
