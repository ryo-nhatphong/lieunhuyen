from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from .deduplicator import Speech, gaps
from .mapping import clean, recover
from .schema import SR, Cue, audio, progress
from .verifier import verify

LANG = dict(
    zip(
        ["zh", "en", "yue", "ja", "ko", "de", "fr", "it", "pt", "ru", "es"],
        [
            "Chinese",
            "English",
            "Cantonese",
            "Japanese",
            "Korean",
            "German",
            "French",
            "Italian",
            "Portuguese",
            "Russian",
            "Spanish",
        ],
    )
)


def retry(
    rows: list[Cue], a: int, b: int, infer: Callable, oom: type, clear: Callable
) -> list:
    try:
        return infer(rows, a, b)
    except oom:
        pass
    clear()
    if b - a <= 30 * SR or len(rows) < 2:
        for r in rows:
            r.reason = "oom"
        return [None] * len(rows)
    k = min(
        range(1, len(rows)), key=lambda i: abs(rows[i].ocr_start * SR - (a + b) / 2)
    )
    mid = round((rows[k - 1].ocr_end + rows[k].ocr_start) * SR / 2)
    if not a < mid < b:
        return [None] * len(rows)
    return retry(rows[:k], a, mid, infer, oom, clear) + retry(
        rows[k:], mid, b, infer, oom, clear
    )


@lru_cache(maxsize=1)
def load(models: str, asr: bool = False) -> Any:
    import torch
    from qwen_asr import Qwen3ASRModel, Qwen3ForcedAligner

    cls = Qwen3ASRModel if asr else Qwen3ForcedAligner
    return cls.from_pretrained(
        str(Path(models) / ("asr" if asr else "align")),
        dtype=torch.bfloat16,
        device_map="cuda:0",
        attn_implementation="sdpa",
    )


def transcribe(cfg: dict, rows: list[Cue], v: Speech) -> list[Cue]:
    windows = gaps(rows, v, cfg["duration"])
    if windows:
        model = load(cfg["models"], True)
        for i, (a, b) in enumerate(windows):
            text = model.transcribe(
                audio=(audio(round(a * SR), round(b * SR)), SR),
                language=LANG.get(cfg["lang"]),
            )[0].text.strip()
            if text:
                rows.append(Cue(text, a, b))
            progress("asr", (i + 1) / len(windows), "ASR")
    return sorted(rows, key=lambda c: c.ocr_start)


def align(cfg: dict, rows: list[Cue], v: Speech, parts: list) -> None:
    lang = LANG.get(cfg["lang"])
    model = None
    if (
        parts
        and lang
        and cfg["gpu"]
        and (Path(cfg["models"]) / "align/config.json").exists()
    ):
        import torch

        if torch.cuda.is_available():
            try:
                model = load(cfg["models"])
            except torch.cuda.OutOfMemoryError:
                progress("aligned", 0, "OOM loading Qwen3, using VAD")
        else:
            progress("aligned", 0, "CUDA unavailable, using VAD")
    elif parts:
        progress("aligned", 0, "VAD fallback: CPU / language / model unavailable")

    def infer(group: list, a: int, b: int) -> list:
        text, spans = clean(group)
        if not any(ch.isalnum() for ch in text):
            return [None] * len(group)
        items = model.align(audio=(audio(a, b), SR), text=text, language=lang)[0]
        return recover(text, spans, items, a / SR)

    for i, part in enumerate(parts):
        group = [rows[j] for j in part["ids"]]
        if model:
            pairs = retry(
                group,
                part["start_sample"],
                part["end_sample"],
                infer,
                torch.cuda.OutOfMemoryError,
                torch.cuda.empty_cache,
            )
            for c, pair in zip(group, pairs):
                verify(c, pair, v)
        progress("aligned", (i + 1) / len(parts), "Qwen3" if model else "VAD")
    for r in rows:
        if r.start is None:
            verify(r, None, v)
    if model:
        progress(
            "aligned",
            1,
            f"Torch peak {torch.cuda.max_memory_allocated() // 1048576} MiB",
        )
