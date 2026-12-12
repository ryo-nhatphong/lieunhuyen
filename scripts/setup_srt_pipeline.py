"""Install the two isolated Windows environments from the project root."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.srt_pipeline.hardware import FLAGS, profile

HOME = ROOT / "runtime/srt"
MODELS = HOME / "models"
SHA = {
    "small": [
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
        "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    ],
    "medium": [
        "92078b7355007ccfffcd4c8cd441a3afd4538904d06881b29a155e1e679907c2",
        "eef444829dbbe18d7fea59a3f6eb75647518d2b3a9568d27c92e42940204894b",
    ],
}


def run(*args: str | Path) -> None:
    subprocess.run(args, check=True, cwd=ROOT, creationflags=FLAGS)


def fetch(url: str, name: str, sha: str) -> None:
    dest = MODELS / name
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
        return
    tmp = dest.with_suffix(".partial")
    with urllib.request.urlopen(url, timeout=120) as src, tmp.open("wb") as out:
        shutil.copyfileobj(src, out)
    if hashlib.sha256(tmp.read_bytes()).hexdigest() != sha:
        raise ValueError("SHA256 " + name)
    os.replace(tmp, dest)


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--hybrid", action="store_true")
    args.add_argument("--vlm-models", action="store_true")
    options = args.parse_args()
    hybrid = options.hybrid
    MODELS.mkdir(parents=True, exist_ok=True)
    cfg = profile()
    print(cfg)
    for stage in ["ocr", "align"] if cfg["gpu"] else ["ocr"]:
        exe = HOME / stage / "Scripts/python.exe"
        if not exe.exists():
            run(sys.executable, "-m", "venv", HOME / stage)
        run(exe, "-m", "pip", "install", "-r", f"requirements_{stage}.txt")
    size = cfg["size"]
    for kind, sha in zip(["det", "rec"], SHA[size]):
        name = f"PP-OCRv6_{kind}_{size}.onnx"
        fetch(
            f"https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/{kind}/{name}",
            name,
            sha,
        )
    fetch(
        "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx",
        "silero.onnx",
        "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    )
    if cfg["gpu"] and options.vlm_models:
        hashes = {
            "Q4_K_M": "6bfa70392daf88a2562be8a2d0cff5061134f715d2d04a1d7b630a0950313f45",
            "Q8_0": "2bda93a416339f2d9f06accae505600544a9e72cc159d0cd1af4c0f679866e1c",
            "mmproj": "204d757d7610d9b3faab10d506d69e5b244e32bf765e2bab2d0167e65e0a058a",
        }
        for kind in (cfg["quant"], "mmproj"):
            name = f"PaddleOCR-VL-1.6-{kind}.gguf"
            fetch(
                "https://huggingface.co/SanjeevSOLANKI/PaddleOCR-VL-1.6-GGUF/resolve/main/"
                + name,
                name,
                hashes[kind],
            )
    if cfg["gpu"]:
        for stage, model in [("align", "ForcedAligner"), ("asr", "ASR")]:
            if stage == "asr" and not hybrid:
                continue
            run(
                exe,
                "-c",
                "from huggingface_hub import snapshot_download; import sys; "
                'snapshot_download(sys.argv[1], local_dir=sys.argv[2], allow_patterns=["*.json","*.txt","*.safetensors"])',
                f"Qwen/Qwen3-{model}-0.6B",
                MODELS / stage,
            )


if __name__ == "__main__":
    main()
