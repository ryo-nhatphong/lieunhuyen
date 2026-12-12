import itertools
from types import SimpleNamespace

import pytest

from backend.srt_pipeline.chunker import chunks
from backend.srt_pipeline.deduplicator import Speech, dedup, gaps
from backend.srt_pipeline.mapping import clean, recover
from backend.srt_pipeline.schema import SR, Cue, audio
from backend.srt_pipeline.verifier import repair, verify
from backend.srt_pipeline.worker_align import retry


@pytest.mark.parametrize(
    "a,b,expected",
    [
        ("A", "A B", ["A B"]),
        ("A B", "B", ["A B"]),
        ("A one two", "one two, C", ["A one two", "C"]),
        ("A B", "B C", ["A B", "B C"]),
        ("甲你好啊", "你好啊乙", ["甲你好啊", "乙"]),
    ],
)
def test_duplicates(a, b, expected):
    rows = dedup([Cue(a, 0, 1), Cue(b, 1.1, 2)], Speech([]))
    assert [r.text for r in rows] == expected
    assert rows[0].ocr_start == 0 and rows[-1].ocr_end == 2


def test_repeated_speech():
    for duration, n in [(0.6, 2), (0.1, 1)]:
        v = Speech([(0, 0.9), (1.2, 1.2 + duration)])
        assert len(dedup([Cue("Go hello!", 0, 1), Cue("Hello", 1.1, 2)], v)) == n
    assert gaps(
        [Cue("text", 2, 3)], Speech([(0, 1), (1.7, 2.1), (3, 4), (4, 5)]), 6
    ) == [(0, 1), (4, 5)]


def test_mapping():
    text, spans = clean(
        [Cue("【你好】, (AI) 2026！", 0, 1), Cue("[Go]，第2次。", 1, 2)]
    )
    items = [
        SimpleNamespace(text=t, start_time=i, end_time=i + 0.5)
        for i, t in enumerate(["你好", "ai", "2026", "GO", "第2次"])
    ]
    assert recover(text, spans, items, 120) == [(120, 122.5), (123, 124.5)]


def test_invariants():
    v = Speech([(0.2, 1), (2, 4)])
    for pair, reason in [((3, 4), "anchor"), ((0, 0.16), "cps")]:
        c = Cue("Hello world", 0, 1)
        verify(c, pair, v)
        assert (c.start, c.end, c.reason) == (0.2, 1, reason)
    c = Cue("Hello", 0, 4)
    verify(c, (0, 1), Speech([(0, 1)]))
    assert c.end == 1
    verify(c, (0, 1), v)
    assert c.reason == "anchor"
    rows = repair(
        [
            Cue("x", a, b, start=a, end=b)
            for a, b in [(0, 2), (1, 1.01), (1.1, 2), (2.1, 3)]
        ]
    )
    assert all(r.start >= 0 and r.end - r.start >= 250 for r in rows)
    assert all(b.start - a.end >= 50 for a, b in itertools.pairwise(rows))
    assert rows[0].end == 950


def test_retry():
    calls = []

    def infer(group, a, b):
        calls.append((a, b))
        if len(group) > 1:
            raise MemoryError
        return [(a, b)]

    rows = [Cue("a", 0, 40), Cue("b", 40, 80)]
    assert retry(rows, 0, 80 * SR, infer, MemoryError, lambda: None) == calls[1:]
    assert calls == [(0, 80 * SR), (0, 40 * SR), (40 * SR, 80 * SR)]
    assert retry(rows, 0, 30 * SR, infer, MemoryError, lambda: None) == [None, None]


def test_audio(tmp_path):
    import numpy as np
    import soundfile as sf

    p = tmp_path / "sample.wav"
    sf.write(p, np.zeros(SR), SR)
    assert len(audio(100, 120, str(p))) == 20
    p.rename(tmp_path / "done.wav").unlink()
    rows = [
        Cue("a", 0, 119),
        Cue("b", 121, 199),
        Cue("c", 201, 202, True),
        Cue("d", 205, 206),
    ]
    parts = chunks(rows, Speech([(0, 119), (121, 199)]), 120, 150, 210 * SR)
    assert [p["ids"] for p in parts] == [[0], [1]]
    assert parts[0]["end_sample"] == 120 * SR
    assert rows[2].align_mode == rows[3].align_mode == "KEEP_OCR"
