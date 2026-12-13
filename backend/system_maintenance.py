"""
CineWeave Studio — System Maintenance, Temp Cleanup & GPU Status Router.
Keeps backend/main.py lean by encapsulating:
  1. Safe temp/cache inspection & cleanup (`GET /api/system/temp-stats`, `POST /api/system/clear-temp`)
  2. Automatic crash-leftover cleanup on startup (`.part.mp4`, `_tts_job_*`, `.stt_cache`, `_stt_chunk_*`)
  3. Live multi-GPU / driver / hwaccel diagnostics (`GET /api/system/gpu-status`)
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter

from backend.config import DATA_DIR, PROJECTS_DIR

router = APIRouter(prefix="/api/system", tags=["system"])


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _collect_temp_targets(include_caches: bool = True) -> List[Path]:
    """
    Collect ONLY safe temporary/cache paths (never source videos, project JSONs, or finished MP4 exports).
    """
    targets: List[Path] = []
    if PROJECTS_DIR.is_dir():
        for pdir in PROJECTS_DIR.iterdir():
            if not pdir.is_dir():
                continue
            for pat in ("*.part.mp4", "_stt_chunk_*.mp3", "_imported_*.srt", "tts/_tts_job_*", "exports/*.part.mp4", "exports/*/*.part.mp4"):
                targets.extend(pdir.glob(pat))
            stt_cache = pdir / ".stt_cache"
            if stt_cache.exists():
                targets.append(stt_cache)
            if include_caches:
                ch_cache = pdir / "chapter_cache"
                if ch_cache.exists():
                    targets.append(ch_cache)
                proxy_vid = pdir / "preview_proxy.webm"
                if proxy_vid.is_file():
                    targets.append(proxy_vid)
    if include_caches:
        we_cache = DATA_DIR / "webengine_profile" / "cache"
        if we_cache.exists():
            targets.append(we_cache)
    return targets


def cleanup_crash_leftovers() -> Dict[str, Any]:
    """Safely remove orphaned crash/interrupted temp files on startup (keeps chapter_cache & exports)."""
    targets = _collect_temp_targets(include_caches=False)
    removed = 0
    freed = 0
    for p in targets:
        sz = _dir_size_bytes(p)
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
            removed += 1
            freed += sz
        except OSError:
            pass
    return {"removed_items": removed, "freed_bytes": freed}


@router.get("/temp-stats")
def get_temp_stats() -> Dict[str, Any]:
    targets = _collect_temp_targets(include_caches=True)
    total_bytes = sum(_dir_size_bytes(p) for p in targets)
    return {
        "item_count": len(targets),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


@router.post("/clear-temp")
def clear_temp_files() -> Dict[str, Any]:
    targets = _collect_temp_targets(include_caches=True)
    removed = 0
    freed = 0
    for p in targets:
        sz = _dir_size_bytes(p)
        try:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
            removed += 1
            freed += sz
        except OSError:
            pass
    return {
        "ok": True,
        "removed_items": removed,
        "freed_bytes": freed,
        "freed_mb": round(freed / (1024 * 1024), 2),
    }


@router.get("/gpu-status")
def get_gpu_status() -> Dict[str, Any]:
    from backend.render_service import get_gpu_capabilities

    caps = get_gpu_capabilities()
    best = caps["best_encoder"]
    tier = caps["verified_tiers"].get(best, "cpu")
    hwdec = caps["hwaccel_decode"].get(best)
    friendly = {
        "h264_nvenc": "NVIDIA NVENC",
        "h264_qsv": "Intel Quick Sync",
        "h264_amf": "AMD AMF",
        "h264_mf": "Windows Media Foundation",
        "libx264": "CPU (libx264)",
    }.get(best, best)
    return {
        **caps,
        "display_name": friendly,
        "active_tier": tier,
        "active_hwaccel": hwdec,
        "is_gpu": best != "libx264",
    }
