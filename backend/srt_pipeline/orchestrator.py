from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from backend import cancellation
from backend.config import FFMPEG_EXE

from .hardware import FLAGS, memory, profile
from .schema import FILES, Cue, read
from .verifier import repair, srt

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "runtime/srt"
LOCK = threading.Lock()


def bind(proc: subprocess.Popen) -> Callable:
    if os.name != "nt":
        return lambda: cancellation.terminate_tree(proc)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(k.CreateJobObjectW(None, None))
    info = (ctypes.c_uint32 * 36)()
    info[4] = 0x2000
    if (
        not job
        or not k.SetInformationJobObject(job, 9, info, ctypes.sizeof(info))
        or not k.AssignProcessToJobObject(job, ctypes.c_void_p(proc._handle))
    ):
        err = ctypes.WinError(ctypes.get_last_error())
        k.CloseHandle(job)
        proc.kill()
        raise err
    return lambda: k.CloseHandle(job)


def run_stage(
    stage: str,
    folder: Path,
    cfg: dict,
    update: Callable,
    cancel: Callable,
    extra: tuple[Path, ...] = (),
    cpu: bool = False,
) -> None:
    gpu_worker = stage == "aligned" and cfg["gpu"] or stage == "asr" and cfg["hybrid"]
    exe = HOME / ("align" if gpu_worker else "ocr") / "Scripts/python.exe"
    if not exe.exists():
        raise RuntimeError("Cần chạy python scripts/setup_srt_pipeline.py")
    env = dict(
        os.environ,
        PYTHONPATH=str(ROOT),
        PYTHONUTF8="1",
        HF_HUB_OFFLINE="1",
        PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True",
    )
    if stage == "ocr":
        env["CINEWEAVE_OCR_CPU"] = str(int(cpu))
        bins = (exe.parents[1] / "Lib/site-packages/nvidia").glob("*/bin")
        env["PATH"] = os.pathsep.join([*(str(b) for b in bins), env["PATH"]])
    start = time.monotonic()
    peak = 0

    def sample() -> None:
        nonlocal peak
        while not stopped.is_set():
            _, total, free = memory()
            peak = max(peak, total - free)
            stopped.wait(1)

    with (
        (folder / "pipeline.log").open("a", encoding="utf8") as log,
        subprocess.Popen(
            [str(exe), "-u", "-m", "backend.srt_pipeline.worker", stage],
            cwd=folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            encoding="utf8",
            creationflags=FLAGS,
        ) as p,
    ):
        close = bind(p)
        stopped, cancelled, watch = cancellation.watchdog(p, cancel)
        monitor = threading.Thread(target=sample, daemon=True)
        monitor.start()
        try:
            p.stdin.write("go\n" + json.dumps(list(map(str, extra))) + "\n")
            p.stdin.flush()
            for line in p.stdout:
                print(line.rstrip(), file=log, flush=True)
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                update(event["progress"], event["message"])
            code = p.wait()
            cancellation.check_cancelled(lambda: cancelled.is_set() or cancel())
            if code == 42 and stage == "ocr" and not cpu:
                pass
            elif code or any(
                not (d / FILES[stage]).is_file() for d in (folder, *extra)
            ):
                raise RuntimeError(f"{stage} ({code}) — {log.name}")
        finally:
            stopped.set()
            close()
            watch.join(1)
            monitor.join(1)
            print(
                stage,
                round(time.monotonic() - start, 2),
                "s peak device MiB",
                peak,
                file=log,
            )

    if code == 42 and stage == "ocr" and not cpu:
        run_stage(stage, folder, cfg, update, cancel, cpu=True)


def prepare(
    video: Path, proj: dict, payload: object, work: Path | None
) -> tuple[Path, dict]:
    video = video.resolve()
    region = next((r for r in proj.get("blur_regions") or [] if r.get("enabled")), {})

    def axis(n: int, k: str, d: int, l: str, s: int) -> tuple[int, int]:
        x = max(0, min(n - 2, int(n * region.get(k + "_pct", d) / 100))) // 2 * 2
        return x, max(2, min(n - x, int(n * region.get(l + "_pct", s) / 100))) // 2 * 2

    x, w = axis(proj["width"], "x", 5, "w", 90)
    y, h = axis(proj["height"], "y", 76, "h", 16)
    # Blur rectangles can clip the first or last glyph of a long name.
    right = min(proj["width"], x + w + h)
    x = max(0, x - h)
    w = (right - x) // 2 * 2
    cfg = dict(
        profile(),
        video=str(video),
        mtime=video.stat().st_mtime_ns,
        ffmpeg=FFMPEG_EXE,
        models=str(HOME / "models"),
        roi=[w, h, x, y],
        duration=proj["duration_ms"] / 1000,
        lang=payload.language.lower().split("-")[0],
        hybrid=payload.enable_hybrid_asr,
        budget=payload.vlm_budget,
    )
    if cfg["hybrid"] and (
        not cfg["gpu"] or not (HOME / "models/asr/model.safetensors").exists()
    ):
        raise ValueError(
            "Hybrid ASR cần CUDA và python scripts/setup_srt_pipeline.py --hybrid"
        )
    assets = [
        HOME / "llama/llama-server.exe",
        *(HOME / "models").glob("*.*"),
        *(HOME / "models").glob("*/*.safetensors"),
    ]
    key = {k: v for k, v in cfg.items() if k != "free"}
    key["assets"] = sorted(
        (str(p), p.stat().st_mtime_ns) for p in assets if p.is_file()
    )
    folder = (work or video.parent / ".srt") / hashlib.sha256(
        json.dumps(key).encode()
    ).hexdigest()[:20]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "job.json").write_text(json.dumps(cfg), encoding="utf8")
    return folder, cfg


def extract(
    video: Path,
    proj: dict,
    payload: object,
    report: Callable,
    cancel: Callable,
    work: Path | None = None,
) -> dict:
    return extract_batch([(video, proj)], payload, report, cancel, work=work)[0]


def extract_batch(
    videos: list[tuple[Path, dict]],
    payload: object,
    report: Callable,
    cancel: Callable,
    warm_worker: bool = False,
    work: Path | None = None,
) -> list[dict]:
    with LOCK:
        jobs = []
        pending = {}
        for index, (video, proj) in enumerate(videos):
            cancellation.check_cancelled(cancel)
            folder, cfg = prepare(video, proj, payload, work)
            jobs.append((folder, proj))
            warm = warm_worker and cfg["total"] >= 16000
            for i, (stage, file) in enumerate(FILES.items()):
                cancellation.check_cancelled(cancel)
                if (folder / file).exists():
                    continue
                if warm and stage == "aligned":
                    pending[folder] = cfg
                    continue

                def update(
                    f: float,
                    msg: str,
                    index: int = index,
                    i: int = i,
                    warm: bool = warm,
                ) -> None:
                    percent = (index + (i + f) / (len(FILES) - int(warm))) / len(videos)
                    report(int(percent * (85 if warm else 99)), 100, msg)

                run_stage(stage, folder, cfg, update, cancel)
        if pending:
            first, *others = pending
            run_stage(
                "aligned",
                first,
                pending[first],
                lambda f, msg: report(85 + int(14 * f), 100, msg),
                cancel,
                tuple(others),
            )
        cancellation.check_cancelled(cancel)
        return [export(folder, proj, payload) for folder, proj in jobs]


def export(folder: Path, proj: dict, payload: object) -> dict:
    rows = [Cue(**r) for r in read(folder / FILES["aligned"])]
    signs = ""
    if payload.separate_signs:
        signs = srt(repair([c for c in rows if c.align_mode == "KEEP_OCR"]))
        rows = [c for c in rows if c.align_mode != "KEEP_OCR"]
        (folder / "screen.srt").write_text(signs, encoding="utf8")
    if not rows:
        raise ValueError(f"Không tìm thấy thoại trong vùng phụ đề. Xem {folder}")
    rows = repair(rows)
    content = srt(rows)
    (folder / "source.srt").write_text(content, encoding="utf8")
    return {
        "srt_content": content,
        "screen_srt": signs,
        "cues": [
            {
                "id": f"cue-{i:05}",
                "index": i,
                "start_ms": c.start,
                "end_ms": c.end,
                "source_text": c.text,
                "translated_text": "",
                "speaker": "",
                "voice_type": proj.get("default_voice", "BV074_streaming"),
                "tts_audio_url": None,
                "tts_duration_ms": 0,
                "tts_speed": 1.0,
                "volume": 1.0,
            }
            for i, c in enumerate(rows, 1)
        ],
    }
