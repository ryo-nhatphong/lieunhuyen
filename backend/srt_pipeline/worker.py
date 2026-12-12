import json
import os
import sys
from pathlib import Path

from .deduplicator import Speech, dedup
from .schema import FILES, cues, progress, read, write


def main(stage: str, cfg: dict) -> None:
    path = Path(FILES[stage])
    progress(stage, 0, stage)
    if stage == "ocr":
        from .worker_ocr import run

        try:
            run(cfg, path)
        except Exception as exc:
            if not cfg["gpu"] or not any(
                key in str(exc).lower()
                for key in ("out of memory", "cuda", "cudnn", "allocate memory")
            ):
                raise
            progress(stage, 0, "GPU memory failure, restarting OCR on CPU")
            import traceback

            traceback.print_exc()
            sys.exit(42)
    elif stage == "vlm":
        from .worker_vlm import fix

        rows = cues("ocr")
        fix(cfg, rows)
        write(path, rows)
    elif stage == "vad":
        from .worker_vad import run

        run(cfg, path)
    else:
        v = Speech(read(Path(FILES["vad"])))
        if stage == "dedup":
            rows = cues("vlm")
            signs = [c for c in rows if c.is_sign]
            lines = dedup([c for c in rows if not c.is_sign], v)
            write(path, sorted(lines + signs, key=lambda c: c.ocr_start))
        elif stage == "asr":
            from .worker_align import transcribe

            rows = cues("dedup")
            write(path, transcribe(cfg, rows, v) if cfg["hybrid"] else rows)
        elif stage == "chunks":
            import soundfile as sf

            from .chunker import chunks

            rows = cues("asr")
            with sf.SoundFile("audio.wav") as f:
                total = len(f)
            parts = chunks(rows, v, cfg["target"], cfg["limit"], total)
            write(Path("gated.jsonl"), rows)
            write(path, [parts])
        else:
            from .schema import Cue
            from .worker_align import align

            rows = [Cue(**r) for r in read(Path("gated.jsonl"))]
            align(cfg, rows, v, read(Path(FILES["chunks"]))[0])
            write(path, rows)
    progress(stage, 1, stage + " OK")


if __name__ == "__main__":
    sys.stdout = sys.stderr
    if sys.stdin.readline().strip() != "go":
        sys.exit(1)
    folders = [Path.cwd(), *map(Path, json.loads(sys.stdin.readline()))]
    for index, folder in enumerate(folders):
        os.chdir(folder)
        cfg = json.loads(Path("job.json").read_text(encoding="utf8"))
        if len(folders) > 1 and (sys.argv[1] != "aligned" or cfg["total"] < 16000):
            raise ValueError("warm_worker requires 16 GB")
        if os.getenv("CINEWEAVE_OCR_CPU") == "1" and sys.argv[1] == "ocr":
            cfg.update(gpu=False, batch=8)
        from . import schema

        schema.index, schema.count = index, len(folders)
        main(sys.argv[1], cfg)
