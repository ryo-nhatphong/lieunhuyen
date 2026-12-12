import re
from bisect import bisect_right

from .schema import CJK, Cue, norm


class Speech:
    def __init__(self, segments: list):
        self.segments = segments
        self.ends = [b for a, b in segments]

    def hits(self, a: float, b: float) -> list:
        out = []
        for i in range(bisect_right(self.ends, a), len(self.ends)):
            x, y = self.segments[i]
            if x >= b:
                break
            out.append((x, y))
        return out


def rate_ok(text: str, duration: float) -> bool:
    low, high = (1.2, 13) if CJK.search(text) else (3.5, 30)
    return duration > 0 and low <= len(norm(text)) / duration <= high


def protected(a: Cue, b: Cue, v: Speech) -> bool:
    left = v.hits(a.ocr_start, a.ocr_end)
    right = v.hits(b.ocr_start, b.ocr_end)
    seconds = sum(min(y, b.ocr_end) - max(x, b.ocr_start) for x, y in right)
    return bool(
        left
        and right
        and right[0][0] - left[-1][1] >= 0.25
        and rate_ok(b.text, seconds)
    )


def overlap(a: str, b: str) -> int:
    x, y = norm(a), norm(b)
    for n in range(min(len(x), len(y)), 0, -1):
        if n * 4 < min(len(x), len(y)):
            break
        if x[-n:] != y[:n]:
            continue
        if len(CJK.findall(y[:n])) >= 3:
            return n
        words = lambda s: re.findall(r"[^\W_]+", s.lower())
        l, r = words(a), words(b)
        for k in range(2, min(len(l), len(r)) + 1):
            if l[-k:] == r[:k] and len("".join(r[:k])) == n:
                return n
    return 0


def dedup(rows: list[Cue], v: Speech) -> list[Cue]:
    from rapidfuzz.distance import Levenshtein as lev

    out = []
    for b in rows:
        if (
            out
            and not (b.is_sign or out[-1].is_sign)
            and b.ocr_start - out[-1].ocr_end <= 0.45
        ):
            a = out[-1]
            x, y = norm(a.text), norm(b.text)
            if x and y:
                prefix = (
                    len(x) < len(y) and lev.normalized_similarity(x, y[: len(x)]) >= 0.9
                )
                suffix = (
                    len(y) <= len(x)
                    and lev.normalized_similarity(y, x[-len(y) :]) >= 0.9
                )
                if prefix or (suffix and not protected(a, b, v)):
                    if prefix:
                        a.text = b.text
                    a.ocr_end = max(a.ocr_end, b.ocr_end)
                    continue
                n = overlap(a.text, b.text)
                if n and n < len(y) and not protected(a, b, v):
                    b.text = b.text[
                        [i for i, c in enumerate(b.text) if c.isalnum()][n] :
                    ]
        out.append(b)
    return out


def gaps(rows: list[Cue], v: Speech, duration: float) -> list:
    start = 0.0
    result = []
    for a, b in [(r.ocr_start - 0.2, r.ocr_end + 0.2) for r in rows] + [
        (duration, duration)
    ]:
        if a - start >= 1:
            result.extend((x, y) for x, y in v.hits(start, a) if x >= start and y <= a)
        start = max(start, b)
    return result
