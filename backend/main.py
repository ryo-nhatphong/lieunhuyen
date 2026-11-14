import json
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import imageio_ffmpeg
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.bilibili_service import bili_svc
from backend.capcut_service import CapCutService, get_video_dimensions
from backend.config import BASE_DIR, DATA_DIR, PROJECTS_DIR
from backend.demo_generator import ensure_demo_project
from backend.gemini_service import GeminiService
from backend.qt_dictionary import qt_engine
from backend.render_service import export_project_video
from capcut_tts_api.models import SubtitleResult, Utterance

app = FastAPI(title="CineWeave Studio — Dịch & Lồng Tiếng Phim Trung Quốc")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

capcut_svc = CapCutService()
gemini_svc = GeminiService()

SETTINGS_FILE = DATA_DIR / "settings.json"
PROJECT_JOBS: Dict[str, Dict[str, Any]] = {}


def _start_job(project_id: str, task_type: str, title: str, total_items: int = 100) -> None:
    PROJECT_JOBS[project_id] = {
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


def _update_job(project_id: str, completed: int, total: int, detail: str) -> None:
    job = PROJECT_JOBS.get(project_id)
    if not job:
        return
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


def _finish_job(project_id: str, extra: Optional[Dict[str, Any]] = None) -> None:
    job = PROJECT_JOBS.get(project_id)
    if not job:
        return
    job["active"] = False
    job["percent"] = 100.0 if not (extra and extra.get("quota_paused")) else job.get("percent", 0.0)
    if extra:
        job.update(extra)


def _is_job_cancelled(project_id: str) -> bool:
    job = PROJECT_JOBS.get(project_id)
    return bool(job and job.get("cancel_requested"))


def load_settings() -> Dict[str, Any]:
    if SETTINGS_FILE.exists():
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"gemini_api_keys": [], "default_model": "gemini-2.5-flash"}


def save_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def load_project(project_id: str) -> Dict[str, Any]:
    proj_file = PROJECTS_DIR / project_id / "project.json"
    if not proj_file.exists():
        if project_id == "demo-cdrama-01":
            return ensure_demo_project()
        raise HTTPException(status_code=404, detail=f"Không tìm thấy dự án {project_id}")
    return json.loads(proj_file.read_text(encoding="utf-8"))


def save_project(project_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    proj_dir = PROJECTS_DIR / project_id
    proj_dir.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = int(time.time())
    (proj_dir / "project.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data


class SettingsPayload(BaseModel):
    gemini_api_keys: List[str] = []
    default_model: str = "gemini-2.5-flash"


class VoicePreviewPayload(BaseModel):
    voice_type: str
    text: Optional[str] = None


class CapCutSTTPayload(BaseModel):
    language: str = "zh-CN"
    smart_merge: bool = True


class ExtractCharsPayload(BaseModel):
    api_keys: List[str] = []
    model: str = "gemini-2.5-flash"
    genre: str = "tien_hiep"


class TranslatePayload(BaseModel):
    api_keys: List[str] = []
    model: str = "gemini-3-flash-preview"
    genre: str = "tien_hiep"
    condense_for_dubbing: bool = True
    mode: str = "hybrid"  # "hybrid", "neural_qt_unlimited", or "qt_only"
    skip_translated: bool = False
    stop_on_quota_exhausted: bool = True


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
    narration_mode: str = "multi_character"  # "single_narrator" or "multi_character"
    default_voice: str = "BV074_streaming"
    auto_speed_fit: bool = True
    skip_existing: bool = False


class RenderPayload(BaseModel):
    preview_seconds: Optional[float] = None
    start_sec: Optional[float] = None
    end_sec: Optional[float] = None
    fast_softsub: bool = False
    quality_mode: str = "original_crf16"  # "original_crf16" or "original_stream_copy"
    custom_output_path: Optional[str] = None


class SaveDialogPayload(BaseModel):
    default_filename: str = "Phim_Da_Dich_CineWeave.mp4"


class OpenFolderPayload(BaseModel):
    path: str


@app.on_event("startup")
def on_startup() -> None:
    qt_engine.ensure_loaded()
    ensure_demo_project()


@app.get("/api/health")
def health_check() -> Dict[str, Any]:
    settings = load_settings()
    qt_stats = qt_engine.get_stats()
    return {
        "status": "ok",
        "app": "CineWeave Studio",
        "version": "2.1.0",
        "capcut_voices_count": len(capcut_svc.get_voice_catalog()),
        "capcut_vi_voices_count": len(capcut_svc.get_voice_catalog(lang="vi-VN")),
        "gemini_configured": bool(settings.get("gemini_api_keys")),
        "qt_dictionary": qt_stats,
    }


@app.get("/api/qt/stats")
def get_qt_stats() -> Dict[str, Any]:
    return qt_engine.get_stats()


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
        save_project(payload.project_id, proj)
    return {"qt_result": res, "project": proj}


@app.get("/api/settings")
def get_app_settings() -> Dict[str, Any]:
    return load_settings()


@app.post("/api/settings")
def update_app_settings(payload: SettingsPayload) -> Dict[str, Any]:
    clean_keys = [k.strip() for k in payload.gemini_api_keys if k and k.strip()]
    return save_settings(
        {"gemini_api_keys": clean_keys, "default_model": payload.default_model}
    )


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
    items = []
    for p in sorted(PROJECTS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_dir() and (p / "project.json").exists():
            try:
                data = json.loads((p / "project.json").read_text(encoding="utf-8"))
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


@app.put("/api/projects/{project_id}")
def update_project(project_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    existing = load_project(project_id)
    existing.update(payload)
    existing["id"] = project_id
    return save_project(project_id, existing)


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
    proj_data = {
        "id": proj_id,
        "name": name or Path(file.filename or "Phim Trung Quốc mới").stem,
        "genre": genre,
        "video_file": video_filename,
        "video_url": f"/api/projects/{proj_id}/media/{video_filename}",
        "width": dims["width"],
        "height": dims["height"],
        "fps": dims["fps"],
        "duration_ms": dims["duration_ms"],
        "gemini_model": "gemini-2.5-flash",
        "narration_mode": "multi_character",
        "default_voice": "BV074_streaming",
        "auto_speed_fit": True,
        "condense_for_dubbing": True,
        "cues": [],
        "glossary": [],
        "blur_regions": [
            {
                "id": "blur-1",
                "name": "Che Hardsub Tiếng Trung",
                "enabled": True,
                "x_pct": 8.0,
                "y_pct": 81.0,
                "w_pct": 84.0,
                "h_pct": 8.0,
                "sigma": 22,
                "mode": "gaussian",
                "start_ms": 0,
                "end_ms": dims["duration_ms"],
            }
        ],
        "subtitle_style": {
            "font_family": "Segoe UI",
            "font_size": 44,
            "text_color": "#FFFFFF",
            "secondary_color": "#FFD54F",
            "stroke_color": "#000000",
            "stroke_width": 3,
            "shadow_opacity": 0.65,
            "bg_color": "#090D16",
            "bg_opacity": 0.65,
            "pos_x_pct": 50.0,
            "pos_y_pct": 84.0,
            "display_mode": "vi",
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
        cues = bili_res.get("cc_cues") or []
        stt_source = "bilibili_cc" if cues else "none"

        if not cues and payload.auto_stt:
            _update_job(proj_id, 92, 100, "⚡ Đang tách phụ đề .SRT tự động bằng CapCut ASR...")
            try:
                stt_res = capcut_svc.transcribe_video_fast(
                    media_path=video_path,
                    lang="zh-CN",
                    default_voice="BV074_streaming",
                )
                cues = stt_res.get("cues") or []
                stt_source = "capcut_stt"
            except Exception:
                pass

        dims = get_video_dimensions(video_path)
        proj_data = {
            "id": proj_id,
            "name": f"[Bilibili] {bili_res['title'][:48]}",
            "bvid": bili_res["bvid"],
            "genre": payload.genre,
            "video_file": video_filename,
            "video_url": f"/api/projects/{proj_id}/media/{video_filename}",
            "width": dims["width"],
            "height": dims["height"],
            "fps": dims["fps"],
            "duration_ms": dims["duration_ms"],
            "gemini_model": "gemini-3-flash-preview",
            "narration_mode": "multi_character",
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
                    "h_pct": 8.0,
                    "sigma": 22,
                    "mode": "gaussian",
                    "start_ms": 0,
                    "end_ms": dims["duration_ms"],
                }
            ],
            "subtitle_style": {
                "font_family": "Segoe UI",
                "font_size": 44,
                "text_color": "#FFFFFF",
                "secondary_color": "#FFD54F",
                "stroke_color": "#000000",
                "stroke_width": 3,
                "shadow_opacity": 0.65,
                "bg_color": "#090D16",
                "bg_opacity": 0.65,
                "pos_x_pct": 50.0,
                "pos_y_pct": 84.0,
                "display_mode": "vi",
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
        _ensure_webm_preview_async(proj_dir, video_path)
        saved = save_project(proj_id, proj_data)
        _finish_job(proj_id)
        return {"project": saved, "stt_source": stt_source, "cues_count": len(cues)}
    except Exception as exc:
        _finish_job(proj_id)
        shutil.rmtree(proj_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Lỗi tải Bilibili: {exc}") from exc


_WEBM_BUILDING: set[str] = set()


def _ensure_webm_preview_async(proj_dir: Path, src_video: Path, target_webm: Optional[Path] = None) -> None:
    """Build a VP8/Vorbis WebM preview proxy in the background for standalone QtWebEngine playback."""
    out_webm = target_webm or (proj_dir / "preview_proxy.webm")
    key = str(out_webm.resolve())
    if key in _WEBM_BUILDING or (out_webm.exists() and out_webm.stat().st_size > 10000):
        return

    def _worker() -> None:
        _WEBM_BUILDING.add(key)
        tmp_webm = out_webm.with_suffix(".tmp.webm")
        try:
            ff = imageio_ffmpeg.get_ffmpeg_exe()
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
                capture_output=True,
                check=False,
            )
            if tmp_webm.exists() and tmp_webm.stat().st_size > 10000:
                tmp_webm.replace(out_webm)
        except Exception:
            pass
        finally:
            _WEBM_BUILDING.discard(key)

    threading.Thread(target=_worker, daemon=True).start()


@app.get("/api/projects/{project_id}/media/{filename:path}")
def serve_project_media(project_id: str, filename: str, request: Request):
    proj_dir = PROJECTS_DIR / project_id
    file_path = proj_dir / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file media")

    ua = request.headers.get("user-agent", "")
    is_qt_desktop = "QtWebEngine" in ua or request.query_params.get("format") == "webm"
    ext = file_path.suffix.lower()

    # Standalone QtWebEngine desktop window uses open-source VP8/VP9 WebM for video preview
    # while FFmpeg rendering/exporting always uses the 100% original MP4 video on disk.
    if is_qt_desktop and ext in (".mp4", ".mkv", ".mov", ".avi", ".flv"):
        if filename.startswith("exports/"):
            webm_proxy = file_path.with_suffix(".preview.webm")
        else:
            webm_proxy = proj_dir / "preview_proxy.webm"

        if webm_proxy.exists() and webm_proxy.stat().st_size > 10000:
            return FileResponse(webm_proxy, media_type="video/webm")

        # Start background proxy build and stream live WebM immediately so playback starts in <0.5s
        _ensure_webm_preview_async(proj_dir, file_path, webm_proxy)
        ff = imageio_ffmpeg.get_ffmpeg_exe()

        def _stream_live_webm():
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
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            try:
                while True:
                    chunk = proc.stdout.read(65536) if proc.stdout else b""
                    if not chunk:
                        break
                    yield chunk
            finally:
                proc.kill()

        return StreamingResponse(_stream_live_webm(), media_type="video/webm")

    return FileResponse(file_path)


@app.post("/api/dialog/save-video")
def choose_save_video_path(payload: SaveDialogPayload) -> Dict[str, Any]:
    """Open native Windows SaveFileDialog so user can pick where to export the MP4 video."""
    safe_name = payload.default_filename.replace("'", "").replace('"', "")
    ps_script = f"""
    Add-Type -AssemblyName System.Windows.Forms
    $f = New-Object System.Windows.Forms.Form
    $f.TopMost = $true
    $dlg = New-Object System.Windows.Forms.SaveFileDialog
    $dlg.Title = 'Chọn nơi lưu Video xuất bản — CineWeave Studio'
    $dlg.Filter = 'Video MP4 Chất Lượng Gốc (*.mp4)|*.mp4|Tất cả file (*.*)|*.*'
    $dlg.FileName = '{safe_name}'
    $dlg.InitialDirectory = [Environment]::GetFolderPath('Desktop')
    if ($dlg.ShowDialog($f) -eq 'OK') {{
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        Write-Output $dlg.FileName
    }}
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
    target = Path(payload.path)
    if target.exists():
        if target.is_file():
            subprocess.Popen(["explorer.exe", f'/select,"{target}"'])
        else:
            subprocess.Popen(["explorer.exe", str(target)])
        return {"ok": True}
    return {"ok": False}


@app.get("/api/projects/{project_id}/progress")
def get_project_progress(project_id: str) -> Dict[str, Any]:
    job = PROJECT_JOBS.get(project_id)
    if not job:
        return {"active": False, "percent": 0.0, "detail": ""}
    return job


@app.post("/api/projects/{project_id}/cancel-job")
def cancel_project_job(project_id: str) -> Dict[str, Any]:
    job = PROJECT_JOBS.get(project_id)
    if job:
        job["cancel_requested"] = True
        job["detail"] = "⏹ Đang tạm dừng và lưu Checkpoint..."
    return {"ok": True}


@app.post("/api/projects/{project_id}/capcut-stt")
def run_capcut_fast_stt(project_id: str, payload: CapCutSTTPayload) -> Dict[str, Any]:
    """
    Fast CapCut STT extraction (Lấy file .SRT nhanh như CapCut) with real-time progress bar.
    """
    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    video_path = proj_dir / proj["video_file"]
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file video của dự án")

    _start_job(project_id, "stt", "⚡ Đang tách phụ đề .SRT bằng CapCut ASR...", 100)
    try:
        res = capcut_svc.fast_transcribe_to_cues(
            video_path,
            language=payload.language,
            smart_merge=payload.smart_merge,
            progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
        )
        cues = res["cues"]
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
            _finish_job(project_id)
            return {
                "project": proj,
                "srt_content": srt_str,
                "message": "Đã trích xuất .SRT từ lời thoại mẫu (4 câu thoại tiếng Trung).",
            }

        proj["cues"] = cues
        _update_job(project_id, 92, 100, "👤 Đang quét và chuẩn hoá tên nhân vật Hán-Việt...")
        settings = load_settings()
        char_res = gemini_svc.extract_characters_and_glossary(
            cues,
            api_keys=settings.get("gemini_api_keys") or [],
            model=proj.get("gemini_model", "gemini-3-flash-preview"),
            genre=proj.get("genre", "tien_hiep"),
            existing_glossary=proj.get("glossary") or [],
        )
        proj["glossary"] = char_res["glossary"]
        proj["cues"] = char_res["cues"]
        save_project(project_id, proj)
        _finish_job(project_id)
        return {
            "project": proj,
            "srt_content": res["srt_content"],
            "message": f"Đã tách nhanh {len(cues)} câu phụ đề (.SRT) bằng CapCut STT!",
        }
    except Exception as exc:
        _finish_job(project_id)
        raise HTTPException(status_code=500, detail=f"Lỗi tách phụ đề CapCut STT: {exc}") from exc


@app.post("/api/projects/{project_id}/import-srt")
async def import_srt_file(
    project_id: str,
    file: UploadFile = File(...),
    target_field: str = Form("source_text"),  # "source_text" or "translated_text"
) -> Dict[str, Any]:
    proj = load_project(project_id)
    raw_bytes = await file.read()
    tmp_srt = PROJECTS_DIR / project_id / "_imported.srt"
    tmp_srt.write_bytes(raw_bytes)
    try:
        sub_res = SubtitleResult.from_srt(tmp_srt)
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
    proj["cues"] = cues
    save_project(project_id, proj)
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
        )
        proj["glossary"] = res["glossary"]
        proj["cues"] = res["cues"]
        proj["genre"] = payload.genre
        proj["gemini_model"] = payload.model
        save_project(project_id, proj)
        _finish_job(project_id)
        return {
            "project": proj,
            "source": res.get("source"),
            "warning": res.get("warning"),
        }
    except Exception as exc:
        _finish_job(project_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/translate")
def translate_project_cues(project_id: str, payload: TranslatePayload) -> Dict[str, Any]:
    proj = load_project(project_id)
    settings = load_settings()
    keys = payload.api_keys or settings.get("gemini_api_keys") or []
    if payload.api_keys:
        save_settings({"gemini_api_keys": payload.api_keys, "default_model": payload.model})

    cues_list = proj.get("cues") or []
    _start_job(
        project_id,
        "translate",
        "✨ Đang dịch phim (Phương án 1: Gemini 3.x + Từ điển QT + Lưới Bảo Hiểm Kép)...",
        max(1, len(cues_list)),
    )
    try:
        if not proj.get("glossary"):
            _update_job(project_id, 0, max(1, len(cues_list)), "👤 Đang chuẩn hoá từ điển nhân vật Hán-Việt...")
            char_res = gemini_svc.extract_characters_and_glossary(
                cues=cues_list,
                api_keys=keys,
                model=payload.model,
                genre=payload.genre,
            )
            proj["glossary"] = char_res["glossary"]
            proj["cues"] = char_res["cues"]

        def _checkpoint_save(updated_cues: List[Dict[str, Any]]) -> None:
            proj["cues"] = updated_cues
            save_project(project_id, proj)

        trans_res = gemini_svc.translate_cues(
            cues=proj.get("cues") or [],
            glossary=proj.get("glossary") or [],
            api_keys=keys,
            model=payload.model,
            genre=payload.genre,
            condense_for_dubbing=payload.condense_for_dubbing,
            mode=payload.mode,
            skip_translated=payload.skip_translated,
            checkpoint_callback=_checkpoint_save,
            progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
            cancel_check=lambda: _is_job_cancelled(project_id),
            stop_on_quota_exhausted=payload.stop_on_quota_exhausted,
        )
        proj["cues"] = trans_res["cues"]
        if trans_res.get("glossary") is not None:
            proj["glossary"] = trans_res["glossary"]
        proj["genre"] = payload.genre
        proj["gemini_model"] = payload.model
        proj["condense_for_dubbing"] = payload.condense_for_dubbing
        save_project(project_id, proj)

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
        return {
            "project": proj,
            "engine": trans_res["engine"],
            "auto_learned_count": trans_res.get("auto_learned_count", 0),
            "han_viet_fixes_count": trans_res.get("han_viet_fixes_count", 0),
            "quota_paused": quota_paused,
            "quota_reset_seconds": quota_reset_seconds,
            "quota_is_daily": bool(trans_res.get("quota_is_daily")),
            "quota_message": quota_message,
            "completed_cues": trans_res.get("completed_cues"),
            "total_cues": trans_res.get("total_cues"),
        }
    except Exception as exc:
        _finish_job(project_id)
        raise HTTPException(status_code=500, detail=f"Lỗi dịch thuật Gemini: {exc}") from exc


@app.post("/api/projects/{project_id}/tts-cue")
def synthesize_single_cue(project_id: str, payload: SingleTTSPayload) -> Dict[str, Any]:
    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    cues = proj.get("cues") or []
    target_cue = next((c for c in cues if c["id"] == payload.cue_id), None)
    if not target_cue:
        raise HTTPException(status_code=404, detail="Không tìm thấy câu phụ đề")

    if payload.text is not None:
        target_cue["translated_text"] = payload.text
    if payload.voice_type:
        target_cue["voice_type"] = payload.voice_type

    text_to_speak = (target_cue.get("translated_text") or target_cue.get("source_text") or "").strip()
    if not text_to_speak:
        raise HTTPException(status_code=400, detail="Câu phụ đề chưa có nội dung để đọc")

    voice = target_cue.get("voice_type") or proj.get("default_voice", "BV074_streaming")
    slot_ms = max(400, int(target_cue["end_ms"]) - int(target_cue["start_ms"]))
    rel_file = f"tts/cue_{target_cue['index']:04d}_{int(time.time()*1000)%100000}.mp3"
    out_path = proj_dir / rel_file

    try:
        res = capcut_svc.generate_tts_file(
            text=text_to_speak,
            voice_type=voice,
            output_path=out_path,
            target_slot_ms=slot_ms,
            auto_speed_fit=payload.auto_speed_fit,
        )
        target_cue["tts_file"] = rel_file
        target_cue["tts_audio_url"] = f"/api/projects/{project_id}/media/{rel_file}"
        target_cue["tts_duration_ms"] = res["duration_ms"]
        target_cue["tts_speed"] = res["applied_speed"]
        save_project(project_id, proj)
        return {"project": proj, "cue": target_cue, "tts_info": res}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi tạo giọng CapCut TTS: {exc}") from exc


@app.post("/api/projects/{project_id}/tts-batch")
def synthesize_batch_cues(project_id: str, payload: BatchTTSPayload) -> Dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor

    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    cues = proj.get("cues") or []
    glossary = proj.get("glossary") or []
    char_voice_map = {
        (g.get("vi_name") or "").lower(): g.get("voice_type")
        for g in glossary
        if g.get("vi_name") and g.get("voice_type")
    }

    proj["narration_mode"] = payload.narration_mode
    proj["default_voice"] = payload.default_voice
    proj["auto_speed_fit"] = payload.auto_speed_fit

    tasks = []
    for idx, c in enumerate(cues):
        if payload.skip_existing and c.get("tts_file") and (proj_dir / c["tts_file"]).exists():
            continue
        text_to_speak = (c.get("translated_text") or c.get("source_text") or "").strip()
        if not text_to_speak:
            continue

        if payload.narration_mode == "single_narrator":
            voice = payload.default_voice
        else:
            sp = (c.get("speaker") or "").lower()
            voice = char_voice_map.get(sp) or c.get("voice_type") or payload.default_voice

        c["voice_type"] = voice
        next_start = int(cues[idx + 1]["start_ms"]) if idx + 1 < len(cues) else int(c["end_ms"]) + 800
        slot_ms = max(400, min(int(c["end_ms"]) - int(c["start_ms"]) + 250, next_start - int(c["start_ms"]) - 60))
        rel_file = f"tts/cue_{c['index']:04d}_{int(time.time()*1000)%100000}.mp3"
        out_path = proj_dir / rel_file
        tasks.append((idx, c, text_to_speak, voice, out_path, rel_file, slot_ms))

    total_tasks = max(1, len(tasks))
    _start_job(project_id, "tts", f"🎙️ Đang lồng tiếng {len(tasks)} câu bằng CapCut TTS (6 luồng)...", total_tasks)

    def _run_one_tts(task_tuple):
        idx, c, text_to_speak, voice, out_path, rel_file, slot_ms = task_tuple
        res = capcut_svc.generate_tts_file(
            text=text_to_speak,
            voice_type=voice,
            output_path=out_path,
            target_slot_ms=slot_ms,
            auto_speed_fit=payload.auto_speed_fit,
        )
        c["tts_file"] = rel_file
        c["tts_audio_url"] = f"/api/projects/{project_id}/media/{rel_file}"
        c["tts_duration_ms"] = res["duration_ms"]
        c["tts_speed"] = res["applied_speed"]
        return True

    generated_count = 0
    chunk_size = 24
    try:
        for start_i in range(0, len(tasks), chunk_size):
            if _is_job_cancelled(project_id):
                break
            batch = tasks[start_i : start_i + chunk_size]
            _update_job(
                project_id,
                generated_count,
                total_tasks,
                f"🎙️ Đang tạo giọng CapCut TTS: {generated_count}/{total_tasks} câu...",
            )
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(_run_one_tts, batch))
                generated_count += sum(1 for r in results if r)
            _update_job(
                project_id,
                generated_count,
                total_tasks,
                f"✅ Đã lồng tiếng {generated_count}/{total_tasks} câu (Đã lưu Checkpoint)",
            )
            save_project(project_id, proj)

        save_project(project_id, proj)
        _finish_job(project_id)
        return {"project": proj, "generated_count": generated_count}
    except Exception as exc:
        _finish_job(project_id)
        raise HTTPException(status_code=500, detail=f"Lỗi tạo TTS hàng loạt: {exc}") from exc


@app.post("/api/projects/{project_id}/upload-bgm")
async def upload_bgm_file(project_id: str, file: UploadFile = File(...)) -> Dict[str, Any]:
    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    ext = Path(file.filename or "bgm.mp3").suffix or ".mp3"
    bgm_rel = f"bgm_custom{ext}"
    with (proj_dir / bgm_rel).open("wb") as out_f:
        shutil.copyfileobj(file.file, out_f)
    proj["bgm_file"] = bgm_rel
    proj["bgm_name"] = file.filename
    proj["bgm_url"] = f"/api/projects/{project_id}/media/{bgm_rel}"
    return save_project(project_id, proj)


@app.post("/api/projects/{project_id}/render")
def render_project_endpoint(project_id: str, payload: RenderPayload) -> Dict[str, Any]:
    proj = load_project(project_id)
    proj_dir = PROJECTS_DIR / project_id
    stamp = int(time.time())
    if payload.preview_seconds:
        suffix = "preview12s"
        kind_label = "Xuất thử 12s (Chất lượng gốc)"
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

    export_rel = f"exports/cineweave_{project_id}_{suffix}_{stamp}.mp4"
    out_mp4 = proj_dir / export_rel

    _start_job(project_id, "render", f"🚀 {kind_label}...", 100)
    try:
        res = export_project_video(
            project=proj,
            project_dir=proj_dir,
            output_mp4=out_mp4,
            preview_seconds=payload.preview_seconds,
            start_sec=payload.start_sec,
            end_sec=payload.end_sec,
            fast_softsub=payload.fast_softsub,
            quality_mode=payload.quality_mode,
            custom_output_path=payload.custom_output_path,
            progress_callback=lambda c, t, d: _update_job(project_id, c, t, d),
        )
        export_record = {
            "id": f"exp-{stamp}",
            "filename": Path(res["output_path"]).name,
            "url": f"/api/projects/{project_id}/media/{export_rel}",
            "saved_path": res["output_path"],
            "size_mb": round(res["size_bytes"] / (1024 * 1024), 2),
            "duration_sec": res["duration_sec"],
            "created_at": stamp,
            "kind": kind_label,
        }
        exports = proj.get("exports") or []
        exports.insert(0, export_record)
        proj["exports"] = exports[:20]
        save_project(project_id, proj)
        _finish_job(project_id)
        return {"project": proj, "export": export_record}
    except Exception as exc:
        _finish_job(project_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


FRONTEND_DIR = BASE_DIR / "frontend"
FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
