import base64
import socket
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

from .schema import Cue, progress


def fix(cfg: dict, rows: list[Cue]) -> None:
    import requests

    candidates = sorted((c for c in rows if c.needs_vlm), key=lambda c: c.mean_conf)
    limit = int(len(rows) * cfg["budget"])
    if len(candidates) > limit:
        progress("vlm", 0, f"VLM budget {limit}/{len(candidates)}")
    todo = candidates[:limit]
    if not todo or not cfg["gpu"]:
        return
    root = Path(cfg["models"])
    exe = root.parent / "llama" / "llama-server.exe"
    model = root / ("PaddleOCR-VL-1.6-" + cfg["quant"] + ".gguf")
    proj = root / "PaddleOCR-VL-1.6-mmproj.gguf"
    if not all(p.is_file() for p in (exe, model, proj)):
        progress("vlm", 0, "Missing llama-server/GGUF/mmproj, keeping OCR")
        return
    from .hardware import memory

    if memory()[2] < 2048:
        progress("vlm", 0, "Less than 2 GiB free, keeping OCR")
        return
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with requests.Session() as client, closing(sqlite3.connect("frames.sqlite")) as db:
        client.trust_env = False
        proc = subprocess.Popen(
            [
                str(exe),
                "-m",
                str(model),
                "--mmproj",
                str(proj),
                "--temp",
                "0",
                "-ngl",
                "99",
                "-c",
                str(cfg["ctx"]),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            stdout=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("llama-server exited")
                try:
                    if client.get(url + "/health", timeout=1).ok:
                        break
                except requests.RequestException:
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError("llama-server timeout")
            for i, c in enumerate(todo):
                blob = db.execute(
                    "select data from frames where rowid=?", (c.frame,)
                ).fetchone()[0]
                data = "data:image/jpeg;base64," + base64.b64encode(blob).decode()
                content = [
                    {"type": "image_url", "image_url": {"url": data}},
                    {"type": "text", "text": "OCR:"},
                ]
                res = client.post(
                    url + "/v1/chat/completions",
                    json={
                        "temperature": 0,
                        "messages": [{"role": "user", "content": content}],
                    },
                    timeout=45,
                )
                res.raise_for_status()
                c.text = (
                    res.json()["choices"][0]["message"]["content"].strip() or c.text
                )
                progress("vlm", (i + 1) / len(todo), "VLM")
        except (
            requests.RequestException,
            RuntimeError,
            KeyError,
            ValueError,
            IndexError,
        ) as e:
            progress("vlm", 0, str(e))
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
