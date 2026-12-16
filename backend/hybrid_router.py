"""
CineWeave Studio v2.2 — Parallel API-Seeded Smart Hybrid Router.

Flow:
1. API Seed: First batch runs on Cloud API (Gemini/DeepSeek) to lock live film tone,
   pronouns, and character names (4 live few-shot pairs).
2. CPU Difficulty Router (~0.02s): Splits remaining cues into contiguous Easy chunks
   (capped at <= 35% of cues, split at scene gaps >= 1.8s) and Hard chunks (36 cues).
3. Parallel 2-Lane Execution + Work-Stealing:
   - API Worker processes Hard chunks, then steals remaining Easy chunks if it finishes first.
   - Local Worker (qwen3.5:9b JSON-locked) processes Easy chunks in parallel using
     a lightweight <2.5 KB dynamic prompt (API seed + per-batch VietPhrase/Glossary + sliding context).
   - 0.001s Quality Gate checks Local output; any rejected cues are escalated to API immediately.
"""
from __future__ import annotations

import re
import threading
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_MODERN_PRONOUN_RE = re.compile(
    r"\b(tôi|bạn|anh ấy|cô ấy|anh ta|cô ta|chúng tôi)\b", re.IGNORECASE
)
# Common ASR homophone / noisy patterns or heavy slang that API handles better
_ASR_NOISE_HINTS = ("在网上", "咸鱼", "许愿", "笑看", "仙村", "时精", "我去", "卧槽", "我靠")
# Honorifics/titles verified from translation_memory.db (safe for Local, NOT unknown character names)
_KNOWN_HONORIFICS = {
    "陛下", "殿下", "前辈", "晚辈", "老祖", "本座", "本尊", "师尊", "师父",
    "师兄", "师姐", "师弟", "师妹", "宗主", "长老", "阁主", "家主", "圣女",
    "圣子", "道友", "公子", "姑娘", "小姐", "少爷", "大人", "领主", "主公",
    "属下", "在下", "阁下", "兄弟", "老板", "队长", "教授", "博士",
}


def _has_unknown_character_name(
    src: str,
    glossary_zh: Set[str],
    qt_engine: Any = None,
) -> bool:
    """Detect probable new/unconfirmed character names so they route safely to Cloud API."""
    if not src or len(src) < 2:
        return False
    # 1. Check qt_engine known proper-name dictionaries (Names.txt / Names2.txt)
    if qt_engine is not None and getattr(qt_engine, "loaded", False):
        names_dict = getattr(qt_engine, "names", None) or {}
        names2_dict = getattr(qt_engine, "names2", None) or {}
        for L in (4, 3, 2):
            for i in range(0, len(src) - L + 1):
                sub = src[i : i + L]
                if sub in glossary_zh or sub in _KNOWN_HONORIFICS:
                    continue
                if sub in names_dict or sub in names2_dict:
                    return True
    # 2. Check compound Chinese surnames (e.g. 慕容, 上官, 欧阳...) followed by 1-2 CJK chars
    try:
        from backend.qt_dictionary import COMPOUND_ZH_SURNAMES
        for sur in COMPOUND_ZH_SURNAMES:
            pos = src.find(sur)
            if pos >= 0 and pos + len(sur) < len(src):
                cand3 = src[pos : pos + len(sur) + 1]
                cand4 = src[pos : pos + len(sur) + 2]
                if cand3 not in glossary_zh and cand4 not in glossary_zh:
                    return True
    except Exception:
        pass
    return False


def _score_cue_easiness(
    cue: Dict[str, Any],
    prev_cue: Optional[Dict[str, Any]],
    next_cue: Optional[Dict[str, Any]],
    glossary_zh: Set[str],
    qt_engine: Any = None,
) -> float:
    """Return easiness score in [0.0, 1.0]. >= 0.60 is considered Easy for Local 9B."""
    src = (cue.get("source_text") or "").strip()
    if not src:
        return 1.0
    cjk_chars = _CJK_RE.findall(src)
    n_cjk = len(cjk_chars)
    if n_cjk == 0:
        return 1.0

    score = 1.0
    # 1. Length penalty: long multi-clause cues go to API
    if n_cjk > 22:
        score -= 0.55
    elif n_cjk > 15:
        score -= 0.25

    # 2. Very short mid-word fragment (e.g. "但本") right before a tight next cue -> Hard
    if n_cjk <= 2 and next_cue is not None:
        gap = int(next_cue.get("start_ms", 0)) - int(cue.get("end_ms", 0))
        if gap < 150:
            score -= 0.45

    # 3. Known ASR homophone noise -> send to API
    for pat in _ASR_NOISE_HINTS:
        if pat in src:
            score -= 0.50
            break

    # 4. New / unconfirmed character name -> route safely to Cloud API!
    if _has_unknown_character_name(src, glossary_zh, qt_engine=qt_engine):
        score -= 0.55

    # Tight rapid-fire banter (both prev and next < 120ms away) -> slightly harder
    if prev_cue is not None and next_cue is not None:
        g1 = int(cue.get("start_ms", 0)) - int(prev_cue.get("end_ms", 0))
        g2 = int(next_cue.get("start_ms", 0)) - int(cue.get("end_ms", 0))
        if g1 < 120 and g2 < 120 and n_cjk >= 12:
            score -= 0.15

    # Bonus if cue contains known locked glossary terms (easier to keep consistent)
    if glossary_zh and any(z in src for z in glossary_zh):
        score += 0.05

    return max(0.0, min(1.0, score))


def classify_and_chunk_cues(
    cues: List[Dict[str, Any]],
    glossary: Optional[List[Dict[str, str]]] = None,
    qt_engine: Any = None,
    max_local_ratio: float = 0.50,
    easy_chunk_size: int = 15,
    hard_chunk_size: int = 36,
    scene_gap_ms: int = 1800,
) -> Tuple[List[List[Dict[str, Any]]], List[List[Dict[str, Any]]], Dict[str, Any]]:
    """
    Split cues into contiguous Easy chunks (capped at max_local_ratio) and Hard chunks.
    Preserves scene boundaries where possible so context is never broken mid-sentence.
    """
    n = len(cues)
    if n == 0:
        return [], [], {"easy_cues": 0, "hard_cues": 0, "easy_ratio": 0.0}

    glossary_zh = {
        (g.get("zh") or "").strip()
        for g in (glossary or [])
        if (g.get("zh") or "").strip()
    }

    scores = [
        _score_cue_easiness(
            cues[i],
            cues[i - 1] if i > 0 else None,
            cues[i + 1] if i + 1 < n else None,
            glossary_zh,
            qt_engine=qt_engine,
        )
        for i in range(n)
    ]

    # Segment into contiguous candidate blocks (~easy_chunk_size, snapping to scene_gap_ms)
    blocks: List[Tuple[int, int, float]] = []
    start = 0
    while start < n:
        end = min(n, start + easy_chunk_size)
        # Look for a scene boundary near `end` (within [-4, +3])
        if end < n:
            best_split = end
            for k in range(max(start + 6, end - 4), min(n, end + 4)):
                gap = int(cues[k].get("start_ms", 0)) - int(cues[k - 1].get("end_ms", 0))
                if gap >= scene_gap_ms:
                    best_split = k
                    break
            end = best_split
        avg_score = sum(scores[start:end]) / max(1, end - start)
        easy_frac = sum(1 for s in scores[start:end] if s >= 0.60) / max(1, end - start)
        blocks.append((start, end, avg_score if easy_frac >= 0.75 else 0.0))
        start = end

    # Select cleanest Easy blocks up to max_local_ratio of total cues
    max_easy_cues = int(n * max_local_ratio)
    eligible = [(idx, s, e, sc) for idx, (s, e, sc) in enumerate(blocks) if sc >= 0.65]
    eligible.sort(key=lambda x: x[3], reverse=True)

    chosen_easy_indices: Set[int] = set()
    easy_count = 0
    for idx, s, e, _ in eligible:
        blen = e - s
        if easy_count + blen <= max_easy_cues:
            chosen_easy_indices.add(idx)
            easy_count += blen

    easy_chunks: List[List[Dict[str, Any]]] = []
    hard_pool: List[Dict[str, Any]] = []
    for idx, (s, e, _) in enumerate(blocks):
        if idx in chosen_easy_indices:
            easy_chunks.append(cues[s:e])
        else:
            hard_pool.extend(cues[s:e])

    hard_chunks = [
        hard_pool[i : i + hard_chunk_size]
        for i in range(0, len(hard_pool), hard_chunk_size)
    ]
    stats = {
        "easy_cues": easy_count,
        "hard_cues": len(hard_pool),
        "easy_ratio": round(easy_count / max(1, n), 3),
        "easy_chunks": len(easy_chunks),
        "hard_chunks": len(hard_chunks),
    }
    return easy_chunks, hard_chunks, stats


def passes_hybrid_quality_gate(
    chunk: List[Dict[str, Any]],
    translated_map: Dict[int, str],
    style_profile: str = "",
    glossary_items: Optional[List[Dict[str, str]]] = None,
) -> Tuple[Dict[int, str], List[Dict[str, Any]]]:
    """
    Fast 0.001s CPU gate on Local output.
    Returns (accepted_map, rejected_cues_for_api).
    """
    is_ancient = any(
        k in (style_profile or "").lower()
        for k in ("co_trang", "tien_hiep", "huyen_huyen", "mat_the_quy_di")
    )
    accepted: Dict[int, str] = {}
    rejected: List[Dict[str, Any]] = []

    for c in chunk:
        cid = int(c["index"])
        src = (c.get("source_text") or "").strip()
        vi = (translated_map.get(cid) or "").strip()
        ok = True
        if not vi or _CJK_RE.search(vi):
            ok = False
        elif len(src) >= 4:
            # Guard against extreme truncation or hallucinated explanation
            ratio = len(vi) / max(1, len(src))
            if ratio < 0.25 or ratio > 6.5:
                ok = False
        if ok and is_ancient and _MODERN_PRONOUN_RE.search(vi):
            ok = False
        if ok and glossary_items:
            vi_low = vi.lower()
            for g in glossary_items:
                zh = (g.get("zh") or "").strip()
                vi_term = (g.get("vi") or "").strip()
                if zh and vi_term and zh in src and vi_term.lower() not in vi_low:
                    ok = False
                    break
        if ok:
            accepted[cid] = vi
        else:
            rejected.append(c)

    # If >40% of a chunk failed, escalate the entire chunk so API keeps seamless context
    if rejected and len(rejected) > len(chunk) * 0.4:
        return {}, list(chunk)
    return accepted, rejected


def run_parallel_hybrid(
    remaining_cues: List[Dict[str, Any]],
    all_cues: List[Dict[str, Any]],
    api_translate_batch_fn: Callable[[List[Dict[str, Any]]], Tuple[int, List[Tuple[str, str]]]],
    local_translate_chunk_fn: Callable[
        [List[Dict[str, Any]], List[Tuple[str, str]]], Dict[int, str]
    ],
    on_local_accepted_fn: Callable[[Dict[int, str], List[Dict[str, Any]]], None],
    glossary: Optional[List[Dict[str, str]]] = None,
    style_profile: str = "",
    qt_engine: Any = None,
    seed_size: int = 36,
    max_local_ratio: float = 0.50,
    api_workers: int = 1,
    local_takeover_on_quota: bool = True,
    cancel_check: Optional[Callable[[], bool]] = None,
    on_status: Optional[Callable[[str], None]] = None,
    quota_error_cls: type = Exception,
) -> Dict[str, Any]:
    """
    Execute API-Seeded Parallel Smart Hybrid translation with work-stealing.
    - Up to 50/50 split (Local <=50% Easy || API >=50% Hard); API steals Easy chunks if it finishes first.
    - If API hits QuotaExhaustedError mid-run and local_takeover_on_quota=True,
      Local AI automatically takes over remaining chunks (in 15-cue sub-batches) instead of halting!
    """
    if not remaining_cues:
        return {
            "api_done": 0, "local_done": 0, "escalated": 0,
            "easy_ratio": 0.0, "quota_error": None, "fatal_error": None,
            "local_takeover": False,
        }

    # --- STEP 1: API Seed (first batch establishes live tone, names & pronouns) ---
    seed_batch = remaining_cues[:seed_size]
    rest_cues = remaining_cues[seed_size:]
    api_quota_hit = False
    api_done = 0
    seed_pairs: List[Tuple[str, str]] = []
    if on_status:
        on_status(f"🌱 Bước mồi API lượt đầu ({len(seed_batch)} câu) để chốt văn phong & xưng hô...")
    try:
        api_done, seed_pairs = api_translate_batch_fn(seed_batch)
    except quota_error_cls as qe:
        if not local_takeover_on_quota:
            return {
                "api_done": 0, "local_done": 0, "escalated": 0,
                "easy_ratio": 0.0, "quota_error": qe, "fatal_error": None,
                "local_takeover": False,
            }
        # API exhausted right at seed -> let Local take over the entire job
        api_quota_hit = True
        rest_cues = remaining_cues
        if on_status:
            on_status("⚠️ API chạm Quota ngay lượt đầu — Local AI tự động gánh toàn bộ!")

    if not rest_cues or (cancel_check and cancel_check()):
        return {
            "api_done": api_done, "local_done": 0, "escalated": 0,
            "easy_ratio": 0.0, "quota_error": None, "fatal_error": None,
            "local_takeover": api_quota_hit,
        }

    # Pick up to 4 clean medium-length pairs from API seed as live style anchor
    live_seed_anchor = [
        (z, v) for z, v in seed_pairs if 5 <= len(z) <= 28 and v and not _CJK_RE.search(v)
    ][:4]

    # --- STEP 2: CPU Difficulty Router (up to 50% Easy for Local, >=50% Hard for API) ---
    easy_chunks, hard_chunks, split_stats = classify_and_chunk_cues(
        rest_cues,
        glossary=glossary,
        qt_engine=qt_engine,
        max_local_ratio=max_local_ratio,
    )
    if on_status and not api_quota_hit:
        on_status(
            f"⚡ Hybrid song song 50/50: Local {split_stats['easy_cues']} câu dễ "
            f"({int(split_stats['easy_ratio']*100)}%) || API {split_stats['hard_cues']} câu khó"
        )

    lock = threading.Lock()
    easy_q: Deque[List[Dict[str, Any]]] = deque(easy_chunks)
    hard_q: Deque[List[Dict[str, Any]]] = deque(hard_chunks)
    escalated_buf: List[Dict[str, Any]] = []
    api_batch_cap = max(seed_size, 36)
    stop_event = threading.Event()
    local_done_event = threading.Event()
    api_done_event = threading.Event()
    api_quota_event = threading.Event()
    if api_quota_hit:
        api_quota_event.set()
        api_done_event.set()

    state: Dict[str, Any] = {
        "api_done": api_done,
        "local_done": 0,
        "escalated": 0,
        "quota_error": None,
        "fatal_error": None,
        "local_takeover": api_quota_hit,
    }

    def _is_cancelled() -> bool:
        return stop_event.is_set() or bool(cancel_check and cancel_check())

    def _local_worker() -> None:
        try:
            while not _is_cancelled():
                takeover_mode = False
                with lock:
                    if easy_q:
                        chunk = easy_q.popleft()
                    elif api_quota_event.is_set() and local_takeover_on_quota and hard_q:
                        # API hit quota -> Local takes over Hard chunks in 15-cue slices so job finishes!
                        big = hard_q.popleft()
                        chunk = big[:15]
                        if len(big) > 15:
                            hard_q.appendleft(big[15:])
                        takeover_mode = True
                    else:
                        chunk = None
                if chunk is None:
                    # Wait briefly if API is still running (in case API hits quota later and needs Local takeover!)
                    if local_takeover_on_quota and not api_done_event.is_set():
                        api_done_event.wait(timeout=0.25)
                        continue
                    with lock:
                        if api_quota_event.is_set() and (hard_q or easy_q):
                            continue
                    break
                try:
                    raw_map = local_translate_chunk_fn(chunk, live_seed_anchor)
                    accepted, rejected = passes_hybrid_quality_gate(
                        chunk, raw_map, style_profile=style_profile, glossary_items=glossary
                    )
                    # In quota takeover mode (API is dead), accept any non-empty CJK-free translation so cues aren't lost
                    if takeover_mode and rejected:
                        for c in list(rejected):
                            cid = int(c["index"])
                            val = (raw_map.get(cid) or "").strip()
                            if val and not _CJK_RE.search(val):
                                accepted[cid] = val
                                rejected.remove(c)
                except Exception:
                    accepted, rejected = {}, list(chunk)

                if accepted:
                    on_local_accepted_fn(accepted, chunk)
                    with lock:
                        state["local_done"] += len(accepted)
                if rejected and not api_quota_event.is_set():
                    with lock:
                        state["escalated"] += len(rejected)
                        escalated_buf.extend(rejected)
                        while len(escalated_buf) >= api_batch_cap:
                            hard_q.append(escalated_buf[:api_batch_cap])
                            del escalated_buf[:api_batch_cap]
        finally:
            with lock:
                if escalated_buf and not api_quota_event.is_set():
                    hard_q.append(list(escalated_buf))
                    escalated_buf.clear()
            local_done_event.set()

    num_api_workers = max(1, int(api_workers))
    active_api_count = [num_api_workers]

    def _api_worker() -> None:
        try:
            if api_quota_event.is_set():
                return
            while not _is_cancelled() and not api_quota_event.is_set():
                chunk = None
                with lock:
                    if hard_q:
                        chunk = hard_q.popleft()
                    elif easy_q:
                        # Work-stealing: merge multiple small Easy chunks up to api_batch_cap (36) into 1 API call!
                        chunk = []
                        while easy_q and len(chunk) + len(easy_q[-1]) <= api_batch_cap:
                            chunk.extend(easy_q.pop())
                        if not chunk and easy_q:
                            chunk = easy_q.pop()
                if chunk is None:
                    if local_done_event.is_set() or (not easy_q and not hard_q and not escalated_buf):
                        with lock:
                            if not hard_q and not easy_q and not escalated_buf:
                                break
                    else:
                        local_done_event.wait(timeout=0.25)
                    continue
                try:
                    cnt, _ = api_translate_batch_fn(chunk)
                    with lock:
                        state["api_done"] += cnt
                except quota_error_cls as qe:
                    with lock:
                        if local_takeover_on_quota:
                            hard_q.appendleft(chunk)
                            if escalated_buf:
                                hard_q.append(list(escalated_buf))
                                escalated_buf.clear()
                            state["local_takeover"] = True
                            api_quota_event.set()
                            if on_status:
                                on_status("⚠️ API chạm Quota giữa chừng — Local AI tự động gánh nốt phần còn lại!")
                        else:
                            state["quota_error"] = qe
                            stop_event.set()
                    break
                except Exception as err:
                    with lock:
                        state["fatal_error"] = err
                    stop_event.set()
                    break
        finally:
            with lock:
                active_api_count[0] -= 1
                if active_api_count[0] <= 0:
                    api_done_event.set()

    t_local = threading.Thread(target=_local_worker, name="hybrid-local", daemon=True)
    api_threads = [
        threading.Thread(target=_api_worker, name=f"hybrid-api-{i+1}", daemon=True)
        for i in range(num_api_workers)
    ]
    t_local.start()
    for t in api_threads:
        t.start()
    t_local.join()
    for t in api_threads:
        t.join()

    state["easy_ratio"] = split_stats["easy_ratio"]
    state["split_stats"] = split_stats
    return state
