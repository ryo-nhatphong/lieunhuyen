"""Validated workspace settings and operations with shared project job ownership."""

import hashlib
import io
import json
import re
import shutil
import subprocess
import threading
import time
from typing import Literal

import psutil
import requests
from fastapi import APIRouter, HTTPException, UploadFile
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend import (
    audio_studio,
    cancellation,
    font_manager,
    render_service,
    studio_clip,
)
from backend.capcut_service import get_media_duration_ms, sanitize_vietnamese_tts_text
from backend.subtitle_engine import source_id
from backend.text_normalizer import ancient, normalize


class Input(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="ignore")


class Layer(Input):
    text: str = Field("", max_length=200)
    font: str = Field("Be Vietnam Pro", max_length=128)
    x: float = Field(0.5, ge=0, le=1)
    y: float = Field(0.15, ge=0, le=1)
    size: float = Field(4, ge=0.5, le=100)
    color: str = Field("#ffffff", pattern="^#[A-Fa-f0-9]{6}$")
    opacity: int = Field(100, ge=0, le=100)
    angle: int = Field(0, ge=-180, le=180)
    locked: bool = False
    image: str = Field("", pattern="^([a-f0-9]{64})?$")


class Settings(Input):
    normalize: bool = True
    count: Literal["auto", "old", "modern"] = "auto"
    game: bool = False
    short: bool = False
    dictionary: dict[str, str] = Field(default_factory=dict, max_length=500)
    lockVoice: bool = True
    sami: bool | None = None
    tts_engine: Literal["auto_sami", "sami_only", "capcut_only"] = "auto_sami"
    batch: int = Field(1, ge=1, le=3)
    stt: Literal["", "fast", "balanced", "accurate"] = ""
    language: Literal["zh-CN", "en-US", "vi-VN", "ko-KR", "ja-JP", "auto"] = "zh-CN"
    workers: int = Field(2, ge=1, le=6)
    chunk: int | None = Field(None, ge=60, le=600)
    ocr: bool = False
    useVoice: bool = False
    useClean: bool = False
    layers: list[Layer] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_settings(self):
        if "tts_engine" not in self.model_fields_set and self.sami is False:
            self.tts_engine = "capcut_only"
        self.sami = self.tts_engine != "capcut_only"
        if any(
            not k.strip() or not v.strip() or max(len(k), len(v)) > 120
            for k, v in self.dictionary.items()
        ):
            raise ValueError("Mỗi từ và cách đọc phải dài 1–120 ký tự.")
        if self.language == "auto" and not self.stt:
            raise ValueError("Chọn cấu hình SRT v2 trước khi tự dò.")
        return self


class Preview(Settings):
    sample: str = Field("", max_length=2000)


class Region(Input):
    start: float = Field(ge=0)
    end: float = Field(gt=0)

    @model_validator(mode="after")
    def validate_end(self):
        if self.end <= self.start:
            raise ValueError("Điểm kết thúc phải lớn hơn điểm đầu")
        return self


class Operation(Input):
    action: Literal["scan", "apply", "analyze", "export"]
    deep: bool = False
    provider: Literal["offline", "shazam", "acr"] = "offline"
    gain: float = Field(0.2, ge=0, le=1)
    mode: Literal["duck", "clean", "erase", "highlight", "episodes", "trailer"] = "duck"
    regions: list[Region] = Field(default_factory=list, max_length=2000)
    ai: Literal["local", "deepseek", "vision"] = "local"
    length: int = Field(60, ge=5, le=3600)
    count: int = Field(5, ge=1, le=30)
    avoid: bool = True
    scenes: bool = False
    intro: float = Field(0, ge=0, le=60)
    outro: float = Field(0, ge=0, le=60)
    ratio: Literal["16:9", "9:16", "1:1", "4:5"] = "9:16"


def routes(api):
    r = APIRouter()
    r.include_router(font_manager.router)
    heavy = threading.Semaphore(1)
    prefix = "/api/projects/{pid}/studio"

    def project(pid):
        if not re.fullmatch(r"[\w-]+", pid):
            raise HTTPException(400, "Mã dự án không hợp lệ")
        p = api.load_project(pid)
        folder = api.PROJECTS_DIR / pid
        root = folder / "studio"
        root.mkdir(exist_ok=True)
        return p, folder, root

    @r.get("/api/studio/config")
    def studio_config():
        from backend import sami
        configured = sami.is_configured()
        return {"sami_configured": configured,
                "default_tts_engine": "auto_sami" if configured else "capcut_only"}

    @r.get("/api/studio/system")
    def system():
        return dict(
            cpu=psutil.cpu_percent(),
            ram=psutil.virtual_memory().percent,
            free=round(shutil.disk_usage(api.PROJECTS_DIR.base).free / 1024**3, 1),
            encoder=render_service.detect_best_encoder(),
        )

    @r.post(prefix + "/logo")
    def logo(pid: str, file: UploadFile):
        _, _, root = project(pid)
        data = file.file.read(8 * 1024**2 + 1)
        try:
            image = Image.open(io.BytesIO(data))
            if len(data) > 8 * 1024**2 or image.width * image.height > 16000000:
                raise ValueError()
            key = hashlib.sha256(data).hexdigest()
            image.convert("RGBA").save(root / (key + ".png"))
            return dict(image=key)
        except Exception:
            raise HTTPException(400, "Ảnh không hợp lệ hoặc vượt 8 MB / 16 MP.")

    @r.post(prefix + "/preview")
    def preview(pid: str, cfg: Preview):
        p, _, _ = project(pid)
        p["studio"] = cfg.model_dump()
        return dict(
            text=sanitize_vietnamese_tts_text(normalize(cfg.sample, p)),
            ancient=ancient(p, {}),
        )

    @r.post(prefix + "/restore-srt")
    def restore_subtitles(pid: str):
        _, folder, _ = project(pid)
        path = folder / ".stt" / "before.json"

        def restore(fresh):
            if not path.exists():
                raise HTTPException(404, "Không có bản sao SRT v2")
            previous = json.loads(path.read_text(encoding="utf8"))
            if previous.get("video_file") != fresh.get("video_file"):
                raise HTTPException(409, "Video đã thay đổi")
            fresh.update(previous)

        return api.mutate_project(pid, restore)

    @r.put(prefix)
    def save(pid: str, cfg: Settings):
        p, folder, root = project(pid)
        settings = cfg.model_dump()
        for flag, name in [("useVoice", "vocals"), ("useClean", "cleaned_audio")]:
            if settings[flag] and not (root / (name + ".wav")).is_file():
                raise HTTPException(400, "Chưa tạo track " + name)
        if cfg.useClean or cfg.useVoice:
            settings["audioSource"] = source_id(
                api._safe_resolve_under(folder, p["video_file"])
            )
            if p.get("studio_source") != settings["audioSource"]:
                raise HTTPException(409, "Video đã đổi. Cần xử lý lại âm thanh.")
        api.mutate_project(pid, lambda fresh: fresh.update(studio=settings))
        return settings

    @r.post(prefix + "/clear-cache")
    def clear(pid: str):
        p, folder, root = project(pid)
        api._start_job(pid, "studio", "Dọn cache")
        try:
            removed = 0
            for pattern in ("*/mono.wav", "*/silence.json"):
                for cached in (folder / ".stt").glob(pattern):
                    if (
                        cached.is_file()
                        and not cached.is_symlink()
                        and cached.resolve().is_relative_to(folder.resolve())
                    ):
                        removed += cached.stat().st_size
                        cached.unlink()
            return {"bytes": removed}
        finally:
            api._finish_job(pid)

    @r.post(prefix + "/pause")
    def pause(pid: str, paused: bool):
        with api.tab_context.LOCK:
            job = api.PROJECT_JOBS.get(pid)
            if not job or not job.get("active") or job.get("task_type") != "studio":
                raise HTTPException(409, "Chưa có tác vụ Studio")
            job["paused"] = paused
            return {"paused": paused}

    @r.post(prefix + "/run")
    def run(pid: str, req: Operation):
        p, folder, root = project(pid)
        video = api._safe_resolve_under(folder, p["video_file"])
        duration = (get_media_duration_ms(video) or 0) / 1000
        if shutil.disk_usage(root).free < 128 * 1024**2:
            raise HTTPException(400, "Cần ít nhất 128 MB trống trước khi chạy Studio.")
        if duration <= 0 or not video.is_file():
            raise HTTPException(400, "Video không khả dụng.")
        if any(x.end > duration + 0.1 for x in req.regions):
            raise HTTPException(400, "Vùng chọn vượt thời lượng video.")
        api._start_job(pid, "studio", "Studio • " + req.action)
        error = None
        try:

            def progress(n, msg):
                cancellation.check_cancelled()
                while api.PROJECT_JOBS.get(pid, {}).get("paused"):
                    cancellation.check_cancelled()
                    api._update_job(pid, n, 100, "Đang tạm dừng")
                    time.sleep(0.3)
                api._update_job(pid, n, 100, msg)

            progress(1, "Chờ tài nguyên")
            while not heavy.acquire(timeout=0.25):
                cancellation.check_cancelled()
            try:
                if req.action in ("scan", "apply"):
                    source = source_id(video)
                    if p.get("studio_source") != source:
                        for name in ["cleaned_audio", "vocals", "no_vocals"]:
                            (root / (name + ".wav")).unlink(missing_ok=True)
                        api.mutate_project(
                            pid,
                            lambda fresh: fresh.update(
                                studio_source=source, studio_scan={}
                            ),
                        )
                    if req.action == "scan":
                        result = audio_studio.scan(
                            video, root, duration, req.deep, req.provider, progress
                        )
                        api.mutate_project(
                            pid, lambda fresh: fresh.update(studio_scan=result)
                        )
                        return result
                    if req.mode not in ("duck", "clean", "erase"):
                        raise ValueError("Chọn chế độ lọc nhạc.")
                    audio_studio.apply(
                        video,
                        root,
                        duration,
                        [v.model_dump() for v in req.regions],
                        req.mode,
                        req.gain,
                        progress,
                    )
                    return {"file": "cleaned_audio.wav"}
                if req.action == "analyze":
                    rows = studio_clip.analyze(
                        video, p, duration, req, api.load_settings(), progress
                    )
                    api.mutate_project(
                        pid, lambda fresh: fresh.update(studio_clips=rows)
                    )
                    return dict(regions=rows)
                outputs = studio_clip.produce(
                    p,
                    folder,
                    req,
                    duration,
                    progress,
                    lambda: api._is_job_cancelled(pid),
                )
                api.mutate_project(
                    pid, lambda fresh: fresh.update(studio_outputs=outputs)
                )
                return dict(files=outputs)
            finally:
                heavy.release()
        except Exception as exc:
            error = (
                "Đã hủy"
                if isinstance(exc, cancellation.TaskCancelled)
                else "Tác vụ Studio thất bại. Kiểm tra thiết lập, dung lượng và dịch vụ."
            )
            if isinstance(exc, ValueError) and not isinstance(
                exc, requests.exceptions.RequestException
            ):
                error = str(exc)[:260]
            if isinstance(exc, ImportError):
                error = "Thiếu thư viện tùy chọn " + str(exc.name)
            if isinstance(exc, subprocess.CalledProcessError):
                error = "Lỗi xử lý media, mã " + str(exc.returncode)
            raise HTTPException(400, error) from exc
        finally:
            api._finish_job(pid, error=error)

    return r
