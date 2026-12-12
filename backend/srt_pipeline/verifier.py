from .deduplicator import Speech, rate_ok
from .schema import Cue


def verify(c: Cue, pair: tuple | None, v: Speech) -> None:
    a, b = c.ocr_start, c.ocr_end
    if c.align_mode == "KEEP_OCR":
        c.start, c.end = a, b
        return
    if pair:
        x, y = pair
        if abs(x - a) > 2 or (b - y > 2 and v.hits(y, b)):
            c.reason = "anchor"
        elif not rate_ok(c.text, y - x):
            c.reason = "cps"
        else:
            c.start, c.end = x, y
            return
    else:
        c.reason = c.reason or "vad"
    hits = v.hits(a, b)
    c.start, c.end = (max(a, hits[0][0]), min(b, hits[-1][1])) if hits else (a, b)


def repair(rows: list[Cue]) -> list[Cue]:
    out = []
    for r in rows:
        a = max(0, round(r.start * 1000))
        b = max(a + 250, round(r.end * 1000))
        while out and a - out[-1].start < 300:
            prev = out.pop()
            r.text = prev.text + " " + r.text
            r.reason = "merged: insufficient gap"
            a, b = min(a, prev.start), max(b, prev.end)
        if out:
            prev = out[-1]
            prev.end = min(prev.end, a - 50)
        r.start, r.end = a, b
        out.append(r)
    for i, r in enumerate(out):
        if r.align_mode != "KEEP_OCR":
            r.start = max(out[i - 1].end + 50 if i else 0, r.start - 40)
            r.end = (
                min(r.end + 100, out[i + 1].start - 50)
                if i + 1 < len(out)
                else r.end + 100
            )
    return out


def srt(rows: list[Cue]) -> str:
    def stamp(ms: int) -> str:
        m, rem = divmod(int(ms), 60000)
        return f"{m // 60:02}:{m % 60:02}:{rem // 1000:02},{rem % 1000:03}"

    return "".join(
        f"{i}\n{stamp(c.start)} --> {stamp(c.end)}\n{c.text}\n\n"
        for i, c in enumerate(rows, 1)
    )
