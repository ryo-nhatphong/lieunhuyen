import re

from .deduplicator import Speech
from .schema import SR, Cue, audio


def chunks(rows: list[Cue], v: Speech, target: int, limit: int, total: int) -> list:
    ids = []
    for i, c in enumerate(rows):
        if c.is_sign or not v.hits(c.ocr_start - 0.5, c.ocr_end + 0.5):
            c.align_mode = "KEEP_OCR"
        elif c.ocr_end - c.ocr_start > limit or c.ocr_start * SR >= total:
            c.align_mode = "SNAP"
        else:
            ids.append(i)
    result = []
    prev = 0
    while ids:
        first = rows[ids[0]]
        start = max(prev, round((first.ocr_start - 0.5) * SR), 0)
        cap = min(total, start + limit * SR)
        goal = start + target * SR
        options = []
        for k, i in enumerate(ids, 1):
            c = rows[i]
            end = round(c.ocr_end * SR)
            if end > cap:
                break
            if k == len(ids):
                options = [(0, 0, k, min(cap, end + SR // 2))]
                break
            nxt = rows[ids[k]].ocr_start
            cut = min(cap, round((c.ocr_end + nxt) * SR / 2), end + SR // 2)
            options.append((3, -k, k, cut))
            if cut < goal - 20 * SR:
                continue
            if nxt - c.ocr_end >= 0.35:
                left = c.ocr_end
                for x, y in v.hits(left, nxt) + [(nxt, nxt)]:
                    if x - left >= 0.25:
                        mid = round((left + x) * SR / 2)
                        if goal - 20 * SR <= mid <= cap:
                            options.append((1, abs(mid - goal), k, mid))
                    left = max(left, y)
            if re.search(r"[.!?。！？…]$", c.text):
                data = audio(cut - 320, cut + 320)
                if len(data):
                    options.append((2, float((data**2).mean()), k, cut))
        if not options:
            rows[ids.pop(0)].align_mode = "SNAP"
            continue
        _, _, k, prev = min(options)
        result.append(
            {
                "start_sample": start,
                "end_sample": prev,
                "chunk_offset_sec": start / SR,
                "ids": ids[:k],
            }
        )
        ids = ids[k:]
    return result
