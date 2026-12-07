from contextlib import contextmanager
from difflib import SequenceMatcher
import hashlib
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend import film_names
from backend.config import BASE_DIR, DATA_DIR


def _resolve_knowledge_dir() -> Path:
    # Prefer shared ecosystem knowledge folder if running inside D:\AI Local,
    # fallback to app-local data/knowledge for standalone cloned copies (Rule 12).
    ecosystem_root = BASE_DIR.parent.parent
    shared_dir = ecosystem_root / "knowledge"
    if ecosystem_root.name.lower() == "ai local" or shared_dir.exists():
        shared_dir.mkdir(parents=True, exist_ok=True)
        return shared_dir
    local_dir = DATA_DIR / "knowledge"
    local_dir.mkdir(parents=True, exist_ok=True)
    return local_dir


KNOWLEDGE_DIR = _resolve_knowledge_dir()
TM_DB_PATH = KNOWLEDGE_DIR / "translation_memory.db"

_PUNCT_RE = re.compile(r"[\s\u3000,，。\.!！?？;；:：\"'“”‘’、]+")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_REPEAT_LOOP_RE = re.compile(r"(\b\w+(?:\s+\w+){0,2}\b)(?:\s*[,，.]?\s*\1){3,}", re.IGNORECASE)

MIN_AUTO_CACHE_ZH_LEN = 6

_STOP_ZH_BIGRAMS = {
    "的是", "我们", "你们", "他们", "她们", "什么", "没有", "不是", "这个", "那个",
    "怎么", "可以", "已经", "就是", "还是", "因为", "所以", "但是", "如果", "知道",
    "觉得", "一下", "一个", "自己", "现在", "时候", "这样", "那样", "这里", "那里",
    "不会", "不能", "不要", "这么", "那么", "真的", "可能", "应该", "其实", "然后",
}


def normalize_zh_key(text: str) -> str:
    """Normalize Chinese text for fast exact/near-exact Translation Memory hashing."""
    cleaned = _PUNCT_RE.sub("", (text or "").strip())
    return cleaned


def hash_zh_key(norm_text: str) -> str:
    return hashlib.sha1(norm_text.encode("utf-8")).hexdigest()


def extract_zh_bigrams(text: str, max_tokens: int = 32) -> List[str]:
    """Extract overlapping 2-char CJK bigrams for lightweight SQLite FTS5 contextual retrieval."""
    cjk = "".join(_CJK_CHAR_RE.findall(text or ""))
    if len(cjk) < 2:
        return [cjk] if cjk else []
    seen = set()
    out: List[str] = []
    for i in range(len(cjk) - 1):
        bg = cjk[i : i + 2]
        if bg not in seen:
            seen.add(bg)
            out.append(bg)
            if len(out) >= max_tokens:
                break
    return out


def is_clean_translation(src: str, vi: str, is_user_edit: bool = False) -> bool:
    """Clean Learning Gate: block CJK leftovers, repetitive hallucinations, or severe truncation."""
    src_s = (src or "").strip()
    vi_s = (vi or "").strip()
    if not src_s or not vi_s:
        return False
    if _CJK_CHAR_RE.search(vi_s):
        return False
    if is_user_edit:
        return True
    if _REPEAT_LOOP_RE.search(vi_s):
        return False
    norm_src = normalize_zh_key(src_s)
    if len(norm_src) >= 8:
        vi_words = len(vi_s.split())
        if vi_words < max(2, len(norm_src) // 4):
            return False
        if vi_words > max(30, len(norm_src) * 6):
            return False
    return True


class KnowledgeTM:
    """
    SQLite-backed Translation Memory (Watch & Learn) with <0.5ms batch lookup.
    Stores verified (source_text, translated_text, style_profile) pairs locally
    and supports lossless merging across machines via GitHub Releases.
    """

    def __init__(self, db_path: Path = TM_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        self._fts_enabled = False
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tm_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    zh_hash TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    style_profile TEXT NOT NULL DEFAULT '',
                    source_engine TEXT NOT NULL DEFAULT 'gemini',
                    quality_score REAL NOT NULL DEFAULT 1.0,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(zh_hash, style_profile)
                )
                """
            )
            conn.executescript(film_names.SCHEMA)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tm_hash ON tm_entries(zh_hash)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tm_style ON tm_entries(style_profile)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tm_corrections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    style_profile TEXT NOT NULL DEFAULT '',
                    pattern_zh TEXT NOT NULL,
                    bad_vi TEXT NOT NULL DEFAULT '',
                    good_vi TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(style_profile, pattern_zh)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tm_corr_style ON tm_corrections(style_profile)")
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS tm_fts USING fts5(
                        zh_bigrams,
                        zh_hash UNINDEXED,
                        style_profile UNINDEXED
                    )
                    """
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            conn.commit()

    def _rebuild_fts_all(self, conn: sqlite3.Connection) -> None:
        """Fast O(N) full rebuild of FTS5 bigram index (used after bulk merge)."""
        if not self._fts_enabled:
            return
        try:
            conn.execute("DELETE FROM tm_fts")
            rows = conn.execute("SELECT zh_hash, source_text, style_profile FROM tm_entries").fetchall()
            fts_rows = []
            for zh_h, src, style in rows:
                bg = " ".join(extract_zh_bigrams(src, max_tokens=48))
                if bg:
                    fts_rows.append((bg, zh_h, style))
            if fts_rows:
                conn.executemany(
                    "INSERT INTO tm_fts (zh_bigrams, zh_hash, style_profile) VALUES (?, ?, ?)",
                    fts_rows,
                )
        except sqlite3.OperationalError:
            self._fts_enabled = False

    def _sync_fts_rows(
        self,
        conn: sqlite3.Connection,
        items: List[Tuple[str, str, str]],
    ) -> None:
        """Sync (zh_hash, source_text, style_profile) rows into FTS5 bigram index without O(N^2) scans."""
        if not self._fts_enabled or not items:
            return
        if len(items) > 200:
            self._rebuild_fts_all(conn)
            return
        try:
            by_style: Dict[str, List[str]] = {}
            inserts: List[Tuple[str, str, str]] = []
            for zh_h, src, style in items:
                bg = " ".join(extract_zh_bigrams(src, max_tokens=48))
                if not bg:
                    continue
                by_style.setdefault(style, []).append(zh_h)
                inserts.append((bg, zh_h, style))
            for style, hashes in by_style.items():
                uniq = list(dict.fromkeys(hashes))
                for start in range(0, len(uniq), 400):
                    chunk = uniq[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"DELETE FROM tm_fts WHERE style_profile = ? AND zh_hash IN ({placeholders})",
                        [style, *chunk],
                    )
            if inserts:
                conn.executemany(
                    "INSERT INTO tm_fts (zh_bigrams, zh_hash, style_profile) VALUES (?, ?, ?)",
                    inserts,
                )
        except sqlite3.OperationalError:
            self._fts_enabled = False

    def lookup_batch(
        self,
        cues: List[Dict[str, Any]],
        style_profile: str = "",
        min_auto_zh_len: int = MIN_AUTO_CACHE_ZH_LEN,
    ) -> Tuple[Dict[int, str], List[Dict[str, Any]]]:
        """
        Look up all cues against SQLite Translation Memory in O(N) indexed batches.
        Safe TM Lookup: short context-dependent cues (< min_auto_zh_len CJK chars)
        are only auto-filled when explicitly verified by user ('user' engine).
        Returns (matched_by_index, missed_cues).
        """
        style = (style_profile or "").strip()
        matched: Dict[int, str] = {}
        missed: List[Dict[str, Any]] = []
        if not cues:
            return matched, missed

        cue_hashes: List[Tuple[Dict[str, Any], str, int]] = []
        unique_hashes: List[str] = []
        seen_h = set()

        for c in cues:
            norm = normalize_zh_key(c.get("source_text") or "")
            if not norm:
                missed.append(c)
                continue
            h = hash_zh_key(norm)
            cue_hashes.append((c, h, len(norm)))
            if h not in seen_h:
                seen_h.add(h)
                unique_hashes.append(h)

        found_map: Dict[str, Tuple[str, str]] = {}
        hit_hashes: List[str] = []
        with self._lock, self._connect() as conn:
            for start in range(0, len(unique_hashes), 400):
                chunk = unique_hashes[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT zh_hash, translated_text, source_engine FROM tm_entries "
                    f"WHERE style_profile = ? AND zh_hash IN ({placeholders})",
                    [style, *chunk],
                ).fetchall()
                for zh_h, vi_txt, src_eng in rows:
                    if vi_txt and vi_txt.strip():
                        found_map[zh_h] = (vi_txt.strip(), (src_eng or "").strip())

            for c, h, norm_len in cue_hashes:
                idx = int(c["index"])
                hit = found_map.get(h)
                if hit:
                    vi_txt, src_eng = hit
                    if norm_len >= min_auto_zh_len or src_eng == "user":
                        matched[idx] = vi_txt
                        hit_hashes.append(h)
                    else:
                        missed.append(c)
                else:
                    missed.append(c)

            if hit_hashes:
                now = int(time.time())
                for start in range(0, len(hit_hashes), 400):
                    chunk = list(set(hit_hashes[start : start + 400]))
                    placeholders = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"UPDATE tm_entries SET hit_count = hit_count + 1, updated_at = ? "
                        f"WHERE style_profile = ? AND zh_hash IN ({placeholders})",
                        [now, style, *chunk],
                    )
                conn.commit()

        return matched, missed

    def save_batch(
        self,
        cues: List[Dict[str, Any]],
        style_profile: str = "",
        source_engine: str = "gemini",
        quality_score: float = 0.95,
    ) -> int:
        """
        Persist translated cues into SQLite TM with Clean Learning Gate.
        Trust hierarchy: user (1.0, never overwritten by AI) > gemini (0.95) > local (0.80).
        """
        style = (style_profile or "").strip()
        is_user = (source_engine or "").strip() == "user"
        eff_score = 1.0 if is_user else float(quality_score)
        now = int(time.time())
        rows: List[Tuple[str, str, str, str, str, float, int]] = []
        fts_items: List[Tuple[str, str, str]] = []

        for c in cues:
            src = (c.get("source_text") or "").strip()
            vi = (c.get("translated_text") or "").strip()
            if not is_clean_translation(src, vi, is_user_edit=is_user):
                continue
            norm = normalize_zh_key(src)
            if not norm:
                continue
            zh_h = hash_zh_key(norm)
            rows.append((zh_h, src, vi, style, source_engine, eff_score, now))
            fts_items.append((zh_h, src, style))

        if not rows:
            return 0

        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO tm_entries (
                    zh_hash, source_text, translated_text, style_profile,
                    source_engine, quality_score, hit_count, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(zh_hash, style_profile) DO UPDATE SET
                    translated_text = CASE
                        WHEN excluded.source_engine = 'user'
                             OR (tm_entries.source_engine != 'user'
                                 AND excluded.quality_score >= tm_entries.quality_score)
                        THEN excluded.translated_text
                        ELSE tm_entries.translated_text
                    END,
                    source_engine = CASE
                        WHEN excluded.source_engine = 'user'
                             OR (tm_entries.source_engine != 'user'
                                 AND excluded.quality_score >= tm_entries.quality_score)
                        THEN excluded.source_engine
                        ELSE tm_entries.source_engine
                    END,
                    quality_score = CASE
                        WHEN excluded.source_engine = 'user' THEN 1.0
                        WHEN tm_entries.source_engine = 'user' THEN tm_entries.quality_score
                        ELSE MAX(tm_entries.quality_score, excluded.quality_score)
                    END,
                    updated_at = MAX(tm_entries.updated_at, excluded.updated_at)
                """,
                rows,
            )
            self._sync_fts_rows(conn, fts_items)
            conn.commit()
        return len(rows)

    def get_few_shot_examples(self, style_profile: str = "", limit: int = 5) -> List[Tuple[str, str]]:
        """Fetch top verified examples for dynamic Few-Shot prompting."""
        style = (style_profile or "").strip()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT source_text, translated_text FROM tm_entries
                WHERE style_profile = ? AND quality_score >= 0.85
                ORDER BY (source_engine = 'user') DESC, quality_score DESC, hit_count DESC, updated_at DESC
                LIMIT ?
                """,
                (style, int(limit)),
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def get_contextual_few_shot(
        self,
        batch_cues: List[Dict[str, Any]],
        style_profile: str = "",
        limit: int = 5,
        min_overlap: int = 2,
        allow_fallback: bool = False,
    ) -> List[Tuple[str, str]]:
        """
        Contextual RAG Few-Shot: retrieve top verified examples from TM whose informative
        Chinese bigrams genuinely overlap with the upcoming batch (filtering stop-bigrams
        and rejecting low-relevance noise).
        """
        style = (style_profile or "").strip()
        results: List[Tuple[str, str]] = []
        seen_src = set()

        if self._fts_enabled and batch_cues:
            query_tokens: List[str] = []
            fallback_tokens: List[str] = []
            seen_tok = set()
            for c in batch_cues:
                for bg in extract_zh_bigrams(c.get("source_text") or "", max_tokens=10):
                    if bg not in seen_tok:
                        seen_tok.add(bg)
                        if bg not in _STOP_ZH_BIGRAMS:
                            query_tokens.append(bg)
                        else:
                            fallback_tokens.append(bg)
                        if len(query_tokens) >= 32:
                            break
                if len(query_tokens) >= 32:
                    break

            active_tokens = query_tokens or fallback_tokens[:16]
            active_set = set(active_tokens)

            if active_tokens:
                fts_query = " OR ".join(f'"{t}"' for t in active_tokens)
                fetch_k = max(int(limit) * 5, 15)
                try:
                    with self._lock, self._connect() as conn:
                        rows = conn.execute(
                            """
                            SELECT e.source_text, e.translated_text, (e.source_engine = 'user') AS is_usr, e.hit_count
                            FROM tm_fts f
                            JOIN tm_entries e
                              ON e.zh_hash = f.zh_hash AND e.style_profile = f.style_profile
                            WHERE f.tm_fts MATCH ?
                              AND f.style_profile = ?
                              AND e.quality_score >= 0.85
                            ORDER BY is_usr DESC, bm25(tm_fts) ASC, e.hit_count DESC
                            LIMIT ?
                            """,
                            (fts_query, style, fetch_k),
                        ).fetchall()
                    scored = []
                    for src, vi, is_usr, hit_cnt in rows:
                        if src in seen_src:
                            continue
                        cand_bgs = {bg for bg in extract_zh_bigrams(src, max_tokens=48) if bg not in _STOP_ZH_BIGRAMS}
                        overlap = len(cand_bgs & active_set)
                        eff_min = min(int(min_overlap), max(1, len(active_set)))
                        if overlap >= eff_min:
                            seen_src.add(src)
                            scored.append((int(is_usr), overlap, int(hit_cnt or 0), src, vi))
                    scored.sort(key=lambda x: (-x[0], -x[1], -x[2]))
                    for _, _, _, src, vi in scored[: int(limit)]:
                        results.append((src, vi))
                except sqlite3.OperationalError:
                    pass

        if allow_fallback and len(results) < limit:
            for src, vi in self.get_few_shot_examples(style_profile=style, limit=limit):
                if src not in seen_src:
                    seen_src.add(src)
                    results.append((src, vi))
                    if len(results) >= limit:
                        break
        return results[:limit]

    def lookup_fuzzy_hints(
        self,
        batch_cues: List[Dict[str, Any]],
        style_profile: str = "",
        min_similarity: float = 0.75,
        max_hints: int = 6,
    ) -> Dict[int, Tuple[str, str, float]]:
        """
        Find near-duplicate TM matches (75%-99% similar) for individual cues in a batch
        so cloud/local AI can adapt ASR-typo or name-variant sentences consistently.
        Returns {cue_index: (matched_source_zh, matched_vi, similarity)}.
        """
        if not self._fts_enabled or not batch_cues:
            return {}
        style = (style_profile or "").strip()
        hints: Dict[int, Tuple[str, str, float]] = {}
        try:
            with self._lock, self._connect() as conn:
                for c in batch_cues:
                    if len(hints) >= max_hints:
                        break
                    src = (c.get("source_text") or "").strip()
                    norm = normalize_zh_key(src)
                    if len(norm) < MIN_AUTO_CACHE_ZH_LEN:
                        continue
                    bgs = [bg for bg in extract_zh_bigrams(src, max_tokens=12) if bg not in _STOP_ZH_BIGRAMS]
                    if not bgs:
                        bgs = extract_zh_bigrams(src, max_tokens=8)
                    if not bgs:
                        continue
                    fts_query = " OR ".join(f'"{t}"' for t in bgs[:10])
                    rows = conn.execute(
                        """
                        SELECT e.source_text, e.translated_text
                        FROM tm_fts f
                        JOIN tm_entries e
                          ON e.zh_hash = f.zh_hash AND e.style_profile = f.style_profile
                        WHERE f.tm_fts MATCH ?
                          AND f.style_profile = ?
                          AND e.quality_score >= 0.85
                        ORDER BY (e.source_engine = 'user') DESC, bm25(tm_fts) ASC
                        LIMIT 6
                        """,
                        (fts_query, style),
                    ).fetchall()
                    best: Optional[Tuple[str, str, float]] = None
                    for cand_src, cand_vi in rows:
                        cand_norm = normalize_zh_key(cand_src)
                        if not cand_norm or cand_norm == norm:
                            continue
                        if abs(len(cand_norm) - len(norm)) > max(4, int(len(norm) * 0.35)):
                            continue
                        sim = SequenceMatcher(None, norm, cand_norm).ratio()
                        if min_similarity <= sim < 0.995:
                            if best is None or sim > best[2]:
                                best = (cand_src, cand_vi, round(sim, 2))
                    if best is not None:
                        hints[int(c["index"])] = best
        except sqlite3.OperationalError:
            return {}
        return hints

    def record_correction(
        self,
        style_profile: str,
        pattern_zh: str,
        bad_vi: str,
        good_vi: str,
    ) -> None:
        """Persist a user correction pair (AI bad -> User good) for future style guidance."""
        style = (style_profile or "").strip()
        p_zh = (pattern_zh or "").strip()
        g_vi = (good_vi or "").strip()
        b_vi = (bad_vi or "").strip()
        if not p_zh or not g_vi or b_vi == g_vi:
            return
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tm_corrections (style_profile, pattern_zh, bad_vi, good_vi, hit_count, updated_at)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(style_profile, pattern_zh) DO UPDATE SET
                    bad_vi = CASE WHEN excluded.bad_vi != '' THEN excluded.bad_vi ELSE tm_corrections.bad_vi END,
                    good_vi = excluded.good_vi,
                    hit_count = tm_corrections.hit_count + 1,
                    updated_at = excluded.updated_at
                """,
                (style, p_zh, b_vi, g_vi, now),
            )
            conn.commit()

    def get_correction_rules(
        self,
        style_profile: str,
        batch_text: str = "",
        limit: int = 6,
    ) -> List[Dict[str, str]]:
        """Fetch matching or top recent correction rules for the active style bucket."""
        style = (style_profile or "").strip()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT pattern_zh, bad_vi, good_vi
                FROM tm_corrections
                WHERE style_profile = ?
                ORDER BY hit_count DESC, updated_at DESC
                LIMIT 60
                """,
                (style,),
            ).fetchall()
        matched = []
        general = []
        for p_zh, b_vi, g_vi in rows:
            item = {"zh": p_zh, "bad_vi": b_vi, "good_vi": g_vi}
            if batch_text and p_zh in batch_text:
                matched.append(item)
            else:
                general.append(item)
        out = matched[:limit]
        if len(out) < min(3, limit):
            out.extend(general[: min(3, limit) - len(out)])
        return out[:limit]

    def merge_from_sqlite(self, other_db_path: Path) -> Dict[str, int]:
        """Losslessly merge another TM SQLite database into local TM."""
        if not other_db_path.exists():
            return {"added": 0, "updated": 0, "total": self.get_stats()["total_entries"]}

        added = 0
        updated = 0
        with self._lock, self._connect() as conn:
            before = conn.execute("SELECT COUNT(*) FROM tm_entries").fetchone()[0]
            src_conn = sqlite3.connect(str(other_db_path), timeout=15)
            try:
                film_names.merge(conn, src_conn)
                batch = src_conn.execute(
                    """
                    SELECT zh_hash, source_text, translated_text, style_profile,
                           source_engine, quality_score, hit_count, updated_at
                    FROM tm_entries
                    """
                ).fetchall()
            finally:
                src_conn.close()

            if batch:
                conn.executemany(
                    """
                    INSERT INTO tm_entries (
                        zh_hash, source_text, translated_text, style_profile,
                        source_engine, quality_score, hit_count, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(zh_hash, style_profile) DO UPDATE SET
                        translated_text = CASE
                            WHEN excluded.source_engine = 'user' AND tm_entries.source_engine != 'user' THEN excluded.translated_text
                            WHEN excluded.updated_at > tm_entries.updated_at AND excluded.quality_score >= tm_entries.quality_score THEN excluded.translated_text
                            ELSE tm_entries.translated_text
                        END,
                        source_engine = CASE
                            WHEN excluded.source_engine = 'user' THEN 'user'
                            WHEN excluded.updated_at > tm_entries.updated_at THEN excluded.source_engine
                            ELSE tm_entries.source_engine
                        END,
                        quality_score = MAX(tm_entries.quality_score, excluded.quality_score),
                        hit_count = MAX(tm_entries.hit_count, excluded.hit_count),
                        updated_at = MAX(tm_entries.updated_at, excluded.updated_at)
                    """,
                    batch,
                )
                self._sync_fts_rows(conn, [(r[0], r[1], r[3]) for r in batch])
                conn.commit()
            after = conn.execute("SELECT COUNT(*) FROM tm_entries").fetchone()[0]
            added = max(0, after - before)
            updated = max(0, len(batch) - added)

        return {"added": added, "updated": updated, "total": self.get_stats()["total_entries"]}

    def export_clean_snapshot(self, dest_db_path: Path) -> Path:
        """Create a clean, compacted SQLite backup snapshot safe for zipping."""
        dest_db_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_db_path.exists():
            dest_db_path.unlink()
        with self._lock, self._connect() as src:
            dst = sqlite3.connect(str(dest_db_path))
            try:
                src.backup(dst)
                dst.execute("VACUUM")
                dst.commit()
            finally:
                dst.close()
        return dest_db_path

    def name_rules(self, film):
        with self._lock, self._connect() as conn:
            return [dict(zh=z, vi=v, locked=bool(k)) for z, v, k in conn.execute(
                'SELECT zh,vi,locked FROM film_names WHERE film=? ORDER BY length(zh) DESC', (film,))]

    def lock_name(self, film, zh, vi):
        with self._lock, self._connect() as conn:
            conn.execute(film_names.UPSERT, (film, zh, vi, 1, time.time_ns()))

    def name_evidence(self, film):
        with self._lock, self._connect() as conn:
            return [dict(zh=z, vi=v, count=n, sample=s) for z,v,n,s in conn.execute(
                'SELECT zh,vi,count(*),min(sample) FROM name_evidence WHERE film=? GROUP BY zh,vi '
                'ORDER BY zh,count(*) DESC', (film,))]

    def learn_names(self, film, items):
        with self._lock, self._connect() as conn:
            for zh,vi,source,text in items:
                film_names.collect(conn, film, zh, vi, source, text)

    def learn_from_archive(self, film, characters, sources, style):
        # A legacy TM has no film ID. Only import evidence from actual lines of this film.
        sources = {normalize_zh_key(s): s for s in sources if s}
        pairs = [(r.get('zh', ''), r.get('vi', '')) for r in characters]
        if not pairs:
            return
        hashes = [hash_zh_key(s) for s,raw in sources.items() if any(z and z in raw for z,_ in pairs)]
        with self._lock, self._connect() as conn:
            for start in range(0, len(hashes), 400):
                chunk = hashes[start:start+400]
                rows = conn.execute('SELECT source_text,translated_text FROM tm_entries WHERE style_profile=? '
                                    + 'AND zh_hash IN (' + ','.join('?' for _ in chunk) + ')', [style,*chunk])
                for src,text in rows:
                    for z,v in pairs:
                        film_names.collect(conn, film, z, v, src, text)

    def historical_names(self, zh):
        # Older packs have no film ID. Present their evidence for human confirmation.
        with self._lock, self._connect() as conn:
            rows = conn.execute('SELECT source_text,translated_text FROM tm_entries '
                                'WHERE instr(source_text,?)>0', (zh,))
            found = {}
            for source, text in rows:
                run = []
                for word in re.findall(r"[^\W\d_]+|[^\w\s]", text) + ['.']:
                    if word.istitle():
                        run.append(word)
                    else:
                        if 2 <= len(run) <= 6:
                            name = ' '.join(run)
                            found.setdefault(name,set()).add(normalize_zh_key(source))
                        run = []
            return sorted((dict(vi=k,count=len(v)) for k,v in found.items()),
                          key=lambda x: -x['count'])[:8]

    def get_stats(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM tm_entries").fetchone()[0])
            style_rows = conn.execute(
                "SELECT style_profile, COUNT(*) FROM tm_entries GROUP BY style_profile"
            ).fetchall()
        size_mb = round(self.db_path.stat().st_size / (1024 * 1024), 2) if self.db_path.exists() else 0.0
        return {
            "db_path": str(self.db_path),
            "total_entries": total,
            "by_style": {(r[0] or "default"): int(r[1]) for r in style_rows},
            "size_mb": size_mb,
        }


knowledge_tm = KnowledgeTM()
