import hashlib
import re
import asyncio
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import imageio_ffmpeg
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.text_normalizer import normalize
from backend.bilibili_service import bili_svc
from backend.capcut_service import CapCutService, get_media_duration_ms, get_video_dimensions
from backend.config import BASE_DIR, DATA_DIR, EXPORT_DIR, PROJECTS_DIR
from backend import tab_context, cancellation, film_names, workspace_store, watch_learn, tts_freshness, project_recovery
from backend.capcut_service import generate_tts_cancellable
PROJECTS_DIR = tab_context.ProjectRoots(PROJECTS_DIR)
from backend.demo_generator import ensure_demo_project
from backend.gemini_service import GeminiService
from backend.hardsub_detector import detect_hardsub_region
from backend.knowledge_sync import knowledge_sync
from backend.key_vault import read_local_secret, save_local_secret
from backend.knowledge_tm import knowledge_tm
from backend.media_downloader import downloader_svc, parse_input_urls
from backend.qt_dictionary import qt_engine
from backend.render_service import export_project_video, FFMPEG_EXE
from backend.hardware_profile import (
    TIER_DEFINITIONS,
    get_active_hardware_profile,
)
from backend.export_preflight import inspect as inspect_export
from capcut_tts_api.models import SubtitleResult, Utterance

app = FastAPI(version="3.4.2", title="CineWeave Studio — Dịch & Lồng Tiếng Phim Trung Quốc", telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False})

app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"http://(127\.0\.0\.1|localhost):[0-9]+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def workspace_local_access(request: Request, call_next):
    settings_request = request.url.path.startswith('/api/settings')
    if settings_request or request.url.path.startswith(('/api/workspace', '/api/tabs')):
        from urllib.parse import urlparse
        host = request.url.hostname
        origin = request.headers.get('origin')
        if host not in ('127.0.0.1', 'localhost', 'testserver') or (origin and urlparse(origin).netloc != request.url.netloc):
            return JSONResponse(status_code=403, content={'detail': 'Chỉ cho phép ứng dụng local cùng nguồn.'})
        if not settings_request and request.method in ('POST', 'PUT', 'DELETE', 'PATCH') and request.headers.get('x-cineweave') != 'workspace':
            return JSONResponse(status_code=403, content={'detail': 'Thiếu xác nhận nguồn yêu cầu.'})
    return await call_next(request)

capcut_svc = CapCutService()
gemini_svc = GeminiService()

SETTINGS_FILE = DATA_DIR / "settings.json"
PROJECT_JOBS = tab_context.JobMap()


_JOB_CANCEL_TOKENS: Dict[tuple, Any] = {}


def _job_token_key(project_id: str) -> tuple:
    return (tab_context.current_id(), project_id)


def _start_job(project_id: str, task_type: str, title: str, total_items: int = 100) -> Any:
    with tab_context.LOCK:
        existing = PROJECT_JOBS.get(project_id)
        if existing and existing.get("active"):
            raise HTTPException(409, "Dự án này đang có tác vụ. Hãy hủy hoặc chờ tác vụ kết thúc.")
        owned_job = {
            "active": True,
            "task_type": task_type,
            "title": title,
            "completed_items": 0,
            "total_items": max(1, total_items),
            "percent": 0.0,
            "detail": title,
            "started_at": time.time(),
            "eta_sec": None,
            "cancel_requested": False,
            "quota_paused": False,
            "quota_reset_seconds": 0,
            "quota_message": "",
        }
        PROJECT_JOBS[project_id] = owned_job

    token = cancellation.CHECK.set(lambda: bool(owned_job.get("cancel_requested")))
    _JOB_CANCEL_TOKENS[_job_token_key(project_id)] = token
    return token


def _update_job(project_id: str, completed: int, total: int, detail: str) -> None:
    with tab_context.LOCK:
        job = PROJECT_JOBS.get(project_id)
        if not job:
            return
        if job.get("cancel_requested"):
            raise cancellation.TaskCancelled("Tác vụ đã được dừng bởi workspace sở hữu")
        tot = max(1, total)
        comp = max(0, min(tot, completed))
        pct = round((comp / tot) * 100.0, 1)
        elapsed = max(0.2, time.time() - job["started_at"])
        eta = int(round((elapsed / max(1, comp)) * (tot - comp))) if comp > 0 and comp < tot else 0
        job.update(
            {
                "completed_items": comp,
                "total_items": tot,
                "percent": pct,
                "detail": detail,
                "eta_sec": eta,
            }
        )


def _finish_job(project_id: str, extra: Optional[Dict[str, Any]] = None, error: Optional[str] = None) -> None:
    with tab_context.LOCK:
        job = PROJECT_JOBS.get(project_id)
        if job:
            job["active"] = False
            job["cancelled"] = bool(job.get("cancel_requested"))
            if job["cancelled"]:
                job["status"] = "cancelled"
                job["detail"] = "Đã hủy tác vụ."
            elif error is not None:
                job["status"] = "failed"
                job["error"] = str(error)
                job["detail"] = f"Lỗi: {error}"
            else:
                job["status"] = "completed"
                if not (extra and extra.get("quota_paused")):
                    job["percent"] = 100.0
                    job["completed_items"] = int(job.get("total_items") or job.get("completed_items") or 1)
                    job["eta_sec"] = 0
                    if not (extra and "detail" in extra):
                        job["detail"] = "✅ Hoàn tất."
            if extra:
                job.update(extra)
    token = _JOB_CANCEL_TOKENS.pop(_job_token_key(project_id), None)
    if token is not None:
        try:
            cancellation.CHECK.reset(token)
        except Exception:
            pass


def _is_job_cancelled(project_id: str) -> bool:
    with tab_context.LOCK:
        job = PROJECT_JOBS.get(project_id)
        return bool(job and job.get("cancel_requested"))


def load_settings() -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "gemini_api_keys": [],
        "default_model": "gemini-3.5-flash",
        "deepseek_api_keys": [],
        "deepseek_base_url": "https://api.deepseek.com/v1",
        "deepseek_model": "deepseek-flash",
    }
    if SETTINGS_FILE.exists():
        try:
            loaded = json.loads(read_local_secret(SETTINGS_FILE))
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception as exc:
            raise HTTPException(500, "Không đọc được cài đặt. Hãy kiểm tra tài khoản Windows.") from exc
    return tab_context.settings(defaults)


def save_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    merged = load_settings()
    merged.update(data)
    if not tab_context.save_settings(merged):
        save_local_secret(SETTINGS_FILE, json.dumps(merged, ensure_ascii=False))
    return merged


_PROJECT_LOCKS_GUARD = threading.Lock()
_PROJECT_LOCKS: Dict[str, threading.RLock] = {}
_PROJECT_SAVE_LOCK = threading.RLock()


from contextlib import contextmanager
try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None

_PROJECT_FILE_LOCK_DEPTH = threading.local()


@contextmanager
def _project_file_lock(project_id: str):
    """Cross-process exclusive advisory file lock per project_id (re-entrant per thread)."""
    depths = getattr(_PROJECT_FILE_LOCK_DEPTH, "counts", None)
    if depths is None:
        depths = {}
        _PROJECT_FILE_LOCK_DEPTH.counts = depths
    cur = depths.get(project_id, 0)
    if cur > 0 or _fcntl is None:
        depths[project_id] = cur + 1
        try:
            yield
        finally:
            depths[project_id] = depths.get(project_id, 1) - 1
            if depths[project_id] <= 0:
                depths.pop(project_id, None)
        return

    proj_dir = PROJECTS_DIR / project_id
    proj_dir.mkdir(parents=True, exist_ok=True)
    lock_path = proj_dir / ".project.lock"
    fh = open(lock_path, "a+")
    try:
        _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX)
        depths[project_id] = 1
        try:
            yield
        finally:
            depths.pop(project_id, None)
            try:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        fh.close()


def _get_project_lock(project_id: str) -> threading.RLock:
    # All tabs use the same canonical project directory.
    with _PROJECT_LOCKS_GUARD:
        lock = _PROJECT_LOCKS.get(project_id)
        if lock is None:
            lock = threading.RLock()
            _PROJECT_LOCKS[project_id] = lock
        return lock


def _safe_resolve_under(base_dir: Path, rel_path: str) -> Path:
    if not rel_path or "\x00" in str(rel_path):
        raise HTTPException(status_code=400, detail="Đường dẫn không hợp lệ")
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / rel_path).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise HTTPException(status_code=403, detail="Đường dẫn nằm ngoài thư mục dự án")
    return candidate


def _invalidate_pacing_plan(proj: Dict[str, Any]) -> None:
    if proj.get("pacing_plan"):
        proj["pacing_plan"] = {"enabled": False, "segments": [], "stale": True}


def load_project(project_id: str) -> Dict[str, Any]:
    with _get_project_lock(project_id), _project_file_lock(project_id):
        proj_file = PROJECTS_DIR / project_id / "project.json"
        if not proj_file.exists():
            if project_id == "demo-cdrama-01":
                return ensure_demo_project()
            raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {project_id}")
        return json.loads(proj_file.read_text(encoding="utf-8"))


def save_project(project_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    tab_context.check_open()
    proj_dir = PROJECTS_DIR / project_id
    proj_dir.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = int(time.time())
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    target = proj_dir / "project.json"
    tmp_target = proj_dir / f"project.json.{uuid.uuid4().hex}.tmp"
    with _get_project_lock(project_id), _project_file_lock(project_id):
        try:
            tmp_target.write_text(payload, encoding="utf-8")
            for attempt in range(4):
                try:
                    os.replace(tmp_target, target)
                    break
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.03)
        finally:
            tmp_target.unlink(missing_ok=True)
    return data


def mutate_project(project_id: str, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    """Read-modify-write project.json atomically under per-project thread + file lock."""
    with _get_project_lock(project_id), _project_file_lock(project_id):
        proj = load_project(project_id)
        mutator(proj)
        return save_project(project_id, proj)


class SettingsPayload(BaseModel):
    gemini_api_keys: List[str] = []
    default_model: str = "gemini-3.5-flash"
    deepseek_api_keys: Optional[List[str]] = None
    deepseek_base_url: Optional[str] = None
    deepseek_model: Optional[str] = None


class VoicePreviewPayload(BaseModel):
    voice_type: str
    text: Optional[str] = None


class CapCutSTTPayload(BaseModel):
    retry_ms: Optional[int] = Field(default=None, ge=0)
    language: str = "zh-CN"
    smart_merge: bool = True
    mode: str = "audio"  # "audio" | "hardsub"
    workers: Optional[int] = Field(default=None, ge=1, le=6)
    resume: bool = True
    fallback_local_whisper: bool = False
    auto_layout: bool = True
    layout_mode: str = "dynamic"  # "dynamic" | "unified"
    roi: Optional[Dict[str, float]] = None


class ExtractCharsPayload(BaseModel):
    api_keys: List[str] = []
    model: str = "gemini-2.5-flash"
    genre: str = "tien_hiep"


class TranslatePayload(BaseModel):
    api_keys: List[str] = []
    model: str = "gemini-3.5-flash"
    deepseek_api_keys: Optional[List[str]] = None
    deepseek_base_url: Optional[str] = None
    deepseek_model: Optional[str] = None
    genre: str = "tien_hiep"
    style_profile: str = ""
    condense_for_dubbing: bool = True
    mode: str = "gemini"
    skip_translated: bool = True
    stop_on_quota_exhausted: bool = True


class KnowledgeSyncPayload(BaseModel):
    token: Optional[str] = None


class KnowledgeSaveCuePayload(BaseModel):
    source_text: str
    translated_text: str
    old_translated_text: str = ""
    style_profile: str = ""
    project_id: Optional[str] = Field(default=None, max_length=128)
    cue_id: Optional[str] = Field(default=None, max_length=128)
    speaker: Optional[str] = Field(default=None, max_length=120)
    listener: Optional[str] = Field(default=None, max_length=120)
    scene_genre: Optional[str] = Field(default=None, max_length=64)


class WatchLearnTerm(BaseModel):
    zh: str = Field(min_length=1, max_length=120)
    vi: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="term", pattern=r"^(term|name|address)$")


class WatchLearnTermsPayload(BaseModel):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    terms: List[WatchLearnTerm] = Field(max_length=200)


class QTLookupPayload(BaseModel):
    query: str


class QTAddNamePayload(BaseModel):
    zh_name: str
    vi_name: str
    project_id: Optional[str] = None
    pronouns: str = "Ta / Ngươi"
    voice_type: str = "BV074_streaming"


class SingleTTSPayload(BaseModel):
    cue_id: str
    text: Optional[str] = None
    voice_type: Optional[str] = None
    auto_speed_fit: bool = True


class BatchTTSPayload(BaseModel):
    narration_mode: str = "single_narrator"
    default_voice: str = "BV074_streaming"
    auto_speed_fit: bool = True
    skip_existing: bool = False
    enable_video_slowdown: bool = True
    base_speed: float = 1.08
    allow_edge_fallback: bool = True
    only_needed: bool = False


class HardwareProfilePayload(BaseModel):
    mode: str = "auto"  # "auto", "low", "mid", "mid_high", "high", "ultra"


class RenderPayload(BaseModel):
    start_sec: Optional[float] = None
    end_sec: Optional[float] = None
    fast_softsub: bool = False
    quality_mode: str = "auto"  # "auto", "original_crf16", "fast_long_film", or "original_stream_copy"
    custom_output_path: Optional[str] = None
    use_gpu: bool = True
    sample: bool = False
    allow_partial_tts: bool = False


# Exported videos live OUTSIDE working copies (temp), each in its own
# "YYYYMMDD_HHMMSS_<name>" folder, so temp can be cleaned safely.
EXPORT_ROOT = EXPORT_DIR
_VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".avi")


def _safe_export_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "")).strip(" .")
    return (cleaned or "cineweave_video")[:80]


def _dated_export_target(proj: Dict[str, Any], custom_output_path: Optional[str], stamp: int) -> Path:
    """<base>/<YYYYMMDD_HHMMSS>_<name>/<name>.mp4 — base = chosen folder (or chosen file's folder) or EXPORT_ROOT."""
    raw = (custom_output_path or "").strip()
    name = _safe_export_name(proj.get("name") or proj.get("id"))
    base = EXPORT_ROOT
    if raw:
        chosen = Path(raw)
        if chosen.suffix.lower() in _VIDEO_EXTS:
            base, name = chosen.parent, _safe_export_name(chosen.stem)
        else:
            base = chosen
    folder = base / f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(stamp))}_{name}"
    n = 2
    while folder.exists():
        folder = folder.with_name(f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(stamp))}_{name}_{n}")
        n += 1
    return folder / f"{name}.mp4"


class SaveDialogPayload(BaseModel):
    default_filename: str = "Phim_Da_Dich_CineWeave.mp4"
    initial_path: Optional[str] = None


NATIVE_SAVE_DIALOG_HANDLER: Optional[Any] = None


class OpenFolderPayload(BaseModel):
    path: str


@app.on_event("startup")
def on_startup() -> None:
    qt_engine.ensure_loaded()
    ensure_demo_project()


def _ignore_connection_reset(loop: asyncio.AbstractEventLoop, context: Dict[str, Any]) -> None:
    # Windows ProactorEventLoop logs a harmless traceback in
    # _ProactorBasePipeTransport._call_connection_lost when a client drops the
    # socket abruptly (WinError 10054). Swallow only that; delegate the rest.
    exc = context.get("exception")
    if isinstance(exc, ConnectionResetError) or getattr(exc, "winerror", None) == 10054:
        return
    loop.default_exception_handler(context)


@app.on_event("startup")
async def install_loop_exception_handler() -> None:
    asyncio.get_running_loop().set_exception_handler(_ignore_connection_reset)


@app.get("/api/health")
def health_check() -> Dict[str, Any]:
    settings = load_settings()
    qt_stats = qt_engine.get_stats()
    tm_stats = knowledge_tm.get_stats()
    tm_entries = int(tm_stats.get("total_entries") or 0)
    hw_prof = get_active_hardware_profile()
    return {
        "ok": True,
        "status": "ok",
        "app": "cineweave",
        "display_name": "CineWeave Studio",
        "version": "3.4.3",
        "capcut_voices_count": len(capcut_svc.get_voice_catalog()),
        "capcut_vi_voices_count": len(capcut_svc.get_voice_catalog(lang="vi-VN")),
        "gemini_configured": bool(settings.get("gemini_api_keys")),
        "qt_dictionary": qt_stats,
        "knowledge_ready": tm_entries > 0,
        "knowledge_entries": tm_entries,
        "hardware_profile": {
            "selected_mode": hw_prof["selected_mode"],
            "recommended_tier": hw_prof["recommended_tier"],
            "effective_tier": hw_prof["effective_tier"],
            "is_override_higher": hw_prof["is_override_higher"],
            "specs": hw_prof["specs"],
        },
    }


@app.get("/api/qt/stats")
def get_qt_stats() -> Dict[str, Any]:
    return qt_engine.get_stats()


@app.get("/api/knowledge/stats")
def get_knowledge_stats() -> Dict[str, Any]:
    return knowledge_tm.get_stats()


@app.post("/api/knowledge/pull")
def pull_knowledge_pack(payload: Optional[KnowledgeSyncPayload] = None) -> Dict[str, Any]:
    token = payload.token if payload else None
    _start_job("global_knowledge", "knowledge_pull", "📥 Đang tải & gộp Kho Tri Thức từ GitHub Releases...", 100)
    try:
        _update_job("global_knowledge", 25, 100, "Đang tải knowledge_pack.zip từ knowledge-latest...")
        res = knowledge_sync.pull_and_merge(token=token)
        _update_job("global_knowledge", 95, 100, "Đã gộp xong Kho Tri Thức vào SQLite local.")
        _finish_job("global_knowledge")
        return res
    except Exception as exc:
        _finish_job("global_knowledge", error=str(exc))
        raise HTTPException(status_code=500, detail=f"Lỗi tải Kho Tri Thức: {exc}") from exc


@app.post("/api/knowledge/sync-push")
def push_knowledge_pack(payload: Optional[KnowledgeSyncPayload] = None) -> Dict[str, Any]:
    token = payload.token if payload else None
    _start_job("global_knowledge", "knowledge_push", "☁️ Đang đồng bộ Kho Tri Thức lên GitHub Releases...", 100)
    try:
        _update_job("global_knowledge", 30, 100, "Đang kéo & gộp bản mới nhất rồi nén knowledge_pack.zip...")
        res = knowledge_sync.sync_push(token=token)
        _update_job("global_knowledge", 95, 100, "Đã tải lên & xác minh knowledge_pack.zip.")
        _finish_job("global_knowledge")
        return res
    except Exception as exc:
        _finish_job("global_knowledge", error=str(exc))
        raise HTTPException(status_code=500, detail=f"Lỗi đồng bộ Kho Tri Thức: {exc}") from exc


@app.post("/api/knowledge/save-cue")
def save_knowledge_cue(payload: KnowledgeSaveCuePayload) -> Dict[str, Any]:
    if payload.project_id:
        project = load_project(payload.project_id)
        current = next((c for c in project.get("cues", []) if c.get("id") == payload.cue_id), None)
        if current is None or watch_learn.compact(current.get("source_text")) != watch_learn.compact(payload.source_text):
            raise HTTPException(409, "Câu nguồn đã thay đổi; lưu dự án rồi duyệt lại câu.")
        cue = dict(current)
        for key in ("speaker", "listener", "scene_genre"):
            value = getattr(payload, key)
            if value is not None:
                cue[key] = value
        scope = film_scope(project)
        rules = _film_review_rules(scope)
        if film_names.conflicts(rules, cue["source_text"], payload.translated_text):
            raise HTTPException(409, "Bản dịch không khớp tên hoặc thuật ngữ đã khóa của bộ phim.")
        stored_profile = project.get("style_profile") or (project.get("auto_context_bible") or {}).get("bucket")
        fallback = watch_learn.genre_id(project.get("genre"), stored_profile)
        if fallback not in watch_learn.GENRES and fallback not in watch_learn.AUTO_GENRES:
            from backend.auto_context_service import detect_context_heuristic
            fallback = detect_context_heuristic(project.get("name") or "", project.get("cues") or [])["bucket"]
        saved = watch_learn.save_approved(knowledge_tm, scope, project.get("genre"), fallback, cue,
                                          payload.translated_text, payload.old_translated_text)
        if not saved:
            raise HTTPException(400, "Chỉ lưu câu Việt không trống và không sót chữ Hán.")
        return {"saved": saved, "stats": knowledge_tm.get_stats()}
    saved = knowledge_tm.save_batch(
        [{"source_text": payload.source_text, "translated_text": payload.translated_text}],
        style_profile=payload.style_profile,
        source_engine="user",
        quality_score=1.2,
    )
    if payload.old_translated_text and payload.old_translated_text.strip() != payload.translated_text.strip():
        knowledge_tm.record_correction(
            payload.style_profile,
            payload.source_text,
            payload.old_translated_text,
            payload.translated_text,
        )
    return {"saved": saved, "stats": knowledge_tm.get_stats()}


class FilmScopeInput(BaseModel):
    scope: str = Field(min_length=1, max_length=160)


class NameInput(BaseModel):
    zh: str = Field(pattern=r'^[\u3400-\u9fff]{2,16}$')
    vi: str = Field(min_length=2, max_length=80)


class NameReviewInput(BaseModel):
    cue_id: str
    previous: str
    text: str = Field(min_length=1, max_length=8000)


def film_scope(project):
    return project.get('name_scope') or project['id']


def _film_review_rules(scope):
    locked = [dict(rule, locked=True) for rule in watch_learn.terms_for_film(knowledge_tm, scope)]
    return watch_learn.effective_rules(locked, knowledge_tm.name_rules(scope))


@app.get("/api/projects/{project_id}/tm-terms")
def get_tm_terms(project_id: str) -> Dict[str, Any]:
    return watch_learn.terms_snapshot(knowledge_tm, film_scope(load_project(project_id)))


@app.put("/api/projects/{project_id}/tm-terms")
def set_tm_terms(project_id: str, payload: WatchLearnTermsPayload) -> Dict[str, Any]:
    scope = film_scope(load_project(project_id))
    seen = set()
    terms = []
    for item in payload.terms:
        zh, vi = watch_learn.compact(item.zh), watch_learn.compact(item.vi)
        if not zh or not vi or zh in seen:
            raise HTTPException(400, "Thuật ngữ đang trống hoặc bị trùng.")
        seen.add(zh)
        terms.append({"zh": zh, "vi": vi, "kind": item.kind})
    try:
        return watch_learn.save_terms_snapshot(knowledge_tm, scope, terms, payload.revision)
    except watch_learn.TermRevisionConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/projects/{project_id}/tm-conflicts")
def get_tm_conflicts(project_id: str) -> Dict[str, Any]:
    return {"conflicts": watch_learn.conflicts(knowledge_tm, film_scope(load_project(project_id)))}


@app.post('/api/projects/{project_id}/name-scope')
def set_name_scope(project_id: str, payload: FilmScopeInput):
    scope = payload.scope.strip()
    if not scope:
        raise HTTPException(400, 'Nhập mã bộ phim.')

    def apply_scope(proj):
        if film_scope(proj) != scope:
            for cue in proj.get('cues') or []:
                cue.pop('name_approval', None)
        proj['name_scope'] = scope

    return mutate_project(project_id, apply_scope)


@app.post('/api/projects/{project_id}/names')
def confirm_name(project_id: str, payload: NameInput):
    vi = payload.vi.strip()
    if len(vi) < 2:
        raise HTTPException(400, 'Nhập tên Việt.')
    knowledge_tm.lock_name(film_scope(load_project(project_id)), payload.zh, vi)
    return {'ok': True}


@app.get('/api/projects/{project_id}/names')
def review_names(project_id: str, zh: str = ''):
    scope = film_scope(load_project(project_id))
    rules = _film_review_rules(scope)
    affected = []
    unreadable_projects = 0
    for record in PROJECTS_DIR.glob('*/project.json'):
        try:
            proj = json.loads(record.read_text(encoding='utf-8'))
            if not isinstance(proj, dict) or not isinstance(proj.get('id'), str):
                raise ValueError('Invalid project record')
        except (OSError, ValueError) as exc:
            unreadable_projects += 1
            logging.getLogger(__name__).warning("Skipping unreadable project for name review: %s (%s)", record, exc)
            continue
        if film_scope(proj) != scope:
            continue
        cues = proj.get('cues') or []
        if not isinstance(cues, list):
            unreadable_projects += 1
            continue
        malformed_cue = False
        for cue in cues:
            if (not isinstance(cue, dict) or not cue.get('id') or 'index' not in cue
                or any(cue.get(k) is not None and not isinstance(cue.get(k), str)
                       for k in ('source_text', 'translated_text'))):
                malformed_cue = True
                continue
            missing, _ = film_names.pending(cue, rules)
            if missing:
                affected.append(dict(project_id=proj['id'], title=proj.get('name'), cue_id=cue['id'],
                                     index=cue['index'], start_ms=cue.get('start_ms'), end_ms=cue.get('end_ms'),
                                     source=cue.get('source_text') or '',
                                     text=cue.get('translated_text') or '', expected=[r['vi'] for r in missing]))
        unreadable_projects += int(malformed_cue)
    history = knowledge_tm.historical_names(zh) if re.fullmatch(r'[\u3400-\u9fff]{2,16}', zh) else []
    return dict(scope=scope, rules=rules, evidence=knowledge_tm.name_evidence(scope),
                history=history, affected=affected, unreadable_projects=unreadable_projects)


@app.post('/api/projects/{project_id}/name-review')
def approve_name_review(project_id: str, payload: NameReviewInput):
    def apply_approval(proj):
        cue = next((c for c in proj.get('cues', []) if c.get('id') == payload.cue_id), None)
        if not cue or cue.get('translated_text') != payload.previous:
            raise HTTPException(409, 'Câu đã thay đổi. Rà lại trước khi lưu.')
        if not payload.text.strip():
            raise HTTPException(400, 'Câu dịch đang trống.')
        if payload.text != payload.previous:
            cue['translated_text'] = payload.text
            cue["translation_origin"] = "edited"
            cue.pop("translation_reason", None)
            film_names.reset_voice(cue)
            _invalidate_pacing_plan(proj)
        _, cue['name_approval'] = film_names.pending(cue, _film_review_rules(film_scope(proj)))
        cue.pop('name_review', None)

    return mutate_project(project_id, apply_approval)


@app.get("/api/local-llm/status")
def get_local_llm_status() -> Dict[str, Any]:
    return {"available": False, "selected_model": None, "installed_models": []}


@app.post("/api/qt/lookup")
def lookup_qt_term(payload: QTLookupPayload) -> Dict[str, Any]:
    return qt_engine.lookup_term(payload.query)


@app.post("/api/qt/add-name")
def add_qt_custom_name(payload: QTAddNamePayload) -> Dict[str, Any]:
    res = qt_engine.add_custom_name(payload.zh_name, payload.vi_name)
    proj = None
    if payload.project_id:
        proj = load_project(payload.project_id)
        glossary = proj.get("glossary") or []
        existing = next((g for g in glossary if g.get("zh_name") == payload.zh_name.strip()), None)
        if existing:
            existing["vi_name"] = payload.vi_name.strip()
            existing["pinyin"] = qt_engine.to_han_viet(payload.zh_name.strip(), title_case=True)
        else:
            glossary.insert(
                0,
                {
                    "zh_name": payload.zh_name.strip(),
                    "pinyin": qt_engine.to_han_viet(payload.zh_name.strip(), title_case=True),
                    "vi_name": payload.vi_name.strip(),
                    "gender": "neutral",
                    "role": "Từ điển QuickTranslator (Names2)",
                    "pronouns": payload.pronouns,
                    "voice_type": payload.voice_type,
                },
            )
        proj["glossary"] = glossary
        knowledge_tm.lock_name(film_scope(proj), payload.zh_name.strip(), payload.vi_name.strip())
        save_project(payload.project_id, proj)
    return {"qt_result": res, "project": proj}


def _public_settings(s: Dict[str, Any]) -> Dict[str, Any]:
    from backend import sami as sami_svc
    out = dict(s)
    out.pop("sami_app_key", None)
    out.pop("sami_secret_key", None)
    out.pop("sami_tokens", None)
    out["sami_configured"] = bool(sami_svc.is_configured())
    return out


@app.get("/api/settings")
def get_app_settings() -> Dict[str, Any]:
    from backend.key_vault import get_vault_status
    s = _public_settings(load_settings())
    s["vault"] = get_vault_status()
    s["hardware_profile_info"] = get_active_hardware_profile(s.get("hardware_profile"))
    return s


@app.get("/api/hardware/profile")
def get_hardware_profile_endpoint() -> Dict[str, Any]:
    return get_active_hardware_profile()


@app.post("/api/hardware/profile")
def update_hardware_profile_endpoint(payload: HardwareProfilePayload) -> Dict[str, Any]:
    mode = str(payload.mode or "auto").strip().lower()
    if mode != "auto" and mode not in TIER_DEFINITIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Mức phần cứng không hợp lệ: {mode}. Chọn: auto, low, mid, mid_high, high, ultra.",
        )
    save_settings({"hardware_profile": mode})
    return get_active_hardware_profile(selected_mode=mode)


@app.get("/api/guideline")
def get_workflow_guideline(project_id: Optional[str] = None) -> Dict[str, Any]:
    """Fixed A-Z workflow guideline for Users & AI Agents (Codex / Claude / Local AI)."""
    hw = get_active_hardware_profile()
    proj = None
    if project_id:
        try:
            proj = load_project(project_id)
        except Exception:
            proj = None

    cues = (proj or {}).get("cues") or []
    total_cues = len(cues)
    translated_cnt = sum(1 for c in cues if (c.get("translated_text") or "").strip())
    voiced_cnt = sum(1 for c in cues if (c.get("tts_file") or "").strip())
    has_video = bool((proj or {}).get("video_file"))
    has_glossary = bool((proj or {}).get("glossary"))
    has_exports = bool((proj or {}).get("exports"))

    steps = [
        {
            "step": 0,
            "id": "preflight_setup",
            "title_vi": "Khởi động & Cấu hình phần cứng",
            "title_en": "Startup & Hardware Profile",
            "ui_action": "Kiểm tra kết nối, chọn mức phần cứng (Mặc định – An toàn), mở khóa Két API Key",
            "api": ["GET /api/health", "GET /api/hardware/profile", "POST /api/settings/vault/unlock"],
            "done": True,
        },
        {
            "step": 1,
            "id": "import_video",
            "title_vi": "Tải / Nhập & Ghép Video",
            "title_en": "Import / Download & Merge Video",
            "ui_action": "Dán link Bilibili/Hongguo hoặc tải file lên (đủ 1080p), ghép tập nếu cần",
            "api": ["POST /api/projects/import-bilibili", "POST /api/downloader/import", "POST /api/projects/upload-video"],
            "done": has_video,
        },
        {
            "step": 2,
            "id": "extract_srt",
            "title_vi": "Tách SRT + Auto Blur & Phụ đề",
            "title_en": "Extract SRT + Auto Blur & Subtitles",
            "ui_action": "Bấm Tách SRT → chọn Hardsub OCR (offline, 0 lỗi 429) hoặc Audio ASR v2 + bật Tự động Blur/Sub",
            "api": ["GET /api/projects/{id}/hardsub-roi", "POST /api/projects/{id}/capcut-stt"],
            "done": total_cues > 0,
        },
        {
            "step": 3,
            "id": "glossary_names",
            "title_vi": "Rà Tên Nhân Vật & Series Glossary",
            "title_en": "Character Names & Series Glossary",
            "ui_action": "Quét tên nhân vật, nạp Series Glossary và chuẩn hóa biến thể OCR trước khi dịch",
            "api": ["POST /api/projects/{id}/extract-characters", "POST /api/projects/{id}/name-review", "PUT /api/projects/{id}/tm-terms"],
            "done": has_glossary or (total_cues > 0 and translated_cnt > 0),
        },
        {
            "step": 4,
            "id": "translate_ai",
            "title_vi": "Dịch AI theo ngữ cảnh",
            "title_en": "Context-Aware AI Translation",
            "ui_action": "Chọn mẫu tham chiếu (Hà Nhân / Hàn Bối Tháp) → Bấm Dịch AI",
            "api": ["POST /api/projects/{id}/translate"],
            "done": total_cues > 0 and translated_cnt >= total_cues,
        },
        {
            "step": 5,
            "id": "tts_dubbing",
            "title_vi": "Lồng Tiếng TTS (Đủ 100%)",
            "title_en": "TTS Dubbing (100% Required)",
            "ui_action": "Chọn giọng SAMI Hybrid → Bấm Lồng tiếng hàng loạt và xác nhận đủ 100%",
            "api": ["POST /api/projects/{id}/tts-batch", "GET /api/projects/{id}/tts-status"],
            "done": total_cues > 0 and voiced_cnt >= total_cues,
        },
        {
            "step": 6,
            "id": "preview_export",
            "title_vi": "Kiểm tra & Xuất Video MP4",
            "title_en": "Preflight & Export MP4",
            "ui_action": "Xem nhanh Preview 60 FPS → Bấm Xuất Video (tự theo Hardware Profile)",
            "api": ["POST /api/projects/{id}/render-preflight", "POST /api/projects/{id}/render"],
            "done": has_exports,
        },
    ]

    next_step = next((s for s in steps if not s["done"]), None)
    return {
        "version": "3.4.3",
        "doc_path": "docs/GUIDELINE_A_TO_Z.md",
        "rule_for_ai": (
            "CHỈ thao tác đúng các bước & API của CineWeave Studio bên dưới. "
            "KHÔNG tự viết script FFmpeg/OCR/TTS/dịch ngoài. "
            "Mặc định giữ hardware_profile='auto' (An toàn theo cấu hình máy; RTX 5070 Ti+ tự vào Cao, RTX 5090 tự vào Siêu Cao)."
        ),
        "hardware_profile": {
            "selected_mode": hw["selected_mode"],
            "recommended_tier": hw["recommended_tier"],
            "effective_tier": hw["effective_tier"],
            "badge": hw["config"]["badge"],
            "label_vi": hw["config"]["label_vi"],
        },
        "project_summary": {
            "project_id": project_id,
            "has_video": has_video,
            "total_cues": total_cues,
            "translated_cues": translated_cnt,
            "voiced_cues": voiced_cnt,
            "exports_count": len((proj or {}).get("exports") or []),
        } if proj else None,
        "next_step": next_step,
        "steps": steps,
    }


@app.post("/api/settings")
def update_app_settings(payload: SettingsPayload) -> Dict[str, Any]:
    clean_keys = [k.strip() for k in payload.gemini_api_keys if k and k.strip()]
    upd: Dict[str, Any] = {
        "gemini_api_keys": clean_keys,
        "default_model": payload.default_model,
    }
    if payload.deepseek_api_keys is not None:
        upd["deepseek_api_keys"] = [k.strip() for k in payload.deepseek_api_keys if k and k.strip()]
    if payload.deepseek_base_url is not None:
        upd["deepseek_base_url"] = (payload.deepseek_base_url or "https://api.deepseek.com/v1").strip()
    if payload.deepseek_model is not None:
        upd["deepseek_model"] = (payload.deepseek_model or "deepseek-flash").strip()
    return _public_settings(save_settings(upd))


@app.get("/api/settings/deepseek/balance")
def check_deepseek_balance(api_key: Optional[str] = None) -> Dict[str, Any]:
    import requests as _req
    s = load_settings()
    keys = [api_key.strip()] if (api_key and api_key.strip()) else (s.get("deepseek_api_keys") or [])
    if not keys:
        raise HTTPException(status_code=400, detail="Chưa cấu hình DeepSeek API Key.")
    try:
        r = _req.get(
            "https://api.deepseek.com/user/balance",
            headers={"Authorization": f"Bearer {keys[0]}"},
            timeout=10,
        )
        if r.status_code != 200:
            raise HTTPException(status_code=r.status_code, detail=f"DeepSeek HTTP {r.status_code}: {r.text[:200]}")
        return r.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Không kiểm tra được số dư DeepSeek: {exc}")


class VaultPassphrasePayload(BaseModel):
    passphrase: str
    gemini_api_keys: Optional[List[str]] = None
    default_model: Optional[str] = None
    deepseek_api_keys: Optional[List[str]] = None
    deepseek_base_url: Optional[str] = None
    deepseek_model: Optional[str] = None


@app.post("/api/settings/vault/lock")
def lock_api_keys_vault(payload: VaultPassphrasePayload) -> Dict[str, Any]:
    from backend.key_vault import lock_keys_to_vault
    s = load_settings()
    keys = payload.gemini_api_keys if payload.gemini_api_keys is not None else (s.get("gemini_api_keys") or [])
    model = payload.default_model or s.get("default_model") or "gemini-3.5-flash"
    ds_keys = payload.deepseek_api_keys if payload.deepseek_api_keys is not None else (s.get("deepseek_api_keys") or [])
    ds_base = payload.deepseek_base_url or s.get("deepseek_base_url") or "https://api.deepseek.com/v1"
    ds_model = payload.deepseek_model or s.get("deepseek_model") or "deepseek-flash"
    try:
        status = lock_keys_to_vault(
            keys,
            payload.passphrase,
            default_model=model,
            deepseek_api_keys=ds_keys,
            deepseek_base_url=ds_base,
            deepseek_model=ds_model,
            sami_app_key=s.get("sami_app_key") or "",
            sami_secret_key=s.get("sami_secret_key") or "",
            sami_tokens=s.get("sami_tokens") or [],
        )
        save_settings(
            {
                "gemini_api_keys": [k.strip() for k in keys if k and k.strip()],
                "default_model": model,
                "deepseek_api_keys": [k.strip() for k in ds_keys if k and k.strip()],
                "deepseek_base_url": ds_base.strip(),
                "deepseek_model": ds_model.strip(),
            }
        )
        return {"ok": True, "vault": status}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/settings/vault/unlock")
def unlock_api_keys_vault(payload: VaultPassphrasePayload) -> Dict[str, Any]:
    from backend.key_vault import BILIBILI_COOKIE_FILE, get_vault_status, unlock_keys_from_vault
    try:
        restored = unlock_keys_from_vault(payload.passphrase)
        bili_cookie = (restored.pop("bilibili_cookie", "") or "").strip()
        if bili_cookie:
            cookie_dir = tab_context.storage_dir(BILIBILI_COOKIE_FILE.parent)
            cookie_dir.mkdir(parents=True, exist_ok=True)
            save_local_secret(cookie_dir / BILIBILI_COOKIE_FILE.name, bili_cookie)
        saved = _public_settings(save_settings(restored))
        saved["vault"] = get_vault_status()
        return {"ok": True, "settings": saved}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/voices")
def list_voices(lang: Optional[str] = None) -> Dict[str, Any]:
    voices = capcut_svc.get_voice_catalog(lang=lang)
    return {"voices": voices, "total": len(voices)}


@app.post("/api/voices/preview")
def preview_voice(payload: VoicePreviewPayload):
    try:
        out_path = capcut_svc.preview_voice(payload.voice_type, payload.text)
        return FileResponse(out_path, media_type="audio/mpeg", filename=out_path.name)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi nghe thử giọng: {exc}") from exc


@app.get("/api/projects")
def list_projects() -> Dict[str, Any]:
    ensure_demo_project()
    hidden = workspace_store.legacy_grouped_episodes()
    items = []
    for p in sorted(PROJECTS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_dir() and (p / "project.json").exists():
            try:
                data = json.loads((p / "project.json").read_text(encoding="utf-8"))
                if not data.get("video_file") or data.get("episode_of") or data["id"] in hidden:
                    continue
                items.append(
                    {
                        "id": data["id"],
                        "name": data.get("name", data["id"]),
                        "genre": data.get("genre", "tien_hiep"),
                        "duration_ms": data.get("duration_ms", 0),
                        "cues_count": len(data.get("cues") or []),
                    }
                )
            except Exception:
                continue
    return {"projects": items}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> Dict[str, Any]:
    return load_project(project_id)


_CLIENT_WRITABLE_PROJECT_FIELDS = {
    "name",
    "genre",
    "genre_tags",
    "style_profile",
    "gemini_model",
    "translation_mode",
    "narration_mode",
    "default_voice",
    "auto_speed_fit",
    "condense_for_dubbing",
    "cues",
    "glossary",
    "blur_regions",
    "subtitle_style",
    "audio_settings",
    "tracks_state",
    "video_settings",
    "pacing_plan",
    "hardsub_detected",
    "auto_context_bible",
    "episode_markers",
}


@app.put("/api/projects/{project_id}")
def update_project(project_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    def _apply(existing: Dict[str, Any]) -> None:
        old_cues_by_id = {c.get("id"): c for c in (existing.get("cues") or []) if isinstance(c, dict) and c.get("id")}
        timing_edited = False
        for k, v in payload.items():
            if k not in _CLIENT_WRITABLE_PROJECT_FIELDS:
                continue
            if k == "cues" and isinstance(v, list):
                sanitized_cues = []
                for cue in v:
                    if not isinstance(cue, dict):
                        continue
                    c_copy = dict(cue)
                    prev = old_cues_by_id.get(c_copy.get("id"))
                    if prev is not None:
                        c_copy["tts_file"] = prev.get("tts_file") if c_copy.get("tts_file") is not None else None
                    elif c_copy.get("tts_file"):
                        # Reject arbitrary client-injected tts_file paths
                        c_copy["tts_file"] = None
                    for key in ("tts_content_key", "tts_timing_key", "tts_legacy_edited", "tts_retry"):
                        c_copy.pop(key, None)
                        if prev is not None and c_copy.get("tts_file") and key in prev:
                            c_copy[key] = prev[key]
                    if (prev is not None and c_copy.get("tts_file") and not prev.get("tts_content_key")
                            and tts_freshness.spoken(tts_freshness.cue_text(prev))
                            != tts_freshness.spoken(tts_freshness.cue_text(c_copy))):
                        c_copy["tts_legacy_edited"] = True
                    for field in ("start_ms", "end_ms"):
                        anchor = f"orig_{field}"
                        if prev is None:
                            c_copy.pop(anchor, None)
                            timing_edited = True
                        elif field in c_copy and c_copy[field] != prev.get(field):
                            c_copy[anchor] = c_copy[field]
                            timing_edited = True
                        elif anchor in prev:
                            c_copy[anchor] = prev[anchor]
                        else:
                            c_copy.pop(anchor, None)
                    if prev is not None:
                        if prev.get("translated_text") != c_copy.get("translated_text"):
                            c_copy["translation_origin"] = "edited" if c_copy.get("translated_text") else None
                            c_copy.pop("translation_reason", None)
                        elif any(prev.get(key) != c_copy.get(key) for key in
                                 ("source_text", "speaker", "listener", "scene_genre")):
                            c_copy.pop("translation_origin", None)
                            c_copy.pop("translation_reason", None)
                        else:
                            for key in ("translation_origin", "translation_reason"):
                                c_copy[key] = prev.get(key)
                    sanitized_cues.append(c_copy)
                if old_cues_by_id.keys() != {c.get("id") for c in sanitized_cues if c.get("id")}:
                    timing_edited = True
                existing["cues"] = sanitized_cues
            elif k == "genre_tags":
                existing[k] = watch_learn.genre_tags(v)
            elif k == "genre":
                existing[k] = watch_learn.genre_id(v, "auto")
            else:
                existing[k] = v
        if timing_edited:
            _invalidate_pacing_plan(existing)
        existing["id"] = project_id

    return mutate_project(project_id, _apply)


def _build_project_dict(
    proj_id: str,
    name: str,
    video_filename: str,
    dims: Dict[str, Any],
    cues: List[Dict[str, Any]],
    genre: str = "tien_hiep",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": proj_id,
        "name": name,
        "genre": genre,
        "video_file": video_filename,
        "video_url": f"/api/projects/{proj_id}/media/{video_filename}",
        "width": dims["width"],
        "height": dims["height"],
        "fps": dims["fps"],
        "duration_ms": dims["duration_ms"],
        "gemini_model": "gemini-3.5-flash",
        "narration_mode": "single_narrator",
        "default_voice": "BV074_streaming",
        "auto_speed_fit": True,
        "condense_for_dubbing": True,
        "cues": cues,
        "glossary": [],
        "blur_regions": [
            {
                "id": "blur-1",
                "name": "Che Hardsub Tiếng Trung",
                "enabled": True,
                "x_pct": 8.0,
                "y_pct": 81.0,
                "w_pct": 84.0,
                "h_pct": 12.0,
                "sigma": 22,
                "mode": "gaussian",
                "start_ms": 0,
                "end_ms": dims["duration_ms"],
            }
        ],
        "subtitle_style": {
            "displayMode": "vi",
            "fontFamily": "Be Vietnam Pro",
            "fontSize": 4.1,
            "fontWeight": "bold",
            "italic": False,
            "underline": False,
            "textTransform": "none",
            "letterSpacing": 4,
            "lineHeight": 1.3,
            "textAlign": "center",
            "color": "#FFFFFF",
            "secondaryColor": "#FFD54F",
            "opacity": 100,
            "strokeEnabled": True,
            "strokeColor": "#000000",
            "strokeWidth": 3,
            "bgEnabled": False,
            "bgColor": "#090D16",
            "bgOpacity": 0,
            "bgPaddingX": 42,
            "bgPaddingY": 3,
            "bgBorderRadius": 4,
            "shadowEnabled": True,
            "shadowColor": "#000000",
            "shadowOpacity": 66,
            "shadowBlur": 11,
            "shadowOffsetX": 2,
            "shadowOffsetY": 2,
            "posX": 50,
            "posY": 87,
            "scale": 1.0,
            "display_mode": "vi",
            "font_family": "Be Vietnam Pro",
            "font_size": 44,
            "font_size_pct": 4.1,
            "font_weight": "bold",
            "text_color": "#FFFFFF",
            "secondary_color": "#FFD54F",
            "stroke_color": "#000000",
            "stroke_width": 3,
            "shadow_opacity": 0.66,
            "bg_color": "#090D16",
            "bg_opacity": 0.0,
            "bg_border_radius": 4,
            "pos_x_pct": 50,
            "pos_y_pct": 87,
        },
        "audio_settings": {
            "original_volume": 0.25,
            "tts_volume": 1.25,
            "bgm_volume": 0.20,
            "auto_ducking": True,
            "ducking_ratio": 0.20,
            "vocal_reduction": False,
        },
        "tracks_state": {
            "video_locked": False,
            "blur_locked": False,
            "blur_muted": False,
            "sub_locked": False,
            "sub_muted": False,
            "tts_locked": False,
            "tts_muted": False,
        },
        "exports": [],
    }
    if extra:
        data.update(extra)
    return data


def _apply_hardsub_detection_to_project(
    proj_data: Dict[str, Any],
    res: Dict[str, Any],
    force: bool = False,
) -> bool:
    """
    Apply detected hardsub blur box + adaptive sigma + aligned subtitle typography
    (posX, posY, fontSize, strokeWidth, bgOpacity). Respects `user_adjusted` unless `force=True`.
    """
    if not res:
        return False
    regions = proj_data.get("blur_regions") or []
    if not force and regions and regions[0].get("user_adjusted"):
        return False

    if res.get("detected") and res.get("blur_region"):
        br = res["blur_region"]
        sp = res.get("subtitle_pos") or {}
        sf = res.get("subtitle_fit") or {}
        if not regions:
            regions = [{
                "id": "blur-1",
                "name": "Che Hardsub Tiếng Trung",
                "enabled": True,
                "sigma": int(br.get("sigma", 22)),
                "mode": "gaussian",
                "start_ms": 0,
                "end_ms": int(proj_data.get("duration_ms") or 0),
            }]
        regions[0]["enabled"] = True
        regions[0]["auto_detected"] = True
        if force:
            regions[0]["user_adjusted"] = False
        regions[0]["x_pct"] = br["x_pct"]
        regions[0]["y_pct"] = br["y_pct"]
        regions[0]["w_pct"] = br["w_pct"]
        regions[0]["h_pct"] = br["h_pct"]
        if br.get("sigma") is not None:
            regions[0]["sigma"] = int(br["sigma"])
        proj_data["blur_regions"] = regions
        proj_data["hardsub_detected"] = True

        st = proj_data.get("subtitle_style") or {}
        if sp:
            st["posX"] = sp.get("posX", st.get("posX", 50.0))
            st["posY"] = sp.get("posY", st.get("posY", 85.0))
            st["pos_x_pct"] = st["posX"]
            st["pos_y_pct"] = st["posY"]
        if sf:
            if sf.get("fontSize") is not None:
                st["fontSize"] = float(sf["fontSize"])
                st["font_size_pct"] = float(sf["fontSize"])
            if sf.get("strokeWidth") is not None:
                st["strokeWidth"] = float(sf["strokeWidth"])
                st["stroke_width"] = float(sf["strokeWidth"])
            if sf.get("bgOpacity") is not None:
                st["bgOpacity"] = float(sf["bgOpacity"])
                st["bg_opacity"] = float(sf["bgOpacity"])
        proj_data["subtitle_style"] = st
        return True

    proj_data["hardsub_detected"] = False
    if regions:
        regions[0]["enabled"] = False
        regions[0]["auto_detected"] = False
        proj_data["blur_regions"] = regions
    return False


def _auto_apply_hardsub_blur(proj_data: Dict[str, Any], video_path: Path) -> None:
    """
    Auto-detect hardsub region whenever a video is received:
    - If hardsub is detected: lock exact blur box, sigma & aligned subtitle typography.
    - If no hardsub is detected: disable default blur box so clean video is never blurred unnecessarily.
    """
    try:
        if not video_path or not video_path.is_file() or video_path.stat().st_size == 0:
            return
        res = detect_hardsub_region(
            video_path=video_path,
            duration_ms=int(proj_data.get("duration_ms") or 0),
            cues=proj_data.get("cues") or [],
        )
        _apply_hardsub_detection_to_project(proj_data, res, force=False)
    except Exception:
        pass


@app.post("/api/projects/upload-video")
async def create_project_from_video(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    genre: str = Form("tien_hiep"),
) -> Dict[str, Any]:
    proj_id = f"proj-{uuid.uuid4().hex[:8]}"
    proj_dir = PROJECTS_DIR / proj_id
    proj_dir.mkdir(parents=True, exist_ok=True)

    ext = Path(file.filename or "video.mp4").suffix or ".mp4"
    video_filename = f"source_video{ext}"
    video_path = proj_dir / video_filename
    with video_path.open("wb") as out_f:
        shutil.copyfileobj(file.file, out_f)

    dims = get_video_dimensions(video_path)
    proj_data = _build_project_dict(
        proj_id=proj_id,
        name=name or Path(file.filename or "Phim Trung Quốc mới").stem,
        video_filename=video_filename,
        dims=dims,
        cues=[],
        genre=genre,
    )
    _auto_apply_hardsub_blur(proj_data, video_path)
    _ensure_webm_preview_async(proj_dir, video_path)
    return save_project(proj_id, proj_data)


class BilibiliImportPayload(BaseModel):
    input: str
    qn: int = 32
    page: int = 1
    auto_stt: bool = True
    genre: str = "tien_hiep"


@app.post("/api/projects/import-bilibili")
def create_project_from_bilibili(payload: BilibiliImportPayload) -> Dict[str, Any]:
    proj_id = f"bili-{uuid.uuid4().hex[:7]}"
    proj_dir = PROJECTS_DIR / proj_id
    proj_dir.mkdir(parents=True, exist_ok=True)
    video_filename = "source_bilibili.mp4"
    video_path = proj_dir / video_filename

    _start_job(proj_id, "bilibili", "📺 Đang tải video & phụ đề từ Bilibili...", 100)
    try:
        bili_res = bili_svc.download_bilibili_video(
            raw_input=payload.input,
            output_mp4=video_path,
            page=payload.page,
            qn=payload.qn,
            progress_callback=lambda c, t, d: _update_job(proj_id, c, t, d),
        )
        cues = []
        stt_source = "none"

        dims = get_video_dimensions(video_path)
        proj_data = _build_project_dict(
            proj_id=proj_id,
            name=f"[Bilibili] {bili_res['title'][:48]}",
            video_filename=video_filename,
            dims=dims,
            cues=cues,
            genre=payload.genre,
            extra={"bvid": bili_res["bvid"]},
        )
        _auto_apply_hardsub_blur(proj_data, video_path)
        _ensure_webm_preview_async(proj_dir, video_path)
        saved = save_project(proj_id, proj_data)
        _finish_job(proj_id)
        return {"project": saved, "stt_source": stt_source, "cues_count": len(cues)}
    except Exception as exc:
        _finish_job(proj_id, error=str(exc))
        shutil.rmtree(proj_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Lỗi tải Bilibili: {exc}") from exc


class MediaProbePayload(BaseModel):
    raw_input: str
    max_items: int = 200


class UnifiedMediaImportPayload(BaseModel):
    urls: List[str] = []
    raw_input: str = ""
    quality: str = "1080"
    fetch_subs: bool = False
    merge_episodes: bool = False
    genre: str = "tien_hiep"
    style_profile: str = ""


class HongguoAuthPayload(BaseModel):
    cookie: str = ""
    device_id: str = ""
    iid: str = ""
    proxy: str = ""


@app.get("/api/downloader/hongguo-auth")
def get_hongguo_auth_status() -> Dict[str, Any]:
    from backend.hongguo_service import hongguo_svc
    return hongguo_svc.get_auth_status()


@app.post("/api/downloader/hongguo-auth")
def save_hongguo_auth(payload: HongguoAuthPayload) -> Dict[str, Any]:
    from backend.hongguo_service import hongguo_svc
    try:
        return hongguo_svc.save_user_auth(
            cookie=payload.cookie,
            device_id=payload.device_id,
            iid=payload.iid,
            proxy=payload.proxy,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể lưu Cookie Hồng Quả: {exc}") from exc


@app.post("/api/downloader/probe")
def probe_media_urls(payload: MediaProbePayload) -> Dict[str, Any]:
    try:
        return downloader_svc.probe_urls(
            raw_input=payload.raw_input,
            max_playlist_items=payload.max_items,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Không thể quét danh sách/link: {exc}") from exc


@app.post("/api/downloader/import")
def import_media_batch(payload: UnifiedMediaImportPayload) -> Dict[str, Any]:
    from concurrent.futures import as_completed
    from backend.tab_context import ContextPool as ThreadPoolExecutor

    from backend.media_downloader import normalize_input_url
    target_urls = [normalize_input_url(u) for u in (payload.urls or []) if u and u.strip()]
    if not target_urls and payload.raw_input:
        target_urls = parse_input_urls(payload.raw_input)
    if not target_urls:
        raise HTTPException(status_code=400, detail="Vui lòng nhập ít nhất 1 đường link Video hoặc Playlist.")

    # Expand playlist or Hongguo series URLs automatically if caller passed a single raw link without probing first
    from backend.hongguo_service import hongguo_svc
    from backend.video_merge import merge_videos

    expanded_urls: List[str] = []
    if len(target_urls) == 1 and (
        "list=" in target_urls[0]
        or "/playlist" in target_urls[0]
        or "/collection" in target_urls[0]
        or bili_svc.is_space_list_url(target_urls[0])
        or (
            hongguo_svc.is_hongguo_input(target_urls[0])
            and not hongguo_svc.parse_episode_url(target_urls[0])
        )
    ):
        try:
            probed = downloader_svc.probe_urls(
                raw_input=target_urls[0],
                max_playlist_items=200,
            )
            expanded_urls = [it["url"] for it in (probed.get("items") or []) if it.get("url")]
        except Exception as exc:
            if bili_svc.is_space_list_url(target_urls[0]):
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            expanded_urls = target_urls
        if not expanded_urls and bili_svc.is_space_list_url(target_urls[0]):
            raise HTTPException(status_code=400, detail="Danh sách Bilibili không có video khả dụng.")
    if not expanded_urls:
        expanded_urls = target_urls

    total = len(expanded_urls)
    job_id = "global_import"
    _start_job(
        job_id,
        "download",
        f"⚡ Đang tải tốc độ cao {total} video...",
        100 * total,
    )

    context = workspace_store.DOWNLOAD_CONTEXT.get()
    if context and workspace_store.get_task(context[0]).get('cancel'):
        _finish_job(job_id)
        raise InterruptedError('Đã dừng hàng đợi tải.')

    progress_lock = threading.Lock()
    item_progress: Dict[int, int] = {i: 0 for i in range(total)}
    ws_last_state = {"pct": -1.0, "detail": "", "ts": 0.0}

    def _report_item(item_idx: int, cur_pct: int, tot_pct: int, detail: str) -> None:
        with progress_lock:
            item_progress[item_idx] = int((cur_pct / max(1, tot_pct)) * 100)
            overall = sum(item_progress.values())
            _update_job(
                job_id,
                overall,
                100 * total,
                f"[Tập {item_idx + 1}/{total}] {detail}",
            )
            if context:
                ws_jid = context[0]
                merge_mode = bool(context[1]) if len(context) > 1 else False
                url_idx = int(context[2]) if len(context) > 2 else 0
                total_urls = max(1, int(context[3])) if len(context) > 3 else 1
                frac = max(0.0, min(1.0, overall / max(1, 100 * total)))
                max_dl_pct = 88.0 if merge_mode else 99.0
                ws_pct = round(((url_idx + frac) / total_urls) * max_dl_pct, 1)
                ws_detail = (
                    f"[{url_idx + 1}/{total_urls}] {detail}"
                    if total_urls > 1
                    else (f"[Tập {item_idx + 1}/{total}] {detail}" if total > 1 else str(detail or ""))
                )
                now = time.time()
                if (
                    abs(ws_pct - ws_last_state["pct"]) >= 0.5
                    or (ws_detail != ws_last_state["detail"] and now - ws_last_state["ts"] >= 0.35)
                ):
                    ws_last_state["pct"] = ws_pct
                    ws_last_state["detail"] = ws_detail
                    ws_last_state["ts"] = now
                    try:
                        workspace_store.update_task(ws_jid, percent=ws_pct, detail=ws_detail)
                    except Exception:
                        pass

    def _process_one(item_idx: int, url: str) -> Dict[str, Any]:
        if _is_job_cancelled(job_id):
            raise RuntimeError("Đã hủy theo yêu cầu.")

        context = workspace_store.DOWNLOAD_CONTEXT.get()
        episode_key = hashlib.sha256(url.encode()).hexdigest()
        proj_id = (f"dl-{context[0]}-{episode_key[:16]}" if context else f"dl-{uuid.uuid4().hex[:7]}")
        proj_dir = PROJECTS_DIR / proj_id
        video_filename = "source_video.mp4"
        if context and (proj_dir / 'project.json').is_file():
            saved = load_project(proj_id)
            return {"project": saved, "sub_source": "existing", "cues_count": len(saved.get("cues", []))}
        short_ep_key = episode_key[:16]
        if context:
            p_root = workspace_store.partial_dir(context[0])
            legacy_dir = p_root / episode_key
            work_dir = legacy_dir if legacy_dir.exists() else (p_root / short_ep_key)
        else:
            work_dir = proj_dir
        work_dir.mkdir(parents=True, exist_ok=True)
        video_path = work_dir / video_filename
        if context and (work_dir / 'project.json').is_file() and video_path.is_file():
            proj_dir.parent.mkdir(parents=True, exist_ok=True)
            os.replace(work_dir, proj_dir)
            saved = load_project(proj_id)
            return {"project": saved, "sub_source": "existing", "cues_count": len(saved.get("cues", []))}

        try:
            dl_res = downloader_svc.download_media(
                raw_url=url,
                output_mp4=video_path,
                quality=payload.quality,
                fetch_subs=payload.fetch_subs,
                progress_callback=lambda c, t, d: _report_item(item_idx, c, t, d),
            )
            cues = dl_res.get("cues") or []
            sub_source = dl_res.get("sub_source") or "none"

            dims = get_video_dimensions(video_path)
            platform = dl_res.get("platform") or "Web"
            title = dl_res.get("title") or proj_id
            proj_data = _build_project_dict(
                proj_id=proj_id,
                name=f"[{platform}] {title[:48]}",
                video_filename=video_filename,
                dims=dims,
                cues=cues,
                genre=payload.genre,
                extra={
                    "source_url": dl_res.get("source_url") or url,
                    "source_metadata": dl_res.get("metadata"),
                    "bvid": dl_res.get("bvid"),
                    "style_profile": payload.style_profile,
                },
            )
            if dl_res.get('series_id'):
                proj_data['name_scope'] = f"{platform}:{dl_res['series_id']}"
            elif dl_res.get('bvid'):
                proj_data['name_scope'] = 'Bilibili:' + dl_res['bvid']
            else:
                proj_data['name_scope'] = 'url-' + episode_key[:24]
            _auto_apply_hardsub_blur(proj_data, video_path)
            if context:
                if context[1]:
                    proj_data["episode_of"] = 'merge-' + context[0][:16]
                tab_context.check_open()
                for extra in work_dir.iterdir():
                    if extra != video_path and extra.is_file():
                        extra.unlink()
                proj_data['updated_at'] = int(time.time())
                workspace_store.write_json(work_dir / 'project.json', proj_data)
                proj_dir.parent.mkdir(parents=True, exist_ok=True)
                os.replace(work_dir, proj_dir)
                saved = proj_data
            else:
                saved = save_project(proj_id, proj_data)
            if not proj_data.get("episode_of"):
                _ensure_webm_preview_async(proj_dir, proj_dir / video_filename)
            return {"project": saved, "sub_source": sub_source, "cues_count": len(cues)}
        except Exception:
            if not context:
                shutil.rmtree(proj_dir, ignore_errors=True)
            raise

    created: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    try:
        if payload.merge_episodes and total > 1:
            proj_id = f"dl-{uuid.uuid4().hex[:7]}"
            proj_dir = PROJECTS_DIR / proj_id
            parts_dir = proj_dir / "_parts"
            parts_dir.mkdir(parents=True, exist_ok=True)
            video_filename = "source_video.mp4"
            video_path = proj_dir / video_filename

            part_results: Dict[int, Dict[str, Any]] = {}

            def _download_part(item_idx: int, url: str) -> Dict[str, Any]:
                if _is_job_cancelled(job_id):
                    raise RuntimeError("Đã hủy theo yêu cầu.")
                part_mp4 = parts_dir / f"ep_{item_idx:04d}.mp4"
                dl_res = downloader_svc.download_media(
                    raw_url=url,
                    output_mp4=part_mp4,
                    quality=payload.quality,
                    fetch_subs=False,
                    progress_callback=lambda c, t, d: _report_item(item_idx, c, t, d),
                )
                return {"path": part_mp4, "meta": dl_res}

            try:
                workers = min(2, total)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    fut_map = {pool.submit(_download_part, idx, u): (idx, u) for idx, u in enumerate(expanded_urls)}
                    for fut in as_completed(fut_map):
                        idx, url = fut_map[fut]
                        try:
                            part_results[idx] = fut.result()
                        except Exception as exc:
                            errors.append({"url": url, "error": str(exc)})

                ordered_indices = sorted(part_results.keys())
                if len(ordered_indices) != total:
                    raise HTTPException(
                        status_code=500,
                        detail=f"Tải thất bại: {errors[0]['error'] if errors else 'Không có tập nào tải thành công'}",
                    )

                _update_job(
                    job_id,
                    max(0, 100 * total - 2),
                    100 * total,
                    f"Đang gộp {len(ordered_indices)} tập...",
                )
                from backend.video_merge import compute_episode_markers
                ordered_paths = [part_results[i]["path"] for i in ordered_indices]
                episode_markers = compute_episode_markers(ordered_paths, lambda: _is_job_cancelled(job_id))
                merge_videos(ordered_paths, video_path, lambda: _is_job_cancelled(job_id),
                             lambda label: _update_job(job_id, 100 * total - 1, 100 * total, label))
                shutil.rmtree(parts_dir, ignore_errors=True)

                first_meta = part_results[ordered_indices[0]]["meta"]
                platform = first_meta.get("platform") or "Web"
                base_title = first_meta.get("series_title") or first_meta.get("title") or proj_id
                dims = get_video_dimensions(video_path)
                proj_data = _build_project_dict(
                    proj_id=proj_id,
                    name=f"[{platform}] {base_title[:40]} ({len(ordered_indices)} tập)",
                    video_filename=video_filename,
                    dims=dims,
                    cues=[],
                    genre=payload.genre,
                    extra={
                        "source_url": payload.raw_input or expanded_urls[0],
                        "bvid": first_meta.get("bvid"),
                        "style_profile": payload.style_profile,
                        "episode_markers": episode_markers,
                    },
                )
                _auto_apply_hardsub_blur(proj_data, video_path)
                _ensure_webm_preview_async(proj_dir, video_path)
                saved = save_project(proj_id, proj_data)
                created.append({"project": saved, "sub_source": "none", "cues_count": 0})
            except Exception:
                shutil.rmtree(proj_dir, ignore_errors=True)
                raise
        else:
            workers = 1 if total == 1 else min(2, total)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                fut_map = {pool.submit(_process_one, idx, u): (idx, u) for idx, u in enumerate(expanded_urls)}
                for fut in as_completed(fut_map):
                    idx, url = fut_map[fut]
                    try:
                        res = fut.result()
                        created.append(res)
                    except Exception as exc:
                        errors.append({"url": url, "error": str(exc)})

        if not created and errors:
            err_msg = f"Tải thất bại: {errors[0]['error']}"
            _finish_job(job_id, error=err_msg)
            raise HTTPException(status_code=500, detail=err_msg)
        _finish_job(job_id)
        created.sort(key=lambda r: r["project"].get("updated_at", 0))
        return {
            "projects": [r["project"] for r in created],
            "items": created,
            "errors": errors,
            "total_created": len(created),
        }
    except HTTPException as exc:
        _finish_job(job_id, error=str(exc.detail))
        raise
    except Exception as exc:
        _finish_job(job_id, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Lỗi tải video: {exc}") from exc


_WEBM_BUILDING: set[str] = set()
_WEBM_BUILD_LOCK = threading.Lock()


def _is_h264_mp4(src_video: Path) -> bool:
    """Fast check whether MP4 is already H.264/AVC (plays natively in Chrome & QtWebEngine without WebM transcode)."""
    if src_video.suffix.lower() != ".mp4":
        return False
    try:
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [ff, "-hide_banner", "-i", str(src_video)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=8,
            check=False,
        )
        info = (proc.stderr or "").lower()
        return "video: h264" in info or "avc1" in info
    except Exception:
        return False


def _ensure_webm_preview_async(
    proj_dir: Path,
    src_video: Path,
    target_webm: Optional[Path] = None,
    force_webm: bool = False,
) -> None:
    """Build a VP8/Vorbis WebM preview proxy in the background (always when force_webm=True for QtWebEngine)."""
    if not force_webm and _is_h264_mp4(src_video):
        return
    out_webm = target_webm or (proj_dir / "preview_proxy.webm")
    key = str(out_webm.resolve())
    with _WEBM_BUILD_LOCK:
        if key in _WEBM_BUILDING or (out_webm.exists() and out_webm.stat().st_size > 10000):
            return
        _WEBM_BUILDING.add(key)

    def _worker() -> None:
        tmp_webm = out_webm.with_name(f"{out_webm.stem}.{uuid.uuid4().hex[:8]}.tmp.webm")
        try:
            ff = imageio_ffmpeg.get_ffmpeg_exe()
            popen_kw: Dict[str, Any] = {"capture_output": True, "check": False}
            if os.name == "nt":
                popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            subprocess.run(
                [
                    ff,
                    "-y",
                    "-i",
                    str(src_video),
                    "-vf",
                    "scale=-2:480",
                    "-r",
                    "25",
                    "-c:v",
                    "libvpx",
                    "-deadline",
                    "realtime",
                    "-cpu-used",
                    "8",
                    "-threads",
                    "0",
                    "-b:v",
                    "950k",
                    "-c:a",
                    "libvorbis",
                    "-q:a",
                    "2",
                    str(tmp_webm),
                ],
                **popen_kw,
            )
            if tmp_webm.exists() and tmp_webm.stat().st_size > 10000:
                os.replace(tmp_webm, out_webm)
        except Exception:
            pass
        finally:
            tmp_webm.unlink(missing_ok=True)
            with _WEBM_BUILD_LOCK:
                _WEBM_BUILDING.discard(key)

    threading.Thread(target=_worker, daemon=True).start()


def _serve_video_or_qt_webm(proj_dir: Path, file_path: Path, request: Request, webm_proxy: Path):
    if request.query_params.get("download") == "1":
        return FileResponse(file_path, filename=file_path.name)

    ua = request.headers.get("user-agent", "")
    is_qt_desktop = "QtWebEngine" in ua or request.query_params.get("format") == "webm"
    ext = file_path.suffix.lower()

    if is_qt_desktop and ext in (".mp4", ".mkv", ".mov", ".avi", ".flv"):
        if webm_proxy.exists() and webm_proxy.stat().st_size > 10000:
            return FileResponse(webm_proxy, media_type="video/webm")

        _ensure_webm_preview_async(proj_dir, file_path, webm_proxy, force_webm=True)
        # If client requested a non-zero byte Range (seeking) while proxy is still building,
        # return 503 Retry-After instead of an unseekable 200 OK live pipe.
        range_hdr = (request.headers.get("range") or "").strip().lower()
        if range_hdr and not range_hdr.startswith("bytes=0-"):
            return JSONResponse(
                status_code=503,
                content={"detail": "Đang tạo bản xem trước hỗ trợ tua video, vui lòng thử lại sau giây lát."},
                headers={"Retry-After": "1"},
            )

        ff = imageio_ffmpeg.get_ffmpeg_exe()

        def _stream_live_webm():
            popen_kw: Dict[str, Any] = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}
            if os.name == "nt":
                popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            proc = subprocess.Popen(
                [
                    ff,
                    "-i",
                    str(file_path),
                    "-vf",
                    "scale=-2:480",
                    "-r",
                    "25",
                    "-c:v",
                    "libvpx",
                    "-deadline",
                    "realtime",
                    "-cpu-used",
                    "8",
                    "-threads",
                    "0",
                    "-b:v",
                    "950k",
                    "-c:a",
                    "libvorbis",
                    "-q:a",
                    "2",
                    "-f",
                    "webm",
                    "pipe:1",
                ],
                **popen_kw,
            )
            try:
                while True:
                    chunk = proc.stdout.read(65536) if proc.stdout else b""
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except Exception:
                        pass

        return StreamingResponse(
            _stream_live_webm(),
            media_type="video/webm",
            headers={"Accept-Ranges": "none"},
        )

    return FileResponse(file_path)


@app.get("/api/projects/{project_id}/media/{filename:path}")
def serve_project_media(project_id: str, filename: str, request: Request):
    proj_dir = PROJECTS_DIR / project_id
    file_path = _safe_resolve_under(proj_dir, filename)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file media")

    if filename.startswith("exports/"):
        webm_proxy = file_path.with_suffix(".preview.webm")
    else:
        webm_proxy = proj_dir / "preview_proxy.webm"
    return _serve_video_or_qt_webm(proj_dir, file_path, request, webm_proxy)


@app.get("/api/projects/{project_id}/exports/{export_id}/media")
def serve_project_export_media(project_id: str, export_id: str, request: Request):
    proj = load_project(project_id)
    record = next((e for e in (proj.get("exports") or []) if e.get("id") == export_id), None)
    if not record:
        raise HTTPException(status_code=404, detail="Không tìm thấy bản xuất")
    saved_path = Path(record.get("saved_path") or "")
    if not saved_path.is_file() or saved_path.suffix.lower() not in (".mp4", ".mkv", ".mov", ".webm"):
        raise HTTPException(status_code=404, detail="File bản xuất không còn tồn tại trên đĩa")
    proj_dir = PROJECTS_DIR / project_id
    webm_proxy = proj_dir / "exports" / f"{export_id}.preview.webm"
    webm_proxy.parent.mkdir(parents=True, exist_ok=True)
    return _serve_video_or_qt_webm(proj_dir, saved_path, request, webm_proxy)


@app.post("/api/dialog/save-video")
def choose_save_video_path(payload: SaveDialogPayload) -> Dict[str, Any]:
    """Open native Windows SaveFileDialog so user can pick where to export the MP4 video."""
    import re as _re

    safe_name = _re.sub(r'[\\/:*?"<>|\'`$]', "_", payload.default_filename or "CineWeave_Export.mp4").strip()
    if len(safe_name) > 140:
        stem = Path(safe_name).stem[:130]
        safe_name = f"{stem}.mp4"
    if not safe_name.lower().endswith(".mp4"):
        safe_name = f"{Path(safe_name).stem}.mp4"

    init_dir = str(Path.home() / "Desktop")
    if payload.initial_path:
        cand = Path(payload.initial_path.strip())
        if cand.is_dir():
            init_dir = str(cand)
        elif cand.parent.exists():
            init_dir = str(cand.parent)

    if NATIVE_SAVE_DIALOG_HANDLER is not None:
        try:
            chosen = NATIVE_SAVE_DIALOG_HANDLER(init_dir, safe_name)
            return {"chosen_path": chosen or None}
        except Exception:
            pass

    ps_init = init_dir.replace("'", "''")
    ps_name = safe_name.replace("'", "''")
    ps_script = f"""
    Add-Type -AssemblyName System.Windows.Forms
    $f = New-Object System.Windows.Forms.Form
    $f.TopMost = $true
    $f.ShowInTaskbar = $false
    $f.FormBorderStyle = 'None'
    $f.Opacity = 0
    $f.StartPosition = 'CenterScreen'
    $f.Size = New-Object System.Drawing.Size(1, 1)
    $f.Show()
    $f.Activate()
    $dlg = New-Object System.Windows.Forms.SaveFileDialog
    $dlg.Title = 'Chọn nơi lưu Video — CineWeave Studio'
    $dlg.Filter = 'Video MP4 (*.mp4)|*.mp4|Tất cả file (*.*)|*.*'
    $dlg.FileName = '{ps_name}'
    $dlg.InitialDirectory = '{ps_init}'
    if ($dlg.ShowDialog($f) -eq 'OK') {{
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        Write-Output $dlg.FileName
    }}
    $f.Close()
    $f.Dispose()
    """
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    chosen = (proc.stdout or "").strip()
    return {"chosen_path": chosen or None}


@app.post("/api/dialog/open-folder")
def open_file_in_explorer(payload: OpenFolderPayload) -> Dict[str, Any]:
    target = Path(payload.path).resolve()
    if target.exists():
        if target.is_file():
            subprocess.Popen(["explorer.exe", f"/select,{target}"])
        else:
            subprocess.Popen(["explorer.exe", str(target)])
        return {"ok": True}
    return {"ok": False}


@app.get("/api/projects/{project_id}/progress")
def get_project_progress(project_id: str) -> Dict[str, Any]:
    with tab_context.LOCK:
        job = PROJECT_JOBS.get(project_id)
        if not job:
            return {"active": False, "percent": 0.0, "detail": ""}
        return dict(job)


@app.get("/api/jobs/active")
def get_all_active_jobs() -> Dict[str, Any]:
    """Return all currently active project jobs + workspace queue jobs for multi-progress display."""
    cur_tab = tab_context.current_id()
    items: List[Dict[str, Any]] = []
    with tab_context.LOCK:
        for pid, job in PROJECT_JOBS.items():
            if not job or not job.get("active"):
                continue
            j_tab = job.get("tab_id")
            if j_tab and cur_tab and j_tab != cur_tab and not str(pid).startswith("global_"):
                continue
            items.append({
                "key": f"proj:{pid}",
                "source": "project",
                "id": pid,
                "title": job.get("title") or "Processing...",
                "percent": float(job.get("percent") or 0.0),
                "detail": job.get("detail") or job.get("step") or "",
                "eta_sec": job.get("eta_sec") or 0,
                "status": job.get("status") or "running",
                "active": True,
                "cancellable": not str(pid).startswith("global_knowledge"),
            })
    try:
        for t in workspace_store.task_list():
            if t.get("status") not in ("queued", "running"):
                continue
            if cur_tab and t.get("tab_id") and t.get("tab_id") != cur_tab:
                continue
            kind = t.get("kind") or "download"
            label = "Download video" if kind == "download" else ("Merge video" if kind == "merge" else f"Publish ({t.get('payload', {}).get('platform', '')})")
            items.append({
                "key": f"ws:{t['id']}",
                "source": "workspace",
                "id": t["id"],
                "title": label,
                "percent": float(t.get("percent") or 0.0),
                "detail": t.get("detail") or "",
                "eta_sec": 0,
                "status": t.get("status") or "running",
                "active": True,
                "cancellable": True,
            })
    except Exception:
        pass
    return {"jobs": items}


@app.post("/api/projects/{project_id}/cancel-job")
def cancel_project_job(project_id: str) -> Dict[str, Any]:
    with tab_context.LOCK:
        job = PROJECT_JOBS.get(project_id)
        if job:
            job["cancel_requested"] = True
            job["status"] = "cancelling"
            job["detail"] = "⏹ Đang tạm dừng và lưu Checkpoint..."
    return {"ok": True}


@app.get("/api/projects/{project_id}/hardsub-roi")
def get_hardsub_roi_suggestion(project_id: str, force_refresh: bool = False) -> Dict[str, Any]:
    """Step 0 Auto-ROI: scan ~12-16 timestamps to suggest hardsub OCR ROI before running Mode 1."""
    from backend.hardsub_ocr import suggest_hardsub_roi

    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    video_path = proj_dir / proj["video_file"]
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file video của dự án")
    return suggest_hardsub_roi(
        video_path,
        duration_ms=int(proj.get("duration_ms") or 0),
        num_samples=16,
        force_refresh=force_refresh,
    )


@app.post("/api/projects/{project_id}/capcut-stt")
def run_capcut_fast_stt(project_id: str, payload: CapCutSTTPayload) -> Any:
    """
    2-Mode SRT extraction (v4.3.0):
      - mode="hardsub": Offline Hardsub OCR (zero 429 rate limits) with Auto-ROI & Concat-Batch OCR.
      - mode="audio": CapCut ASR with always-on checkpoint, AIMD 1-worker downgrade & structured HTTP 429 resume.
    Optionally auto-links detected hardsub coordinates to Blur regions (dynamic/unified) and Subtitle style.
    """
    from backend import subtitle_engine as engine
    from backend.hardsub_ocr import OcrDependencyMissing, extract_hardsub_cues
    from backend.layout_linker import (
        apply_layout_to_project,
        build_layout_from_boxes,
        build_layout_from_detector,
    )

    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    video_path = proj_dir / proj["video_file"]
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file video của dự án")

    stt_mode = "hardsub" if str(payload.mode or "audio").strip().lower() == "hardsub" else "audio"
    layout_mode = "unified" if str(payload.layout_mode or "dynamic").strip().lower() == "unified" else "dynamic"

    initial_cues = json.dumps(proj.get("cues"), sort_keys=True)
    start_label = (
        "🎞️ Đang tách phụ đề .SRT bằng Hardsub OCR (offline)..."
        if stt_mode == "hardsub"
        else "⚡ Đang tách phụ đề .SRT bằng CapCut ASR..."
    )
    _start_job(project_id, "stt", start_label, 100)
    try:
        cfg = proj.get("studio") or {}
        layout_result: Optional[Dict[str, Any]] = None

        if stt_mode == "hardsub":
            hw_cfg = get_active_hardware_profile()["config"]
            res = extract_hardsub_cues(
                video_path,
                roi=payload.roi,
                fps=float(hw_cfg.get("ocr_fps") or 4.0),
                batch_size=int(hw_cfg.get("ocr_batch_size") or 8),
                resume=payload.resume,
                max_workers=payload.workers or int(hw_cfg.get("ocr_chunk_workers") or 2),
                progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
            )
            cues = res["cues"]
            if payload.auto_layout and cues:
                _update_job(project_id, 95, 100, "🔗 Đang tự động liên kết vùng Blur ↔ Phụ đề...")
                layout_result = build_layout_from_boxes(
                    cues,
                    total_dur_ms=int(res.get("duration_ms") or proj.get("duration_ms") or 0),
                    layout_mode=layout_mode,
                )
        else:
            opts = {"studio": {**cfg, "retry_ms": payload.retry_ms}, "original": video_path} if cfg.get("stt") else {}
            if payload.retry_ms is not None and not opts:
                raise ValueError("Chọn SRT v2 trước khi tách lại một vùng.")
            res = capcut_svc.fast_transcribe_to_cues(
                video_path,
                **opts,
                language=payload.language,
                smart_merge=payload.smart_merge,
                workers=payload.workers,
                resume=payload.resume,
                fallback_local_whisper=payload.fallback_local_whisper,
                progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
            )
            cues = res["cues"]
            if payload.retry_ms is not None:
                # Carry edits, translation and voice metadata across identical recognition results.
                saved = {(c["start_ms"], c["end_ms"], c["source_text"]): c for c in proj.get("cues", [])}
                for index, c in enumerate(cues):
                    keep = saved.get((c["start_ms"], c["end_ms"], c["source_text"]))
                    if keep:
                        cues[index] = {**keep, "index": index + 1}
                    else:
                        c["id"] = "cue-" + uuid.uuid4().hex[:16]
            if not cues and project_id == "demo-cdrama-01" and proj.get("cues"):
                cues = proj["cues"]
                utts = [
                    Utterance(
                        text=c.get("source_text", ""),
                        start_time=c["start_ms"],
                        end_time=c["end_ms"],
                    )
                    for c in cues
                ]
                srt_str = SubtitleResult(utterances=utts).to_srt()
                _finish_job(project_id, extra={"detail": f"✅ Đã tách xong {len(cues)} câu phụ đề."})
                return {
                    "project": proj,
                    "srt_content": srt_str,
                    "mode": stt_mode,
                    "message": "Đã trích xuất .SRT từ lời thoại mẫu (4 câu thoại tiếng Trung).",
                }
            if payload.auto_layout and cues:
                try:
                    _update_job(project_id, 95, 100, "🔗 Đang tự động đặt vùng Blur ↔ Phụ đề...")
                    layout_result = build_layout_from_detector(
                        video_path,
                        duration_ms=int(proj.get("duration_ms") or 0),
                        cues=cues,
                        layout_mode=layout_mode,
                    )
                except Exception:
                    layout_result = None

        def _apply_stt(fresh: Dict[str, Any]) -> None:
            cancellation.check_cancelled()
            if json.dumps(fresh.get("cues"), sort_keys=True) != initial_cues or fresh.get("video_file") != proj.get("video_file"):
                raise ValueError("Dự án đã thay đổi. Giữ nguyên phụ đề vừa chỉnh.")
            if fresh.get("cues") and (cfg.get("stt") or stt_mode == "hardsub"):
                backup = proj_dir / ".stt" / "before.json"
                backup.parent.mkdir(exist_ok=True)
                temp = backup.with_suffix(".tmp")
                temp.write_text(
                    json.dumps({k: fresh.get(k) for k in ("cues", "pacing_plan", "stt_report", "video_file")}),
                    encoding="utf8",
                )
                temp.replace(backup)
            fresh["cues"] = cues
            report = dict(res.get("quality") or {})
            if report:
                names = [g.get("zh_name") for g in fresh.get("glossary") or [] if isinstance(g, dict) and g.get("zh_name")]
                report["names"] = [
                    {"ms": c["start_ms"], "reason": "Tên nhân vật: " + name}
                    for c in cues
                    for name in names
                    if name in c["source_text"]
                ][:100]
            if layout_result is not None:
                report["layout"] = {
                    "linked": bool(layout_result.get("linked")),
                    "mode": layout_result.get("layout_mode"),
                    "segment_count": int(layout_result.get("segment_count") or 0),
                }
            fresh["stt_report"] = report
            if layout_result and layout_result.get("linked"):
                apply_layout_to_project(fresh, layout_result)
            _invalidate_pacing_plan(fresh)

        proj = mutate_project(project_id, _apply_stt)

        mode_label = "Hardsub OCR (offline)" if stt_mode == "hardsub" else "CapCut ASR"
        layout_note = (
            f" · Đã liên kết {layout_result['segment_count']} vùng Blur ↔ Phụ đề"
            if (layout_result and layout_result.get("linked"))
            else ""
        )
        msg = f"Đã tách {len(cues)} câu phụ đề (.SRT) bằng {mode_label}{layout_note}."
        _finish_job(project_id, extra={"detail": f"✅ {msg}"})
        return {
            "project": proj,
            "srt_content": res["srt_content"],
            "mode": stt_mode,
            "layout": layout_result,
            "quality": proj.get("stt_report") or {},
            "message": msg,
        }
    except engine.SttRateLimitPaused as exc:
        body = exc.to_dict()
        _finish_job(project_id, error=body["message"], extra=body)
        return JSONResponse(status_code=429, content=body)
    except OcrDependencyMissing as exc:
        _finish_job(project_id, error=str(exc))
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Lỗi tách phụ đề STT: {exc}") from exc


@app.post("/api/projects/{project_id}/import-srt")
async def import_srt_file(
    project_id: str,
    file: UploadFile = File(...),
    target_field: str = Form("source_text"),  # "source_text" or "translated_text"
) -> Dict[str, Any]:
    proj = load_project(project_id)
    raw_bytes = await file.read()
    tmp_srt = PROJECTS_DIR / project_id / f"_imported_{uuid.uuid4().hex[:8]}.srt"
    tmp_srt.parent.mkdir(parents=True, exist_ok=True)
    tmp_srt.write_bytes(raw_bytes)
    try:
        sub_res = SubtitleResult.from_srt(tmp_srt)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"File SRT không hợp lệ: {exc}") from exc
    finally:
        tmp_srt.unlink(missing_ok=True)

    cues = []
    for idx, u in enumerate(sub_res.utterances, 1):
        cues.append(
            {
                "id": f"cue-{idx:04d}",
                "index": idx,
                "start_ms": int(u.start_time),
                "end_ms": max(int(u.start_time) + 400, int(u.end_time)),
                "source_text": u.text if target_field == "source_text" else "",
                "translated_text": u.text if target_field == "translated_text" else "",
                "speaker": "",
                "voice_type": proj.get("default_voice", "BV074_streaming"),
                "tts_file": None,
                "tts_audio_url": None,
                "tts_duration_ms": 0,
                "tts_speed": 1.0,
                "volume": 1.0,
            }
        )

    def _apply_import(fresh: Dict[str, Any]) -> None:
        fresh["cues"] = cues
        _invalidate_pacing_plan(fresh)

    proj = mutate_project(project_id, _apply_import)
    return {"project": proj, "imported_count": len(cues)}


class ImportSRTPathPayload(BaseModel):
    srt_path: str
    target_field: str = "source_text"  # "source_text" or "translated_text"


@app.post("/api/projects/{project_id}/import-srt-path")
def import_srt_from_path(project_id: str, payload: ImportSRTPathPayload) -> Dict[str, Any]:
    """Import file phụ đề .srt trực tiếp từ đường dẫn ổ cứng (Dành cho Desktop IPC / Electron)."""
    proj = load_project(project_id)
    p = Path(payload.srt_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"Không tìm thấy file SRT: {payload.srt_path}")

    try:
        sub_res = SubtitleResult.from_srt(p)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"File SRT không hợp lệ: {exc}") from exc

    cues = []
    for idx, u in enumerate(sub_res.utterances, 1):
        cues.append(
            {
                "id": f"cue-{idx:04d}",
                "index": idx,
                "start_ms": int(u.start_time),
                "end_ms": max(int(u.start_time) + 400, int(u.end_time)),
                "source_text": u.text if payload.target_field == "source_text" else "",
                "translated_text": u.text if payload.target_field == "translated_text" else "",
                "speaker": "",
                "voice_type": proj.get("default_voice", "BV074_streaming"),
                "tts_file": None,
                "tts_audio_url": None,
                "tts_duration_ms": 0,
                "tts_speed": 1.0,
                "volume": 1.0,
            }
        )

    def _apply_import_path(fresh: Dict[str, Any]) -> None:
        fresh["cues"] = cues
        _invalidate_pacing_plan(fresh)

    proj = mutate_project(project_id, _apply_import_path)
    return {"project": proj, "imported_count": len(cues)}


@app.get("/api/projects/{project_id}/export-srt")
def export_srt_file(project_id: str, mode: str = "vi"):
    proj = load_project(project_id)
    cues = sorted(proj.get("cues") or [], key=lambda c: int(c.get("start_ms", 0)))
    utterances = []
    for c in cues:
        zh = (c.get("source_text") or "").strip()
        vi = (c.get("translated_text") or "").strip()
        if mode == "zh":
            txt = zh or vi
        elif mode == "bilingual":
            txt = f"{vi}\n{zh}" if (vi and zh) else (vi or zh)
        else:
            txt = vi or zh
        if txt:
            utterances.append(
                Utterance(
                    text=txt,
                    start_time=int(c.get("start_ms", 0)),
                    end_time=int(c.get("end_ms", 0)),
                )
            )
    srt_text = SubtitleResult(utterances=utterances).to_srt()
    filename = f"{project_id}.{mode}.srt"
    return PlainTextResponse(
        content=srt_text,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/projects/{project_id}/extract-characters")
def extract_characters_endpoint(project_id: str, payload: ExtractCharsPayload) -> Dict[str, Any]:
    proj = load_project(project_id)
    settings = load_settings()
    keys = payload.api_keys or settings.get("gemini_api_keys") or []
    if payload.api_keys:
        save_settings({"gemini_api_keys": payload.api_keys, "default_model": payload.model})

    _start_job(project_id, "extract_chars", "👤 Đang quét tên nhân vật Hán-Việt chuẩn Quick Translator...", 100)
    try:
        _update_job(project_id, 35, 100, "Đang đối chiếu từ điển Names.txt (Quick Translator 2016) & Gemini...")
        res = gemini_svc.extract_characters_and_glossary(
            cues=proj.get("cues") or [],
            api_keys=keys,
            model=payload.model or proj.get("gemini_model", "gemini-3-flash-preview"),
            genre=payload.genre or proj.get("genre", "tien_hiep"),
            existing_glossary=proj.get("glossary") or [],
            series_key=proj.get("name", ""),
        )
        def _apply_chars(fresh: Dict[str, Any]) -> None:
            fresh["glossary"] = res["glossary"]
            fresh["cues"] = res["cues"]
            fresh["genre"] = watch_learn.genre_id(payload.genre, "auto")
            fresh["gemini_model"] = payload.model

        proj = mutate_project(project_id, _apply_chars)
        _finish_job(project_id)
        return {
            "project": proj,
            "source": res.get("source"),
            "warning": res.get("warning"),
        }
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/projects/{project_id}/recovery")
def list_recovery_points(project_id: str) -> Dict[str, Any]:
    load_project(project_id)
    return {"points": project_recovery.list_points(PROJECTS_DIR / project_id)}


@app.post("/api/projects/{project_id}/recovery/{point}")
def restore_project_copy(project_id: str, point: str) -> Dict[str, Any]:
    folder = PROJECTS_DIR / project_id
    with _get_project_lock(project_id):
        load_project(project_id)
        try:
            restored = project_recovery.restore_copy(folder, point, folder.parent, lambda stage, state:
                (stage / "project.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise HTTPException(409, f"Không thể khôi phục thành bản sao: {exc}") from exc
    return {"id": restored["id"], "name": restored["name"]}


@app.post("/api/projects/{project_id}/translate")
def translate_project_cues(project_id: str, payload: TranslatePayload) -> Dict[str, Any]:
    requested_mode = (payload.mode or "gemini").strip().lower()
    if requested_mode == "local":
        raise HTTPException(400, "AI Local đã tắt. Hãy chọn Gemini hoặc DeepSeek.")
    cloud_mode = "deepseek" if requested_mode in ("deepseek", "hybrid_deepseek") else "gemini"
    proj = load_project(project_id)
    settings = load_settings()
    keys = payload.api_keys or settings.get("gemini_api_keys") or []
    ds_keys = (
        [k.strip() for k in payload.deepseek_api_keys if k and k.strip()]
        if payload.deepseek_api_keys
        else (settings.get("deepseek_api_keys") or [])
    )
    ds_base_url = (payload.deepseek_base_url or settings.get("deepseek_base_url") or "https://api.deepseek.com/v1").strip()
    ds_model = (payload.deepseek_model or settings.get("deepseek_model") or "deepseek-flash").strip()

    settings_patch: Dict[str, Any] = {}
    if payload.api_keys:
        settings_patch["gemini_api_keys"] = payload.api_keys
        settings_patch["default_model"] = payload.model
    if payload.deepseek_api_keys:
        settings_patch["deepseek_api_keys"] = ds_keys
        settings_patch["deepseek_base_url"] = ds_base_url
        settings_patch["deepseek_model"] = ds_model
    if settings_patch:
        save_settings(settings_patch)

    cues_list = proj.get("cues") or []
    mode_label = (
        "🐋 Đang dịch phim bằng DeepSeek AI (Chuẩn Hán-Việt)..."
        if cloud_mode == "deepseek"
        else "✨ Đang dịch phim bằng Gemini AI (Chuẩn Hán-Việt)..."
    )
    _start_job(
        project_id,
        "translate",
        mode_label,
        max(1, len(cues_list)),
    )
    guarded_fields = ("cues", "glossary", "video_file", "name", "genre", "genre_tags",
                      "style_profile", "auto_context_bible", "gemini_model",
                      "translation_mode", "condense_for_dubbing")

    def translation_snapshot(project):
        cues = [{k: v for k, v in c.items() if v is not None} for c in project.get("cues") or []]
        return json.dumps([film_scope(project), cues, *(project.get(key) for key in guarded_fields[1:])],
                          ensure_ascii=False, sort_keys=True)

    expected = translation_snapshot(proj)

    def assert_current(fresh):
        if translation_snapshot(fresh) != expected:
            raise HTTPException(409, "Dự án đã đổi trong lúc dịch. Đã giữ chỉnh sửa mới; hãy chạy dịch lại.")

    def publish(apply):
        nonlocal expected
        def guarded_apply(fresh):
            assert_current(fresh)
            apply(fresh)
        saved = mutate_project(project_id, guarded_apply)
        expected = translation_snapshot(saved)
        return saved

    try:
        if not payload.skip_translated and any(c.get("translated_text") for c in cues_list):
            with _get_project_lock(project_id):
                # Use persisted state so the snapshot matches what would be overwritten.
                current = load_project(project_id)
                assert_current(current)
                project_recovery.snapshot(PROJECTS_DIR / project_id, current)
        last_ckpt_ts = [0.0]
        initial_text = {c['index']: c.get('translated_text') for c in cues_list}
        def invalidate_changed_voices(items):
            for cue in items:
                if initial_text.get(cue['index']) != cue.get('translated_text'):
                    film_names.reset_voice(cue)
                    cue.pop('name_approval', None)


        def _checkpoint_save(updated_cues: List[Dict[str, Any]], force: bool = False) -> None:
            invalidate_changed_voices(updated_cues)
            proj["cues"] = updated_cues
            now_ts = time.time()
            if force or (now_ts - last_ckpt_ts[0] >= 25.0):
                last_ckpt_ts[0] = now_ts
                publish(lambda fresh: fresh.__setitem__("cues", updated_cues))

        def _bible_save(bible_dict: Dict[str, Any], bucket: str) -> None:
            proj["auto_context_bible"] = bible_dict
            if bucket:
                proj["style_profile"] = bucket
            def _apply_bible(fresh: Dict[str, Any]) -> None:
                fresh["auto_context_bible"] = bible_dict
                if bucket:
                    fresh["style_profile"] = bucket
            publish(_apply_bible)

        scope = film_scope(proj)
        existing = {r['zh'] for r in knowledge_tm.name_rules(scope) if r['locked']}
        for entry in proj.get('glossary') or []:
            if (entry.get('role') == 'Từ điển QuickTranslator (Names2)' and entry.get('zh_name')
                    and entry.get('vi_name') and entry['zh_name'] not in existing):
                knowledge_tm.lock_name(scope, entry['zh_name'], entry['vi_name'])
        trans_res = gemini_svc.translate_cues(
            cues=proj.get("cues") or [],
            glossary=proj.get("glossary") or [],
            api_keys=keys,
            model=payload.model,
            genre=watch_learn.genre_id(payload.genre, "auto"),
            condense_for_dubbing=payload.condense_for_dubbing,
            mode=cloud_mode,
            classic_cloud=True,
            skip_translated=payload.skip_translated,
            checkpoint_callback=_checkpoint_save,
            bible_callback=_bible_save,
            progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
            cancel_check=lambda: _is_job_cancelled(project_id),
            stop_on_quota_exhausted=payload.stop_on_quota_exhausted,
            style_profile=payload.style_profile or proj.get("style_profile") or "",
            project_title=proj.get("name") or "",
            name_scope=film_scope(proj),
            watch_learn_enabled=True,
            genre_tags=proj.get("genre_tags") or [],
            auto_context_bible=proj.get("auto_context_bible"),
            deepseek_api_keys=ds_keys,
            deepseek_base_url=ds_base_url,
            deepseek_model=ds_model,
        )
        invalidate_changed_voices(trans_res["cues"])

        def _apply_trans(fresh: Dict[str, Any]) -> None:
            fresh["cues"] = trans_res["cues"]
            if trans_res.get("glossary") is not None:
                fresh["glossary"] = trans_res["glossary"]
            fresh["genre"] = payload.genre
            if trans_res.get("style_profile"):
                fresh["style_profile"] = trans_res["style_profile"]
            if trans_res.get("auto_context_bible"):
                fresh["auto_context_bible"] = trans_res["auto_context_bible"]
            fresh["gemini_model"] = payload.model
            fresh["translation_mode"] = cloud_mode
            fresh["condense_for_dubbing"] = payload.condense_for_dubbing

        proj = publish(_apply_trans)

        quota_paused = bool(trans_res.get("quota_paused"))
        quota_reset_seconds = int(trans_res.get("quota_reset_seconds") or 0)
        quota_message = trans_res.get("quota_message") or ""
        _finish_job(
            project_id,
            {
                "quota_paused": quota_paused,
                "quota_reset_seconds": quota_reset_seconds,
                "quota_message": quota_message,
            },
        )
        translated_cues_count = sum(
            1 for c in (proj.get("cues") or []) if (c.get("translated_text") or "").strip()
        )
        return {
            "project": proj,
            "engine": trans_res["engine"],
            "translated_cues": translated_cues_count,
            "cancelled": bool(trans_res.get("cancelled")),
            "failed_batches": int(trans_res.get("failed_batches", 0)),
            "auto_learned_count": trans_res.get("auto_learned_count", 0),
            "han_viet_fixes_count": trans_res.get("han_viet_fixes_count", 0),
            "quota_paused": quota_paused,
            "quota_reset_seconds": quota_reset_seconds,
            "quota_is_daily": bool(trans_res.get("quota_is_daily")),
            "quota_message": quota_message,
            "completed_cues": trans_res.get("completed_cues"),
            "total_cues": trans_res.get("total_cues"),
        }
    except HTTPException as exc:
        _finish_job(project_id, error=str(exc.detail))
        raise
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Lỗi dịch thuật Gemini: {exc}") from exc


def _name_review_required(cues):
    return HTTPException(
        status_code=409,
        detail={
            "code": "NAME_REVIEW_REQUIRED",
            "message": "Rà lại tên riêng trước khi tạo giọng đọc.",
            "pending_count": len(cues),
            "cue_ids": [c["id"] for c in cues[:30] if c.get("id")],
            "cue_indices": [c["index"] for c in cues[:30] if c.get("index") is not None],
        },
    )


@app.post("/api/projects/{project_id}/tts-cue")
def synthesize_single_cue(project_id: str, payload: SingleTTSPayload) -> Dict[str, Any]:
    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    cues = proj.get("cues") or []
    target_cue = next((c for c in cues if c["id"] == payload.cue_id), None)
    if not target_cue:
        raise HTTPException(status_code=404, detail="Không tìm thấy câu phụ đề")

    watched_fields = ("source_text", "translated_text", "name_approval", "voice_type",
                      "start_ms", "end_ms", "tts_file")
    expected_cue = tuple(target_cue.get(field) for field in watched_fields)
    expected_scope = film_scope(proj)
    if payload.text is not None:
        target_cue["translated_text"] = payload.text

    if film_names.pending(target_cue, _film_review_rules(film_scope(proj)))[0]:
        raise _name_review_required([target_cue])
    voice = payload.voice_type or proj.get("default_voice", "BV074_streaming")
    target_cue["voice_type"] = voice

    text_to_speak = (target_cue.get("translated_text") or target_cue.get("source_text") or "").strip()
    text_to_speak=normalize(text_to_speak,proj,target_cue)
    if not text_to_speak:
        raise HTTPException(status_code=400, detail="Câu phụ đề chưa có nội dung để đọc")

    target_idx = next((i for i, c in enumerate(cues) if c["id"] == payload.cue_id), -1)
    if target_idx >= 0 and target_idx + 1 < len(cues):
        next_start = int(cues[target_idx + 1]["start_ms"])
        slot_ms = max(400, min(int(target_cue["end_ms"]) - int(target_cue["start_ms"]) + 200, next_start - int(target_cue["start_ms"]) - 50))
    else:
        slot_ms = max(400, int(target_cue["end_ms"]) - int(target_cue["start_ms"]) + 400)

    rel_file = f"tts/cue_{target_cue['index']:04d}_{uuid.uuid4().hex}.mp3"
    out_path = proj_dir / rel_file

    try:
        res = capcut_svc.generate_tts_file(
            text=text_to_speak,
            voice_type=voice,
            output_path=out_path,
            target_slot_ms=slot_ms,
            auto_speed_fit=payload.auto_speed_fit,
            max_speed=1.38,
            hard_limit_slot=False,
            allow_edge_fallback=not (proj.get("studio") or {}).get("lockVoice", True),
        )
        if not tts_freshness.audio_present(proj_dir, rel_file) or int(res["duration_ms"]) <= 0:
            raise RuntimeError("File giọng đọc vừa tạo trống hoặc không hợp lệ.")
        old_file = target_cue.get("tts_file")
        cue_patch = {
            "translated_text": target_cue.get("translated_text"),
            "voice_type": voice,
            "tts_file": rel_file,
            "tts_audio_url": f"/api/projects/{project_id}/media/{rel_file}",
            "tts_duration_ms": res["duration_ms"],
            "tts_baked_duration_ms": res["duration_ms"],
            "tts_speed": res["applied_speed"],
            "tts_baked_speed": res["applied_speed"],
            "tts_playback_rate": 1.0,
            "tts_content_key": tts_freshness.content_key(text_to_speak, voice),
            "tts_timing_key": tts_freshness.timing_key(
                target_cue, tts_freshness.next_active_starts(cues)[target_idx], payload.auto_speed_fit),
            "tts_engine": res.get("engine", "capcut-tts-api"),
            "tts_legacy_edited": False,
            "tts_retry": False,
        }
        updated_cue_ref: List[Dict[str, Any]] = []

        def _apply_single_tts(fresh: Dict[str, Any]) -> None:
            fc = next((x for x in (fresh.get("cues") or []) if x.get("id") == payload.cue_id), None)
            if (fc is None or tuple(fc.get(field) for field in watched_fields) != expected_cue
                    or film_scope(fresh) != expected_scope):
                raise HTTPException(409, "Câu phụ đề đã thay đổi khi tạo giọng. Hãy tạo giọng lại.")
            if fc.get("translated_text") != cue_patch["translated_text"]:
                fc["translation_origin"] = "edited"
                fc.pop("translation_reason", None)
            fc.update(cue_patch)
            updated_cue_ref.append(fc)

        with _get_project_lock(project_id):
            proj = mutate_project(project_id, _apply_single_tts)
            if old_file and not any(c.get("tts_file") == old_file for c in proj.get("cues", [])):
                try:
                    _safe_resolve_under(proj_dir, old_file).unlink(missing_ok=True)
                except (OSError, HTTPException):
                    pass
        return {"project": proj, "cue": updated_cue_ref[0], "tts_info": res}
    except HTTPException:
        try:
            out_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except Exception as exc:
        try:
            out_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(status_code=500, detail=f"Lỗi tạo giọng CapCut TTS: {exc}") from exc


def _is_duplicate_tts_cue(first, second):
    gap_ms = int(second.get("start_ms", 0)) - int(first.get("end_ms", 0))
    lines = [(first.get(k) or "").strip() for k in ("source_text", "translated_text")]
    if gap_ms > 600 or not any(lines):
        return False
    if lines != [(second.get(k) or "").strip() for k in ("source_text", "translated_text")]:
        return False
    context = ("speaker", "listener", "scene_genre", "voice_type", "name_approval")
    return all((first.get(k) or "") == (second.get(k) or "") for k in context)


@app.post("/api/projects/{project_id}/tts-batch")
def synthesize_batch_cues(project_id: str, payload: BatchTTSPayload) -> Dict[str, Any]:
    from concurrent.futures import FIRST_COMPLETED, wait
    from backend.tab_context import ContextPool as ThreadPoolExecutor

    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    cues = proj.get("cues") or []
    glossary = proj.get("glossary") or []
    cfg = proj.get("studio") or {}
    from backend import sami
    mode = cfg.get("tts_engine") or ("capcut_only" if cfg.get("sami") is False else "auto_sami")
    if not sami.is_configured():
        if mode == "sami_only":
            raise HTTPException(400, "Chưa cấu hình SAMI")
        mode = "capcut_only"
    # Keep the selected narrator throughout batch synthesis and pacing.
    payload = payload.model_copy(update={"allow_edge_fallback": False})
    started=time.monotonic()
    batch_fields = ("cues", "glossary", "narration_mode", "default_voice", "auto_speed_fit", "pacing_plan")

    def signature(project):
        return json.dumps([film_scope(project), project.get("video_file"), project.get("studio"), project.get("genre"), project.get("style_profile"), project.get("genre_tags"),
                           *(project.get(key) for key in batch_fields)], sort_keys=True, ensure_ascii=False)

    def audio_paths(project):
        return {str(cue["tts_file"]) for cue in project.get("cues") or [] if cue.get("tts_file")}

    expected = signature(proj)
    original_audio = audio_paths(proj)
    generated_paths = set()
    publish_completed = False

    def assert_unchanged(fresh):
        if signature(fresh) != expected:
            raise HTTPException(409, "Timeline đã thay đổi trong lúc lồng tiếng. Đã giữ chỉnh sửa mới; hãy chạy lại.")

    def publish_progress():
        nonlocal expected
        def apply(fresh):
            assert_unchanged(fresh)
            for key in batch_fields:
                if key in proj:
                    fresh[key] = proj[key]
        saved = mutate_project(project_id, apply)
        expected = signature(saved)
        return saved

    old_plan = proj.get("pacing_plan") or {}
    pacing_options = {
        "base_speed": max(1.0, min(1.25, float(payload.base_speed))),
        "enable_video_slowdown": bool(payload.enable_video_slowdown),
    }
    pacing_options_changed = bool(old_plan) and old_plan.get("requested_config") != pacing_options

    single_voice = payload.default_voice or proj.get("default_voice", "BV074_streaming")
    proj["narration_mode"] = "single_narrator"
    proj["default_voice"] = single_voice
    proj["auto_speed_fit"] = payload.auto_speed_fit
    if not payload.auto_speed_fit:
        _invalidate_pacing_plan(proj)

    # Unify all glossary characters to the single narrator voice
    if glossary:
        for g in glossary:
            g["voice_type"] = single_voice
        proj["glossary"] = glossary

    rules = _film_review_rules(film_scope(proj))
    pending = [c for c in cues if film_names.pending(c, rules)[0]]
    if pending:
        raise _name_review_required(pending)
    # Merge adjacent duplicate STT cues ONLY when they are truly contiguous (gap <= 600ms)
    i = 0
    while not (payload.skip_existing or payload.only_needed) and i < len(cues) - 1:
        c1, c2 = cues[i], cues[i + 1]
        if _is_duplicate_tts_cue(c1, c2):
            c1["end_ms"] = max(c1["end_ms"], c2["end_ms"])
            if not c1.get("tts_file") and c2.get("tts_file"):
                c1["tts_file"] = c2.get("tts_file")
                c1["tts_audio_url"] = c2.get("tts_audio_url")
                c1["tts_duration_ms"] = c2.get("tts_duration_ms")
                c1["tts_speed"] = c2.get("tts_speed")
            cues.pop(i + 1)
        else:
            i += 1
    for idx, c in enumerate(cues, 1):
        c["index"] = idx

    has_any_translation = any((c.get("translated_text") or "").strip() for c in cues)
    skipped_existing_count = 0
    untranslated_skipped = 0
    tasks = []
    recalibrate = set()
    status_counts: Dict[str, int] = {}
    failed_cues = []
    next_starts = tts_freshness.next_active_starts(cues)
    for idx, c in enumerate(cues):
        if c.get("is_merged_duplicate"):
            continue
        tr_text = (c.get("translated_text") or "").strip()
        src_text = (c.get("source_text") or "").strip()
        if not tr_text:
            is_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in src_text)
            if has_any_translation and is_cjk:
                untranslated_skipped += 1
                continue
        text_to_speak = normalize(tr_text or src_text,proj,c)
        if not text_to_speak:
            continue

        next_start = next_starts[idx]
        fit_key = tts_freshness.timing_key(c, next_start, payload.auto_speed_fit)
        status = tts_freshness.status(c, proj_dir, text_to_speak, single_voice,
                                      allow_edge=payload.allow_edge_fallback, timing=fit_key)
        if status == "unverified" and text_to_speak != (tr_text or src_text):
            status = "stale"
        status_counts[status] = status_counts.get(status, 0) + 1
        if payload.skip_existing or payload.only_needed:
            if status in ("current", "unverified", "timing"):
                if payload.auto_speed_fit and (status == "timing" or pacing_options_changed):
                    recalibrate.add(c["id"])
                skipped_existing_count += 1
                continue

        voice = single_voice
        slot_end = int(next_start) if next_start is not None else int(c["end_ms"]) + 800
        slot_ms = max(400, slot_end - int(c["start_ms"]) - 40)
        ext = "wav" if payload.auto_speed_fit else "mp3"
        rel_file = f"tts/cue_{c['index']:04d}_{uuid.uuid4().hex}.{ext}"
        out_path = proj_dir / rel_file
        generated_paths.add(rel_file)
        tasks.append((idx, c, text_to_speak, voice, out_path, rel_file, slot_ms))

    total_tasks = max(1, len(tasks))
    max_workers = 6
    use_global_pacing = bool(payload.auto_speed_fit)
    _start_job(project_id, "tts", f"🎙️ Đang chuẩn bị lồng tiếng tự động · {len(tasks)} câu...", total_tasks)

    from backend.capcut_service import TTSWorkerPool
    from backend.pacing_engine import PacingConfig, solve_pacing

    # Per-batch deduplication cache for identical (normalized_text, voice_type) -> (cached_path, raw_dur, dur, speed, engine)
    tts_dedup_lock = threading.Lock()
    tts_dedup_cache: Dict[Tuple[str, str], Tuple[Path, int, int, float, str]] = {}

    def _run_one_tts(pool_inst: TTSWorkerPool, task_tuple):
        idx, c, text_to_speak, voice, out_path, rel_file, slot_ms = task_tuple
        try:
            cancellation.check_cancelled()
            # Match the actual text heard by the provider, including meaningful casing.
            spoken_key = tts_freshness.spoken(text_to_speak)
            dedup_key = (spoken_key, str(voice or ""))
            cached_hit = None
            if use_global_pacing and dedup_key[0]:
                with tts_dedup_lock:
                    cand_hit = tts_dedup_cache.get(dedup_key)
                    if cand_hit and cand_hit[0].is_file():
                        cached_hit = cand_hit
            if cached_hit is not None:
                src_cached, c_raw_dur, c_dur, c_spd, c_eng = cached_hit
                out_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_cached, out_path)
                res = {
                    "audio_path": str(out_path),
                    "raw_duration_ms": c_raw_dur,
                    "duration_ms": c_dur,
                    "applied_speed": c_spd,
                    "engine": f"{c_eng} (cache)",
                }
            else:
                res = pool_inst.submit(
                    output_path=out_path,
                    text=text_to_speak,
                    voice_type=voice,
                    target_slot_ms=slot_ms,
                    auto_speed_fit=payload.auto_speed_fit,
                    max_speed=1.38,
                    hard_limit_slot=False,
                    trim_silence=True,
                    raw_only=use_global_pacing,
                    allow_edge_fallback=payload.allow_edge_fallback,
                )
                if use_global_pacing and dedup_key[0] and out_path.is_file():
                    with tts_dedup_lock:
                        tts_dedup_cache.setdefault(
                            dedup_key,
                            (
                                out_path,
                                int(res.get("raw_duration_ms", res["duration_ms"])),
                                int(res["duration_ms"]),
                                float(res["applied_speed"]),
                                str(res.get("engine", "capcut-tts-api")),
                            ),
                        )
            cancellation.check_cancelled()
            if not tts_freshness.audio_present(proj_dir, rel_file) or int(res["duration_ms"]) <= 0:
                raise RuntimeError("File giọng đọc vừa tạo trống hoặc không hợp lệ.")
            engine = res.get("engine", "capcut-tts-api")
            patch: Dict[str, Any] = {
                "tts_file": rel_file,
                "tts_audio_url": f"/api/projects/{project_id}/media/{rel_file}",
                "tts_duration_ms": res["duration_ms"],
                "tts_raw_trimmed_ms": res["duration_ms"] if use_global_pacing else res.get("raw_duration_ms", res["duration_ms"]),
                "tts_baked_duration_ms": res["duration_ms"],
                "tts_speed": res["applied_speed"],
                "tts_baked_speed": res["applied_speed"],
                "tts_playback_rate": 1.0,
                "tts_engine": engine,
                "voice_type": voice,
                "tts_content_key": tts_freshness.content_key(text_to_speak, voice),
                "tts_timing_key": tts_freshness.timing_key(c, next_starts[idx], payload.auto_speed_fit),
                "tts_legacy_edited": False,
                "tts_retry": False,
            }
            if c.get("orig_start_ms") is None:
                patch["orig_start_ms"] = int(c["start_ms"])
            if c.get("orig_end_ms") is None:
                patch["orig_end_ms"] = int(c["end_ms"])
            status = "fallback" if "edge-tts" in str(engine) else "ok"
            return (status, c, patch)
        except cancellation.TaskCancelled:
            out_path.unlink(missing_ok=True)
            return ("cancelled", c, None)
        except Exception as err:
            import logging
            logging.error(f"[TTS Error] Không thể tạo audio cho câu #{c.get('index')}: {err}")
            return ("failed", c, None)

    sami_count = 0
    generated_count = 0
    failed_count = 0
    fallback_count = 0
    done_count = 0
    try:
        if tasks:
            from backend.capcut_service import (
                TTSWorkerPool as _RealTTSWorkerPool,
                sanitize_vietnamese_tts_text,
            )
            from backend.capcut_tts_native import AUTO_BATCH_LIMIT, DEFAULT_BATCH_SIZE, batches

            use_multicue_batch = (
                (len(tasks) >= 2 or mode != "capcut_only")
                and TTSWorkerPool is _RealTTSWorkerPool
                and getattr(TTSWorkerPool.submit, "__qualname__", "") == "TTSWorkerPool.submit"
                and isinstance(cancellation.subprocess.Popen, type)
                and os.environ.get("CW_DISABLE_MULTICUE_TTS", "").strip() not in {"1", "true", "yes"}
            )

            if mode == "sami_only" and not use_multicue_batch:
                raise HTTPException(400, "Bộ điều phối SAMI đã bị tắt.")
            wave_label = "Từng câu"

            def show_progress():
                elapsed = max(1, time.monotonic() - started)
                pct = round(done_count / total_tasks * (85 if payload.auto_speed_fit else 100))
                eta = (total_tasks - done_count) * elapsed / max(1, done_count)
                speed = f" · {60 * done_count / elapsed:.1f} câu/phút · còn {eta:.0f}s" if done_count else ""
                _update_job(
                    project_id, pct, 100,
                    f"🎙️ {wave_label} · {generated_count}/{total_tasks} câu{speed} · SAMI: {sami_count} · CapCut: {generated_count - sami_count} · {failed_count} lỗi",
                )

            def report_wave(width, count):
                nonlocal wave_label
                wave_label = "Từng câu" if count == 1 and width == 1 else f"{width}/{AUTO_BATCH_LIMIT} batch · tối đa {count} câu/lượt"
                if mode != "capcut_only":
                    wave_label = (f"SAMI · tối đa {width} luồng" if width
                                  else f"CapCut dự phòng · {count} câu")
                show_progress()

            if use_multicue_batch:
                # Group tasks by voice so each CapCut SSML batch uses a single consistent voice & cached resource_id
                cancel_fn = lambda: _is_job_cancelled(project_id)
                batch_size = max(1, min(25, int(os.environ.get("CW_TTS_BATCH_SIZE", str(DEFAULT_BATCH_SIZE)))))
                voice_groups: Dict[str, List[Any]] = {}
                for t in tasks:
                    voice_groups.setdefault(str(t[3]), []).append(t)

                def _build_patch(task_tuple, res_dict):
                    idx_t, c_t, txt_t, v_t, _, rel_t, _ = task_tuple
                    engine_t = res_dict.get("engine", "capcut-tts-api")
                    p_t: Dict[str, Any] = {
                        "tts_file": rel_t,
                        "tts_audio_url": f"/api/projects/{project_id}/media/{rel_t}",
                        "tts_duration_ms": res_dict["duration_ms"],
                        "tts_raw_trimmed_ms": res_dict["duration_ms"] if use_global_pacing else res_dict.get("raw_duration_ms", res_dict["duration_ms"]),
                        "tts_baked_duration_ms": res_dict["duration_ms"],
                        "tts_speed": res_dict["applied_speed"],
                        "tts_baked_speed": res_dict["applied_speed"],
                        "tts_playback_rate": 1.0,
                        "tts_engine": engine_t,
                        "voice_type": v_t,
                        "tts_content_key": tts_freshness.content_key(txt_t, v_t),
                        "tts_timing_key": tts_freshness.timing_key(c_t, next_starts[idx_t], payload.auto_speed_fit),
                        "tts_legacy_edited": False,
                        "tts_retry": False,
                    }
                    if c_t.get("orig_start_ms") is None:
                        p_t["orig_start_ms"] = int(c_t["start_ms"])
                    if c_t.get("orig_end_ms") is None:
                        p_t["orig_end_ms"] = int(c_t["end_ms"])
                    return p_t

                with ThreadPoolExecutor(max_workers=max_workers) as dl_pool:
                    for v_key, v_tasks in voice_groups.items():
                        if _is_job_cancelled(project_id):
                            break
                        resolved_voice, resolved_res_id = capcut_svc._resolve_voice_cached(v_key)
                        # Deduplicate identical spoken texts before sending to CapCut
                        unique_items: List[Dict[str, Any]] = []
                        dup_map: Dict[Tuple[str, str], List[Any]] = {}
                        for t in v_tasks:
                            idx_t, c_t, txt_t, v_t, out_t, rel_t, slot_t = t
                            spoken_key = tts_freshness.spoken(txt_t)
                            dkey = (spoken_key, v_t)
                            if use_global_pacing and spoken_key and dkey in dup_map:
                                dup_map[dkey].append(t)
                                continue
                            clean_t = sanitize_vietnamese_tts_text(re.sub(r"\s+", " ", txt_t).strip())
                            if not clean_t:
                                continue
                            if use_global_pacing and spoken_key:
                                dup_map[dkey] = [t]
                            unique_items.append({
                                "index": c_t.get("index", idx_t + 1), "task": t,
                                "clean_text": clean_t, "dedup_key": dkey,
                            })

                        for chunk, pairs in batches(
                            unique_items, batch_size, None, resolved_voice, resolved_res_id,
                            cancel_fn, tts_mode=mode, on_wave=report_wave,
                        ):
                            if _is_job_cancelled(project_id):
                                break
                            matched_ids = {id(it["task"][1]) for it, _ in pairs}
                            missing_items = [it for it in chunk if id(it["task"][1]) not in matched_ids]

                            def _dl_one(it_art):
                                it_x, art_x = it_art
                                t_x = it_x["task"]
                                _, c_x, _, _, out_x, rel_x, slot_x = t_x
                                try:
                                    cancellation.check_cancelled(cancel_fn)
                                    r_x = capcut_svc.process_multicue_artifact(
                                        art_x,
                                        out_x,
                                        target_slot_ms=slot_x,
                                        auto_speed_fit=payload.auto_speed_fit,
                                        max_speed=1.38,
                                        trim_silence=use_global_pacing or not art_x.get("mp3"),
                                        raw_only=use_global_pacing,
                                    )
                                    if not tts_freshness.audio_present(proj_dir, rel_x) or int(r_x["duration_ms"]) <= 0:
                                        raise RuntimeError("File giọng đọc vừa tạo trống hoặc không hợp lệ.")
                                    return (it_x, r_x, None)
                                except cancellation.TaskCancelled:
                                    out_x.unlink(missing_ok=True)
                                    return (it_x, None, "cancelled")
                                except Exception as ex_x:
                                    out_x.unlink(missing_ok=True)
                                    from backend.capcut_tts_native import is_rate_limit_error, defer_requests
                                    if is_rate_limit_error(ex_x):
                                        defer_requests(ex_x, 0)
                                        return (it_x, None, "limited")
                                    return (it_x, None, str(ex_x))

                            # Retry a failed transfer once, using the same audio URL.
                            def download(pair):
                                result = _dl_one(pair)
                                if result[1] is None and result[2] not in ("cancelled", "limited"):
                                    cancellation.check_cancelled(cancel_fn)
                                    return _dl_one(pair)
                                return result

                            dl_futs = [dl_pool.submit(download, p) for p in pairs]
                            for f in dl_futs:
                                it_x, r_x, err_x = f.result()
                                t_x = it_x["task"]
                                c_x = t_x[1]
                                dkey_x = it_x["dedup_key"]
                                siblings = dup_map.get(dkey_x, [t_x]) if (use_global_pacing and dkey_x[0]) else [t_x]
                                if r_x is not None:
                                    c_x.update(_build_patch(t_x, r_x))
                                    if r_x.get("engine") == "sami":
                                        sami_count += len(siblings)
                                    generated_count += 1
                                    done_count += 1
                                    # Copy cached audio to duplicate cues in the same batch
                                    src_wav = t_x[4]
                                    for sib in siblings[1:]:
                                        _, sib_c, _, _, sib_out, _, _ = sib
                                        sib_out.parent.mkdir(parents=True, exist_ok=True)
                                        shutil.copy2(src_wav, sib_out)
                                        sib_res = dict(r_x, audio_path=str(sib_out),
                                                       engine=f"{r_x.get('engine', 'capcut-tts-api')} (cache)")
                                        sib_c.update(_build_patch(sib, sib_res))
                                        generated_count += 1
                                        done_count += 1
                                elif err_x != "cancelled":
                                    for sib in siblings:
                                        sib_c = sib[1]
                                        sib_c["tts_retry"] = True
                                        failed_cues.append({"id": sib_c["id"], "index": sib_c.get("index")})
                                        failed_count += 1
                                        done_count += 1

                            for m_it in missing_items:
                                t_m = m_it["task"]
                                dkey_m = m_it["dedup_key"]
                                siblings = dup_map.get(dkey_m, [t_m]) if (use_global_pacing and dkey_m[0]) else [t_m]
                                for sib in siblings:
                                    sib_c = sib[1]
                                    sib_c["tts_retry"] = True
                                    failed_cues.append({"id": sib_c["id"], "index": sib_c.get("index")})
                                    failed_count += 1
                                    done_count += 1

                            show_progress()
                            publish_progress()
            else:
                with TTSWorkerPool(max_workers=max_workers, cancel_check=lambda: _is_job_cancelled(project_id)) as tts_pool:
                    with ThreadPoolExecutor(max_workers=max_workers) as pool:
                        task_iter = iter(tasks)
                        in_flight = set()
                        # Keep a continuous pipeline of up to max_workers * 2 futures so slow cues never stall fast ones
                        for _ in range(min(len(tasks), max_workers * 2)):
                            in_flight.add(pool.submit(_run_one_tts, tts_pool, next(task_iter)))

                        while in_flight:
                            if _is_job_cancelled(project_id):
                                for future in in_flight:
                                    future.cancel()
                                break
                            done_futs, in_flight = wait(in_flight, timeout=.15, return_when=FIRST_COMPLETED)
                            if not done_futs:
                                continue
                            for fut in done_futs:
                                status, cue_ref, cue_patch = fut.result()
                                if cue_patch:
                                    cue_ref.update(cue_patch)
                                done_count += 1
                                if status == "ok":
                                    generated_count += 1
                                elif status == "fallback":
                                    generated_count += 1
                                    fallback_count += 1
                                elif status == "failed":
                                    cue_ref["tts_retry"] = True
                                    failed_cues.append({"id": cue_ref["id"], "index": cue_ref.get("index")})
                                    failed_count += 1

                                if not _is_job_cancelled(project_id):
                                    nxt = next(task_iter, None)
                                    if nxt is not None:
                                        in_flight.add(pool.submit(_run_one_tts, tts_pool, nxt))

                            show_progress()
                            if len(tasks) <= 5 or done_count % 20 == 0:
                                publish_progress()

                            if _is_job_cancelled(project_id):
                                break

        overlaps_fixed_count = 0
        pacing_summary: Optional[Dict[str, Any]] = None
        if payload.auto_speed_fit and (generated_count or recalibrate) and not _is_job_cancelled(project_id):
            assert_unchanged(load_project(project_id))
            _update_job(
                project_id,
                86,
                100,
                "🎚️ Đang đồng bộ tốc độ đọc toàn phim & phân bổ khoảng trống...",
            )
            try:
                vid_path = proj_dir / (proj.get("video_file") or "")
                total_vid_ms = int(proj.get("duration_ms") or 0)
                if total_vid_ms <= 0 and vid_path.is_file():
                    total_vid_ms = get_media_duration_ms(vid_path) or 0
                if total_vid_ms <= 0 and cues:
                    total_vid_ms = max(int(c.get("end_ms") or 0) for c in cues) + 500

                plan = solve_pacing(
                    cues,
                    total_video_ms=total_vid_ms,
                    config=PacingConfig(**pacing_options),
                )
                cue_plans = plan.get("cue_plans") or {}
                to_stretch = []
                for c in cues:
                    cid = int(c.get("index") or 0)
                    cp = cue_plans.get(cid)
                    if not cp:
                        continue
                    c["orig_start_ms"] = cp["orig_start_ms"]
                    c["orig_end_ms"] = cp["orig_end_ms"]
                    c["start_ms"] = cp["shifted_start_ms"]
                    c["end_ms"] = max(int(c.get("end_ms") or 0), c["start_ms"] + 200)
                    c["over_speed"] = bool(cp.get("over_speed"))
                    target_spd = float(cp["voice_speed"])
                    cur_baked = float(c.get("tts_baked_speed") or 1.0)
                    # Keep pristine 24kHz WAV directly when speed is already ~1.0x (enables 0ms WAV fast-path in Render!)
                    if c.get("tts_file") and abs(target_spd - cur_baked) > 0.015:
                        to_stretch.append((c, target_spd, cur_baked))

                def _apply_one_speed(item):
                    c_obj, tgt_spd, cur_spd = item
                    old_rel = c_obj.get("tts_file")
                    old_p = proj_dir / old_rel if old_rel else None
                    if not old_p or not old_p.exists():
                        return False
                    rel_factor = tgt_spd / cur_spd if cur_spd > 0 else tgt_spd
                    if abs(rel_factor - 1.0) <= 0.015:
                        return False
                    new_rel = f"tts/cue_{c_obj['index']:04d}_{uuid.uuid4().hex}.mp3"
                    new_p = proj_dir / new_rel
                    generated_paths.add(new_rel)
                    CapCutService._normalize_and_resample_audio(
                        in_path=old_p,
                        out_path=new_p,
                        speed=rel_factor,
                        sample_rate=24000,
                        raw_duration_ms=int(c_obj.get("tts_duration_ms") or 0),
                        trim_silence=False,
                        normalize=False,
                    )
                    new_dur = get_media_duration_ms(new_p) or int((c_obj.get("tts_duration_ms") or 0) / rel_factor)
                    c_obj["tts_file"] = new_rel
                    c_obj["tts_audio_url"] = f"/api/projects/{project_id}/media/{new_rel}"
                    c_obj["tts_duration_ms"] = new_dur
                    c_obj["tts_baked_duration_ms"] = new_dur
                    c_obj["tts_speed"] = round(tgt_spd, 2)
                    c_obj["tts_baked_speed"] = round(tgt_spd, 2)
                    c_obj["tts_playback_rate"] = 1.0
                    return True

                if to_stretch:
                    tot_s = len(to_stretch)
                    done_s = 0
                    with ThreadPoolExecutor(max_workers=max_workers) as stretch_pool:
                        futs_s = [stretch_pool.submit(_apply_one_speed, it) for it in to_stretch]
                        from concurrent.futures import as_completed as _as_comp
                        for fut_s in _as_comp(futs_s):
                            if fut_s.result():
                                overlaps_fixed_count += 1
                            done_s += 1
                            if done_s % 10 == 0 or done_s == tot_s:
                                pct_s = 86 + int(round((done_s / max(1, tot_s)) * 13))
                                _update_job(
                                    project_id,
                                    pct_s,
                                    100,
                                    f"🎚️ Đang đồng bộ tốc độ đọc: {done_s}/{tot_s} câu...",
                                )

                proj["pacing_plan"] = {
                    "enabled": bool(plan.get("enabled")),
                    "segments": plan.get("segments") or [],
                    "total_orig_ms": plan.get("total_orig_ms"),
                    "total_render_ms": plan.get("total_render_ms"),
                    "slow_segment_count": plan.get("slow_segment_count", 0),
                    "over_speed_count": plan.get("over_speed_count", 0),
                }
                for cue, next_start in zip(cues, tts_freshness.next_active_starts(cues)):
                    if cue.get("tts_content_key") and not cue.get("tts_retry") and (
                        cue["id"] in recalibrate or cue.get("tts_file") in generated_paths
                        or (cue.get("tts_timing_key") or [None])[-1] is True
                    ):
                        cue["tts_timing_key"] = tts_freshness.timing_key(cue, next_start, True)
                pacing_summary = {
                    "slow_segment_count": plan.get("slow_segment_count", 0),
                    "over_speed_count": plan.get("over_speed_count", 0),
                    "total_render_ms": plan.get("total_render_ms"),
                }
            except Exception as pace_exc:
                print(f"[TTSBatch] Fallback sang auto fix-overlaps do lỗi pacing: {pace_exc}")
                try:
                    overlaps_fixed_count = _fix_tts_overlaps_inplace(project_id, proj, keep_previous=True, on_output=generated_paths.add)
                except Exception:
                    pass

        if not (tab_context.CURRENT.get() or {}).get("closed"):
            proj = publish_progress()
            publish_completed = True
        _finish_job(project_id, extra={"detail": f"✅ Hoàn tất lồng tiếng {generated_count} câu (SAMI: {sami_count} · CapCut: {generated_count - sami_count} · lỗi: {failed_count})."})
        return {
            "project": proj,
            "cancelled": _is_job_cancelled(project_id),
            "generated_count": generated_count,
            "failed_count": failed_count,
            "sami_count": sami_count,
            "capcut_count": generated_count - sami_count,
            "failed_cues": sorted(failed_cues, key=lambda c: c["index"]),
            "status_counts": status_counts,
            "fallback_count": fallback_count,
            "skipped_existing_count": skipped_existing_count,
            "untranslated_skipped": untranslated_skipped,
            "overlaps_fixed_count": overlaps_fixed_count,
            "pacing": pacing_summary,
        }
    except cancellation.TaskCancelled:
        try:
            if not (tab_context.CURRENT.get() or {}).get("closed"):
                proj = publish_progress()
                publish_completed = True
        except HTTPException as exc:
            _finish_job(project_id, error=str(exc.detail))
            raise
        _finish_job(project_id)
        return {"project": proj, "cancelled": True, "generated_count": generated_count}
    except HTTPException as exc:
        _finish_job(project_id, error=str(exc.detail))
        raise
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Lỗi tạo TTS hàng loạt: {exc}") from exc
    finally:
        try:
            with _get_project_lock(project_id):
                still_used = audio_paths(load_project(project_id))
                cleanup = generated_paths | (original_audio if publish_completed else set())
                for rel in cleanup - still_used:
                    try:
                        _safe_resolve_under(proj_dir, rel).unlink(missing_ok=True)
                    except (OSError, HTTPException):
                        pass
        except (OSError, ValueError, HTTPException):
            logging.getLogger(__name__).warning("Could not clean unused TTS artifacts for %s", project_id)


def _fix_tts_overlaps_inplace(project_id: str, proj: Dict[str, Any], *,
                              keep_previous: bool = False, on_output: Optional[Callable[[str], None]] = None) -> int:
    """
    Detect overlapping/colliding TTS audio and automatically re-fit speeds and soft-fade tails
    so that 100% of speech cues fit neatly on the timeline without bleeding into each other.
    Mutates `proj` in-place and returns the number of fixed cues/merges.
    """
    proj_dir = PROJECTS_DIR / project_id
    cues = proj.get("cues") or []
    fixed_count = 0
    voice = proj.get("default_voice", "BV074_streaming")

    # 1. First, detect and properly merge adjacent duplicate STT cues (only if contiguous <= 600ms)
    i = 0
    while i < len(cues) - 1:
        c1, c2 = cues[i], cues[i + 1]
        if _is_duplicate_tts_cue(c1, c2):
            c1["end_ms"] = max(c1["end_ms"], c2["end_ms"])
            if (c2.get("tts_duration_ms") or 0) > (c1.get("tts_duration_ms") or 0):
                c1["tts_duration_ms"] = c2["tts_duration_ms"]
                c1["tts_file"] = c2.get("tts_file") or c1.get("tts_file")
                c1["tts_audio_url"] = c2.get("tts_audio_url") or c1.get("tts_audio_url")
                c1["tts_speed"] = c2.get("tts_speed") or c1.get("tts_speed")
            cues.pop(i + 1)
            fixed_count += 1
        else:
            i += 1

    for idx, c in enumerate(cues, 1):
        c["index"] = idx

    for idx, c in enumerate(cues):
        if c.get("is_merged_duplicate"):
            continue

        # Find next active speech cue start time
        next_start = None
        for j in range(idx + 1, len(cues)):
            if not cues[j].get("is_merged_duplicate"):
                next_start = int(cues[j]["start_ms"])
                break
        if next_start is None:
            next_start = int(c["end_ms"]) + 800

        slot_ms = max(400, next_start - int(c["start_ms"]) - 40)
        cur_dur = c.get("tts_duration_ms") or 0
        is_overflow = cur_dur > (next_start - int(c["start_ms"]) - 10)

        if not is_overflow or not c.get("tts_file"):
            continue

        old_rel = c.get("tts_file")
        old_path = (proj_dir / old_rel) if old_rel else None
        rel_file = f"tts/cue_{c['index']:04d}_{uuid.uuid4().hex}.mp3"
        out_path = proj_dir / rel_file
        if on_output is not None:
            on_output(rel_file)

        # 1. If audio file exists on disk, fast-reprocess locally using FFmpeg in 0.05s without network!
        if old_path and old_path.exists():
            try:
                ratio = cur_dur / float(slot_ms)
                cur_speed = float(c.get("tts_speed") or 1.0)
                max_allowed = 1.65 if slot_ms <= 3000 else 1.45
                max_add = max_allowed / cur_speed if cur_speed < max_allowed else 1.0
                speed_factor = min(max(ratio, 1.02), max_add)
                if speed_factor <= 1.01:
                    continue

                CapCutService._normalize_and_resample_audio(
                    in_path=old_path,
                    out_path=out_path,
                    speed=speed_factor,
                    sample_rate=24000,
                    target_slot_ms=slot_ms,
                    raw_duration_ms=cur_dur,
                )
                if not keep_previous and old_path != out_path and old_path.exists():
                    try:
                        old_path.unlink()
                    except Exception:
                        pass
                new_dur = get_media_duration_ms(out_path) or slot_ms
                c["tts_file"] = rel_file
                c["tts_audio_url"] = f"/api/projects/{project_id}/media/{rel_file}"
                c["tts_duration_ms"] = new_dur
                c["tts_speed"] = round(cur_speed * speed_factor, 2)
                fixed_count += 1
                continue
            except Exception:
                pass

        # 2. Fallback to generating fresh TTS audio from CapCut
        text_to_speak = normalize(tts_freshness.cue_text(c),proj,c)
        if not text_to_speak:
            continue
        try:
            res = generate_tts_cancellable(
                cancel_check=lambda: _is_job_cancelled(project_id),
                text=text_to_speak,
                voice_type=c.get("voice_type") or voice,
                output_path=out_path,
                target_slot_ms=slot_ms,
                auto_speed_fit=True,
                max_speed=1.38,
                hard_limit_slot=False,
                allow_edge_fallback=False,
            )
            if not keep_previous and old_path and old_path != out_path and old_path.exists():
                try:
                    old_path.unlink()
                except Exception:
                    pass
            c["tts_file"] = rel_file
            c["tts_audio_url"] = f"/api/projects/{project_id}/media/{rel_file}"
            c["tts_duration_ms"] = res["duration_ms"]
            c["tts_baked_duration_ms"] = res["duration_ms"]
            c["tts_speed"] = res["applied_speed"]
            c["tts_baked_speed"] = res["applied_speed"]
            c["tts_playback_rate"] = 1.0
            fixed_count += 1
        except Exception:
            pass

    return fixed_count


@app.post("/api/projects/{project_id}/fix-overlaps")
def fix_tts_overlaps_endpoint(project_id: str) -> Dict[str, Any]:
    """
    Detect overlapping/colliding TTS audio and automatically re-fit speeds and soft-fade tails
    so that 100% of speech cues fit neatly on the timeline without bleeding into each other!
    """
    proj = load_project(project_id)
    _start_job(project_id, "fix_overlaps", "🛡️ Đang quét & khử chồng âm các câu bị tràn...", 100)
    try:
        _update_job(project_id, 30, 100, "Đang kiểm tra độ dài và căn chỉnh tốc độ từng câu...")
        fixed_count = _fix_tts_overlaps_inplace(project_id, proj)

        def _apply_overlaps(fresh: Dict[str, Any]) -> None:
            fresh["cues"] = proj.get("cues") or []
            if "pacing_plan" in proj:
                fresh["pacing_plan"] = proj["pacing_plan"]

        proj = mutate_project(project_id, _apply_overlaps)
        _update_job(project_id, 100, 100, f"Đã xử lý xong {fixed_count} câu bị tràn.")
        _finish_job(project_id)
        return {"project": proj, "fixed_count": fixed_count}
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise


@app.post("/api/projects/{project_id}/merge-speaker-cues")
def merge_same_speaker_cues_endpoint(project_id: str) -> Dict[str, Any]:
    """
    Automatically merge fragmented adjacent speech cues spoken by the same character
    (e.g. phrases split with 0-250ms pauses) into complete, natural sentences.
    Eliminates speech clipping and inter-cue collisions.
    """
    proj = load_project(project_id)
    _start_job(project_id, "merge_speakers", "🔗 Đang gộp câu cùng nhân vật...", 100)
    try:
        cues = proj.get("cues") or []
        total_initial = max(1, len(cues))
        _update_job(project_id, 20, 100, f"Đang rà soát {len(cues)} câu thoại...")
        merged_count = 0
        i = 0
        while i < len(cues) - 1:
            c1, c2 = cues[i], cues[i + 1]
            spk1 = (c1.get("speaker") or "").strip()
            spk2 = (c2.get("speaker") or "").strip()
            gap = c2["start_ms"] - c1["end_ms"]
            total_dur = c2["end_ms"] - c1["start_ms"]

            # Merge if same speaker and small gap and total length is manageable
            if spk1 and spk1 == spk2 and gap <= 250 and total_dur <= 5500:
                c1["end_ms"] = max(c1["end_ms"], c2["end_ms"])
                j_zh = "" if any("\u4e00" <= ch <= "\u9fff" for ch in (c1.get("source_text","") + c2.get("source_text",""))) else " "
                c1["source_text"] = f"{c1.get('source_text','').strip()}{j_zh}{c2.get('source_text','').strip()}".strip()
                c1["translated_text"] = f"{c1.get('translated_text','').strip()} {c2.get('translated_text','').strip()}".strip()
                for orphan_rel in (c1.get("tts_file"), c2.get("tts_file")):
                    if orphan_rel:
                        try:
                            orphan_p = _safe_resolve_under(PROJECTS_DIR / project_id, orphan_rel)
                            if orphan_p.is_file():
                                orphan_p.unlink()
                        except Exception:
                            pass
                c1["tts_file"] = None
                c1["tts_audio_url"] = None
                c1["tts_duration_ms"] = 0
                c1["tts_baked_duration_ms"] = 0
                c1["tts_speed"] = 1.0
                c1["tts_baked_speed"] = 1.0
                c1["tts_playback_rate"] = 1.0
                cues.pop(i + 1)
                merged_count += 1
            else:
                i += 1
            if i % 50 == 0:
                pct = min(85, 20 + int((i / total_initial) * 65))
                _update_job(project_id, pct, 100, f"Đang gộp câu thoại ({merged_count} cặp đã gộp)...")

        for idx, c in enumerate(cues, 1):
            c["index"] = idx

        def _apply_merge(fresh: Dict[str, Any]) -> None:
            fresh["cues"] = cues
            if merged_count > 0:
                _invalidate_pacing_plan(fresh)

        proj = mutate_project(project_id, _apply_merge)
        _update_job(project_id, 100, 100, f"Đã gộp xong {merged_count} cặp câu.")
        _finish_job(project_id)
        return {"project": proj, "merged_count": merged_count}
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise


@app.post("/api/projects/{project_id}/detect-hardsub")
def detect_project_hardsub(project_id: str, apply: bool = True) -> Dict[str, Any]:
    """Tự nhận diện vùng hardsub bằng FFmpeg + NumPy (Phương án 1) và căn đồng bộ Blur + Phụ đề."""
    project = load_project(project_id)
    video_name = project.get("video_file") or ""
    video_path = PROJECTS_DIR / project_id / video_name
    if not video_name or not video_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file video gốc của dự án.")

    _start_job(project_id, "detect_hardsub", "🎯 Đang quét video tìm vùng Hardsub...", 100)
    try:
        _update_job(project_id, 35, 100, "Đang trích 20 khung hình mẫu và phân tích vùng phụ đề cứng...")
        res = detect_hardsub_region(
            video_path=video_path,
            duration_ms=int(project.get("duration_ms") or 0),
            cues=project.get("cues") or [],
        )
        _update_job(project_id, 90, 100, "Đang căn đồng bộ khung Blur và vị trí phụ đề...")
        _finish_job(project_id)
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise
    if res.get("detected") and apply:
        mutate_project(project_id, lambda fresh: _apply_hardsub_detection_to_project(fresh, res, force=True))
        res["applied"] = True
    else:
        res["applied"] = False
    return res


@app.post("/api/projects/{project_id}/upload-bgm")
async def upload_bgm_file(project_id: str, file: UploadFile = File(...)) -> Dict[str, Any]:
    load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    ext = Path(file.filename or "bgm.mp3").suffix or ".mp3"
    # Prior versions may be referenced by recovery points. Don't overwrite their bytes.
    bgm_rel = f"bgm_custom_{uuid.uuid4().hex}{ext}"
    media = proj_dir / bgm_rel
    pending = media.with_suffix(media.suffix + ".pending")
    try:
        with pending.open("xb") as out_f:
            shutil.copyfileobj(file.file, out_f)
        if not pending.stat().st_size:
            raise HTTPException(400, "File nhạc nền đang trống.")
        os.replace(pending, media)

        def apply(fresh):
            fresh["bgm_file"] = bgm_rel
            fresh["bgm_name"] = file.filename
            fresh["bgm_url"] = f"/api/projects/{project_id}/media/{bgm_rel}"
        return mutate_project(project_id, apply)
    except Exception:
        media.unlink(missing_ok=True)
        raise
    finally:
        pending.unlink(missing_ok=True)


def _export_preflight(project_id, proj, payload):
    start, end = payload.start_sec, payload.end_sec
    if payload.sample:
        start = 0.0 if start is None else start
        end = start + 45
    result = inspect_export(
        proj,
        PROJECTS_DIR / project_id,
        start=start,
        end=end,
        fast=payload.fast_softsub or payload.quality_mode == "original_stream_copy",
        custom_path=None if payload.sample else payload.custom_output_path,
        require_full_tts=not (payload.allow_partial_tts or payload.sample),
    )
    return start, end, result


@app.post("/api/projects/{project_id}/render-preflight")
def render_preflight(project_id: str, payload: RenderPayload) -> Dict[str, Any]:
    return _export_preflight(project_id, load_project(project_id), payload)[2]


@app.get("/api/projects/{project_id}/tts-status")
def tts_status_endpoint(project_id: str, auto_fit: bool = True) -> Dict[str, Any]:
    return inspect_export(load_project(project_id), PROJECTS_DIR / project_id, auto_fit=auto_fit,
                          tts_batch_view=True)


@app.post("/api/projects/{project_id}/render")
def render_project_endpoint(project_id: str, payload: RenderPayload) -> Dict[str, Any]:
    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    start, end, preflight = _export_preflight(project_id, proj, payload)
    if preflight["errors"]:
        raise HTTPException(400, "\n".join(preflight["errors"]))
    stamp = int(time.time())
    nonce = uuid.uuid4().hex[:12]
    if payload.sample:
        suffix = "sample"
        kind_label = "Xuất thử tối đa 45 giây"
    elif payload.fast_softsub or payload.quality_mode == "original_stream_copy":
        suffix = "orig_copy_fast"
        kind_label = "⚡ Chất Lượng Gốc Siêu Tốc (-c:v copy)"
    elif payload.start_sec is not None or payload.end_sec is not None:
        s_m = round((payload.start_sec or 0) / 60, 1)
        e_m = round((payload.end_sec or 0) / 60, 1) if payload.end_sec else "End"
        suffix = f"range_{int(payload.start_sec or 0)}s"
        kind_label = f"Bản cắt tập ({s_m}p → {e_m}p · Chất lượng gốc)"
    else:
        suffix = "full_orig"
        kind_label = "🎬 Bản đầy đủ MP4 (Chất lượng gốc CRF 16)"

    date_folder = time.strftime("%Y-%m-%d", time.localtime(stamp))
    export_rel = f"exports/{date_folder}/cineweave_{project_id}_{suffix}_{stamp}_{nonce}.mp4"
    out_mp4 = proj_dir / export_rel
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    dated_target = None if payload.sample else _dated_export_target(proj, payload.custom_output_path, stamp)

    hw_prof = get_active_hardware_profile()
    hw_cfg = hw_prof["config"]
    resolved_quality = (
        str(hw_cfg.get("default_quality_mode") or "original_crf16")
        if str(payload.quality_mode or "auto").strip().lower() in ("", "auto")
        else payload.quality_mode
    )
    resolved_use_gpu = bool(payload.use_gpu and hw_cfg.get("use_gpu", True))

    _start_job(project_id, "render", f"🚀 {kind_label}...", 100)
    try:
        res = export_project_video(
            project=proj,
            project_dir=proj_dir,
            output_mp4=out_mp4,
            start_sec=start,
            end_sec=end,
            fast_softsub=payload.fast_softsub,
            quality_mode=resolved_quality,
            custom_output_path=None if payload.sample else str(dated_target),
            use_gpu=resolved_use_gpu,
            progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
            cancel_check=lambda: _is_job_cancelled(project_id),
        )
        if payload.sample:
            try:
                check = cancellation.run(
                    [FFMPEG_EXE, "-nostdin", "-v", "error", "-xerror", "-i", res["output_path"],
                     "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"],
                    capture_output=True, timeout=180, cancel_check=lambda: _is_job_cancelled(project_id),
                )
                if check.returncode:
                    raise RuntimeError("Đoạn xuất thử không vượt qua kiểm tra giải mã hình/tiếng.")
            except Exception:
                (proj_dir / export_rel).unlink(missing_ok=True)
                raise
        export_id = f"exp-{stamp}-{nonce}"
        export_record = {
            "id": export_id,
            "filename": Path(res["output_path"]).name,
            "url": f"/api/projects/{project_id}/exports/{export_id}/media",
            "saved_path": res["output_path"],
            "size_mb": round(res["size_bytes"] / (1024 * 1024), 2),
            "duration_sec": res["duration_sec"],
            "created_at": stamp,
            "kind": kind_label,
            "video_method": res.get("video_method"),
            "encoder": res.get("encoder"),
            "encoder_fallback": res.get("encoder_fallback", False),
            "sample_decoded": payload.sample,
        }

        def _append_export(fresh: Dict[str, Any]) -> None:
            exports = fresh.get("exports") or []
            exports.insert(0, export_record)
            fresh["exports"] = exports[:20]

        fresh_proj = mutate_project(project_id, _append_export)
        _finish_job(project_id)
        return {"project": fresh_proj, "export": export_record, "pacing_warning": res.get("pacing_warning")}
    except cancellation.TaskCancelled:
        _finish_job(project_id)
        return {"project": load_project(project_id), "cancelled": True}
    except Exception as exc:
        _finish_job(project_id, error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


from backend.workspace_api import router as workspace_router
from backend.workspace_store import recover_tasks
from backend.system_maintenance import router as system_router, cleanup_crash_leftovers
import sys
from backend.studio_api import routes as studio_routes
app.include_router(studio_routes(sys.modules[__name__]))
app.include_router(workspace_router)
app.include_router(system_router)
app.on_event("startup")(recover_tasks)
app.on_event("startup")(cleanup_crash_leftovers)
app.on_event("startup")(tab_context.migrate_legacy_tab_projects)

FRONTEND_DIR = BASE_DIR / "frontend"
FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
tab_context.install(app)
app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
