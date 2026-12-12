import re
from difflib import SequenceMatcher

from .schema import Cue, norm


def clean(rows: list[Cue]) -> tuple[str, list]:
    text = ""
    spans = []
    for r in rows:
        s = re.sub(r"[【】\[\]()]", "", r.text)
        spans.append((len(text), len(text) + len(s)))
        text += s + " "
    return text.rstrip(), spans


def recover(text: str, spans: list, items: list, offset: float) -> list:
    times = []
    aligned = ""
    for item in items:
        s = norm(item.text)
        aligned += s
        times.extend([(offset + item.start_time, offset + item.end_time)] * len(s))
    indices = [i for i, c in enumerate(text) if c.isalnum()]
    matches = {}
    for a, b, n in SequenceMatcher(
        None, norm(text), aligned, autojunk=False
    ).get_matching_blocks():
        for j in range(n):
            matches[indices[a + j]] = times[b + j]
    result = []
    for a, b in spans:
        hits = [matches[i] for i in range(a, b) if i in matches]
        result.append(
            (hits[0][0], hits[-1][1])
            if hits and len(hits) >= 0.7 * len(norm(text[a:b]))
            else None
        )
    return result
