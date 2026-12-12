from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

SR = 16000
CJK = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")
index, count = 0, 1
started = time.monotonic()
STAGES = ["ocr", "vlm", "vad", "dedup", "asr", "chunks", "aligned"]
FILES = dict(
    zip(
        STAGES,
        [
            "stage1_ocr.jsonl",
            "stage2_vlm.jsonl",
            "speech.jsonl",
            "stage2_5_dedup.jsonl",
            "asr.jsonl",
            "stage3_chunks.json",
            "stage4_aligned.jsonl",
        ],
    )
)


@dataclass
class Cue:
    text: str
    ocr_start: float
    ocr_end: float
    is_sign: bool = False
    mean_conf: float = 1.0
    needs_vlm: bool = False
    frame: int = -1
    align_mode: str = "ALIGN"
    start: float | None = None
    end: float | None = None
    reason: str = ""


def norm(s: str) -> str:
    return "".join(c.lower() for c in s if c.isalnum())


def progress(stage: str, p: float, message: str) -> None:
    elapsed = time.monotonic() - started
    p = (index + min(1.0, max(0.0, p))) / count
    print(
        json.dumps(
            {
                "stage": stage,
                "progress": p,
                "message": message,
                "eta_sec": round(elapsed * (1 - p) / p) if p else None,
                "elapsed_sec": round(elapsed, 2),
            }
        ),
        file=sys.__stdout__,
        flush=True,
    )


def write(path: Path, rows: Iterable) -> None:
    tmp = path.with_suffix(".partial")
    with tmp.open("w", encoding="utf8") as out:
        for row in rows:
            print(
                json.dumps(
                    asdict(row) if isinstance(row, Cue) else row, ensure_ascii=False
                ),
                file=out,
            )
    os.replace(tmp, path)


def read(path: Path) -> list:
    with path.open(encoding="utf8") as f:
        return [json.loads(line) for line in f]


def cues(stage: str) -> list[Cue]:
    return [Cue(**r) for r in read(Path(FILES[stage]))]


def audio(a: int, b: int, path: str = "audio.wav") -> np.ndarray:
    import soundfile as sf

    with sf.SoundFile(path) as f:
        f.seek(max(0, min(a, len(f))))
        return f.read(max(0, b - max(a, 0)), dtype="float32")
