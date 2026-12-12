import os
import subprocess
from pathlib import Path

from .schema import SR, progress, write


def run(cfg: dict, path: Path) -> None:
    import numpy as np
    import onnxruntime as ort
    import soundfile as sf

    if not Path("audio.wav").exists():
        proc = subprocess.run(
            [
                cfg["ffmpeg"],
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                cfg["video"],
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "pending.wav",
            ],
            check=False,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode:
            error = proc.stderr.decode(errors="replace")
            if "does not contain any stream" not in error:
                raise RuntimeError(error)
            with sf.SoundFile(
                "pending.wav", "w", samplerate=SR, channels=1, subtype="PCM_16"
            ):
                pass
            progress("vad", 1, "No audio, keeping OCR")
        os.replace("pending.wav", "audio.wav")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(Path(cfg["models"]) / "silero.onnx"),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )
    state = np.zeros((2, 1, 128), np.float32)
    context = np.zeros(64, np.float32)
    segments = []
    start = None
    last = 0
    with sf.SoundFile("audio.wav") as wav:
        for i, block in enumerate(
            wav.blocks(blocksize=512, dtype="float32", fill_value=0)
        ):
            data = np.concatenate([context, block])
            prob, state = session.run(
                None,
                {"input": data[None], "state": state, "sr": np.array(SR, np.int64)},
            )
            context = block[-64:]
            if prob.item() >= (0.5 if start is None else 0.35):
                if start is None:
                    start = i * 512
                last = min(len(wav), (i + 1) * 512)
            if start is not None and i * 512 - last >= 0.12 * SR:
                if last - start >= 0.096 * SR:
                    segments.append((start / SR, last / SR))
                start = None
            if i % 500 == 0:
                progress("vad", i * 512 / len(wav), "Silero VAD")
    if start is not None:
        segments.append((start / SR, last / SR))
    write(path, segments)
