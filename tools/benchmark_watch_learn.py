"""Compare QA15 and Watch & Learn v2 using only generated subtitles and temporary databases."""
import argparse
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.knowledge_tm import KnowledgeTM
from backend import watch_learn as wl


def baseline_class(path):
    """Load the comparison class from a trusted clean QA15 checkout supplied by the operator."""
    marker = "knowledge_tm = KnowledgeTM()"
    source = path.read_text(encoding="utf-8")
    if marker not in source:
        raise ValueError("Expected QA15's backend/knowledge_tm.py")
    module = ModuleType("qa15_reference")
    exec(compile(source.rsplit(marker, 1)[0], str(path), "exec"), module.__dict__)
    return module.KnowledgeTM


def data(i):
    return {"index": i, "source_text": f"场景编号{i}侠客今日守住山门",
            "translated_text": f"Hiệp khách hôm nay giữ sơn môn ở cảnh {i}.",
            "speaker": "Đệ tử", "listener": "Sư tôn", "scene_genre": "vo_hiep"}


def ms_since(start):
    return (time.perf_counter() - start) * 1000


def p95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def performance(old, new):
    for label, db in [("QA15", old), ("Watch & Learn v2", new)]:
        db.save_batch([data(i) for i in range(10000)], "auto:co_trang")
        writes = []
        for offset in range(10000, 12000, 250):
            batch = [data(i) for i in range(offset, offset+250)]
            start = time.perf_counter()
            db.save_batch(batch, "auto:co_trang")
            writes.append(ms_since(start))
        reads = []
        batch = [data(i) for i in range(9900,10000)] + [data(i) for i in range(50000,50100)]
        for _ in range(40):
            start = time.perf_counter()
            hits, misses = db.lookup_batch(batch, "auto:co_trang")
            reads.append(ms_since(start))
            assert len(hits) == len(misses) == 100
        print(f"{label}: save 250 median={statistics.median(writes):.2f} ms; "
              f"legacy lookup 200 p95={p95(reads):.2f} ms")


def quality(old, new):
    train = [data(i) for i in range(200)]
    old.save_batch(train, "auto:co_trang", source_engine="user")
    for row in train:
        wl.save_approved(new, "series-train", "vo_hiep", "auto:co_trang", row, row["translated_text"])
    # A held-out generated episode repeats the source across both matching and changed roles.
    # Additional examples from another series use identical text to detect scope leakage.
    same = train[:100]
    wrong_role = [dict(row, listener="Sư đệ") for row in train[100:150]]
    another_series = train[150:]
    old_hits, old_misses = old.lookup_batch(same + wrong_role + another_series, "auto:co_trang")
    reads = []
    for _ in range(40):
        start = time.perf_counter()
        v2_hits, v2_misses = wl.lookup(new,"series-train","vo_hiep","auto:co_trang",same+wrong_role)
        outside_hits, outside_misses = wl.lookup(new,"other-series","vo_hiep","auto:co_trang",another_series)
        reads.append(ms_since(start))
    unexpected_old = sum(i >= 100 for i in old_hits)
    unexpected_new = sum(i >= 100 for i in v2_hits) + len(outside_hits)
    assert unexpected_old == 100 and unexpected_new == 0
    print(f"Held-out generated set (n=200): QA15 wrong auto-fill={unexpected_old}, "
          f"new wrong auto-fill={unexpected_new}; cues sent for fresh translation review "
          f"{len(old_misses)} → {len(v2_misses)+len(outside_misses)}; "
          f"new scoped lookup p95={p95(reads):.2f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-file", required=True, type=Path, help="trusted QA15 backend/knowledge_tm.py")
    args = parser.parse_args()
    old_type = baseline_class(args.baseline_file)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        performance(old_type(root / "old-perf.db"), KnowledgeTM(root / "new-perf.db"))
        quality(old_type(root / "old-quality.db"), KnowledgeTM(root / "new-quality.db"))
