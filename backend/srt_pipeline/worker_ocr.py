from __future__ import annotations

from collections.abc import Iterator
from itertools import batched
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from rapidocr import RapidOCR

import math
import re
import sqlite3
import subprocess
from collections import Counter, deque
from contextlib import closing
from pathlib import Path
from statistics import mean, median

import cv2
import numpy as np
from rapidfuzz.distance import Levenshtein as lev

from .schema import CJK, Cue, norm, progress, write


def frames(cfg: dict) -> Iterator[tuple[int, np.ndarray]]:
    w, h, x, y = cfg["roi"]
    size = w * h * 3
    count = 0
    for hw in [True, False] if cfg["gpu"] else [False]:
        args = [cfg["ffmpeg"], "-nostdin", "-loglevel", "error"]
        if hw:
            args += ["-hwaccel", "cuda"]
        args += [
            "-i",
            cfg["video"],
            "-an",
            "-vf",
            f"fps={cfg['fps']},crop={w}:{h}:{x}:{y},format=bgr24",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ]
        with subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            bufsize=size * 2,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as p:
            i = 0
            try:
                while data := p.stdout.read(size):
                    if len(data) != size:
                        break
                    if i >= count:
                        yield i, np.frombuffer(data, np.uint8).reshape(h, w, 3)
                        count = i + 1
                    i += 1
                if not p.wait() and count:
                    return
            finally:
                if p.poll() is None:
                    p.kill()
        progress("ocr", 0, "NVDEC unavailable, retry CPU")
    raise RuntimeError("FFmpeg decode failed")


def sample(cfg: dict) -> Iterator[tuple[int, np.ndarray]]:
    prev = last = None
    pending = False
    force = -100
    for i, img in frames(cfg):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        grad = cv2.convertScaleAbs(cv2.Sobel(gray, cv2.CV_16S, 1, 0))
        mask = cv2.bitwise_and(
            cv2.threshold(grad, 40, 255, cv2.THRESH_BINARY)[1],
            cv2.adaptiveThreshold(
                gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, -3
            ),
        )
        union = cv2.countNonZero(mask | prev) if prev is not None else 0
        diff = 1 - cv2.countNonZero(mask & prev) / union if union else 0
        prev = mask
        check = i - force >= 2.5 * cfg["fps"]
        if pending or check:
            small = cv2.resize(mask, (9, 8), interpolation=cv2.INTER_AREA)
            key = int.from_bytes(np.packbits(small[:, :-1] > small[:, 1:]), "big")
            if check or last is None or (last ^ key).bit_count() > 2:
                yield i, img
                last, force = key, i
        pending = diff >= 0.18 or (pending and diff >= 0.12)


def recognize(
    engine: RapidOCR, batch: tuple, history: deque, free: int
) -> Iterator[tuple[int, np.ndarray, int, str, float, float]]:
    boxes = []
    crops = []
    detector = engine._load_det_model()
    preprocess = detector.get_preprocess()
    # Dynamic NCHW. Bound detector activations separately from the recognition batch.
    first = preprocess(batch[0][1])
    pixels = first.shape[-1] * first.shape[-2]
    capacity = max(1, (free - 1536) * 1048576 // (pixels * 768))
    for part in batched(batch, min(len(batch), capacity)):
        data = np.concatenate(
            [first if img is batch[0][1] else preprocess(img) for _, img in part]
        )
        predictions = detector.session(data)
        for n, (_, img) in enumerate(part):
            bs, _ = detector.postprocess_op(predictions[n : n + 1], img.shape[:2])
            bs = detector.sorted_boxes(bs) if len(bs) else []
            boxes.append(bs)
            crops.extend(engine.crop_text_regions(img, bs))
        del predictions, data
    if crops:
        result = engine.recognize_txt(crops)
        texts = iter(zip(result.txts, result.scores, result.word_results))
    for (i, img), bs in zip(batch, boxes):
        groups = [[], []]
        for box in bs:
            txt, score, info = next(texts)
            if not norm(txt) or score < 0.35:
                continue
            dx, dy = box[1] - box[0]
            h = float(np.linalg.norm(box[3] - box[0]))
            y = float(box[:, 1].mean())
            mh, my = map(median, zip(*history)) if history else (h, img.shape[0] / 2)
            sign = (
                abs(math.degrees(math.atan2(dy, dx))) > 10
                or abs(h - mh) > 0.35 * mh
                or abs(y - my) > max(mh * 1.6, img.shape[0] * 0.38)
            )
            if not sign:
                history.append((h, y))
            groups[int(sign)].append((txt, score, min(info.confs or [score])))
        for sign, g in enumerate(groups):
            yield (
                i,
                img,
                sign,
                " ".join(t for t, _, _ in g),
                mean(s for _, s, _ in g) if g else 0,
                min((m for _, _, m in g), default=0),
            )


def similar(a: str, b: str, gap: float) -> bool:
    x, y = sorted((norm(a), norm(b)), key=len)
    sim = lev.normalized_similarity
    return sim(x, y) >= 0.85 or (
        gap <= 0.5 and max(sim(x, y[: len(x)]), sim(x, y[-len(x) :])) >= 0.9
    )


def finish(group: list, end: float, sign: int, db: sqlite3.Connection) -> Cue:
    mid = group[1:-1] if len(group) > 2 else group
    scores = Counter()
    for _, t, s, _, _, _ in mid:
        scores[t] += s
    text = max(scores, key=lambda t: (scores[t], len(t)))
    for t in scores:
        if len(t) > len(text) and (t.startswith(text) or t.endswith(text)):
            text = t
    conf = mean(r[2] for r in mid)
    agreement = sum(r[1] == text for r in mid) / len(mid)
    odd = "�" in text or (CJK.search(text) and re.search("[a-zA-Z]{2,}", text))
    need = bool(conf < 0.88 or min(r[3] for r in mid) < 0.7 or agreement < 0.75 or odd)
    frame = -1
    if need:
        best = max(mid, key=lambda r: r[4])
        frame = db.execute("insert into frames(data) values (?)", (best[5],)).lastrowid
        db.commit()
    text = re.sub(r"(?<=[\u3400-\u9fff，。！？：、]) +(?=[\u3400-\u9fff])", "", text)
    return Cue(text, group[0][0], end, bool(sign), conf, need, frame)


def run(cfg: dict, path: Path) -> None:
    import onnxruntime as ort

    if cfg["gpu"]:
        if cfg["free"] < 4096:
            cfg = dict(cfg, batch=min(8, cfg["batch"]))
            progress("ocr", 0, "Low VRAM, limiting recognition batch to 8")
        ort.preload_dlls(directory="")
    from rapidocr import ModelType, RapidOCR

    kind = ModelType(cfg["size"])
    engine = RapidOCR(
        params={
            "Global.use_cls": False,
            "Global.use_vertical_padding": False,
            "Global.return_word_box": True,
            "Global.log_level": "warning",
            "EngineConfig.onnxruntime.use_cuda": cfg["gpu"],
            "EngineConfig.onnxruntime.intra_op_num_threads": 2 if cfg["gpu"] else -1,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Det.model_type": kind,
            "Rec.model_type": kind,
            "EngineConfig.onnxruntime.cuda_ep_cfg.cudnn_conv_algo_search": "HEURISTIC",
            "Det.limit_side_len": 736,
            "Det.limit_type": "min",
            "Rec.rec_batch_num": cfg["batch"],
            **{
                k + ".model_path": str(
                    Path(cfg["models"]) / f"PP-OCRv6_{k.lower()}_{kind.value}.onnx"
                )
                for k in ("Det", "Rec")
            },
        }
    )
    groups = [[], []]
    detector = engine._load_det_model().session.session
    recognizer = engine._load_rec_model().session.session

    def providers() -> str:
        return (
            f"DET {detector.get_providers()[0]} / REC {recognizer.get_providers()[0]}"
        )

    progress("ocr", 0, providers())
    out = []
    history = deque(maxlen=80)

    with closing(sqlite3.connect("frames.sqlite")) as db:
        db.execute("create table if not exists frames(data blob)")
        db.execute("delete from frames")
        db.commit()
        for batch in batched(sample(cfg), cfg["batch"]):
            for i, img, sign, t, s, m in recognize(
                engine, batch, history, cfg["free"] if cfg["gpu"] else 0
            ):
                group = groups[sign]
                ts = i / cfg["fps"]
                if group and (not t or not similar(group[-1][1], t, ts - group[-1][0])):
                    out.append(finish(group, ts, sign, db))
                    group.clear()
                if t:
                    sharp = cv2.Laplacian(img, cv2.CV_32F).var()
                    group.append(
                        (ts, t, s, m, sharp, cv2.imencode(".jpg", img)[1].tobytes())
                    )
                    if len(group) > 64:
                        group.pop(1)
            progress("ocr", ts / cfg["duration"], f"OCR {len(out)} | {providers()}")
        for sign, g in enumerate(groups):
            if g:
                out.append(finish(g, cfg["duration"], sign, db))
    write(path, sorted(out, key=lambda r: r.ocr_start))
