"""Film/role-aware Watch & Learn. Legacy memory is left intact for older clients."""
import hashlib
import json
import re
import time
import unicodedata
from difflib import SequenceMatcher

GENRES = {
    "tien_hiep": "Tiên hiệp/huyền huyễn: giữ tên, tông môn, cảnh giới Hán–Việt; phân biệt sư đồ và đồng môn.",
    "vo_hiep": "Võ hiệp/giang hồ: thoại gọn, trọng vai vế; không mượn cảnh giới tiên hiệp.",
    "cung_dau": "Cung đấu/cổ trang lịch sử: xưng hô theo ngôi thứ; phân biệt chốn triều đình và cảnh gia đình.",
    "tong_tai": "Đô thị/tổng tài: tiếng Việt hiện đại; phân biệt quan hệ công việc và thân mật.",
    "hien_dai": "Đô thị/tình cảm: dùng tiếng Việt tự nhiên, chọn cách xưng hô theo quan hệ và tình huống.",
    "hoc_duong": "Học đường: phân biệt bạn bè, thầy cô và gia đình; không áp lối xưng hô cổ trang.",
    "trinh_tham": "Trinh thám: giữ chính xác phủ định, thời gian, địa điểm và manh mối, không suy diễn thêm.",
    "kinh_di": "Kinh dị: giữ nhịp căng thẳng, không giải thích bí ẩn chưa được tiết lộ.",
    "khoa_hoc_vien_tuong": "Khoa học viễn tưởng: thuật ngữ theo bảng đã khóa; giữ số, đơn vị và tên công nghệ.",
    "game_he_thong": "Game/hệ thống: nhất quán tên kỹ năng, vật phẩm, chỉ số và cách hiển thị thông báo.",
    "hai_doi_thuong": "Hài/đời thường: giữ nhịp câu đùa, giọng của từng vai và nghĩa ngầm, không bê trò đùa từ bộ khác.",
    "hoat_hinh": "Hoạt hình: lời ngắn, sáng rõ và nhất quán cá tính; không tự giản lược nghĩa.",
    "xuyen_khong": "Xuyên không: đổi giọng theo cảnh; không dùng cùng cách xưng hô ở hai thời đại.",
    "review_phim": "Review/thuyết minh: kể ngắn gọn, tách lời dẫn khỏi hội thoại và tránh thêm tình tiết.",
}
AUTO_GENRES = {
    "auto:co_trang": "tien_hiep", "auto:mat_the_quy_di": "kinh_di",
    "auto:do_thi": "hien_dai", "auto:thuyet_minh": "review_phim",
}
_GENERIC = {"", "nhân vật", "không rõ", "unknown", "bất kỳ", "speaker", "người nói", "người nghe"}
_HAN = re.compile(r"[\u3400-\u9fff]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*|[零〇一二两兩三四五六七八九十百千万萬亿億]+")
_NEGATION = re.compile(r"不是|不会|不會|不能|不可|不得|没[有能]?|沒[有能]?|别|別|未|莫|无|無|不")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS tm_context_entries (
 id INTEGER PRIMARY KEY, film TEXT NOT NULL, genre TEXT NOT NULL,
 speaker TEXT NOT NULL, listener TEXT NOT NULL, source_key TEXT NOT NULL,
 source_text TEXT NOT NULL, translated_text TEXT NOT NULL, previous_vi TEXT NOT NULL DEFAULT '',
 updated_at INTEGER NOT NULL, conflicted INTEGER NOT NULL DEFAULT 0,
 UNIQUE(film,genre,speaker,listener,source_key)
);
CREATE INDEX IF NOT EXISTS tm_context_film_source ON tm_context_entries(film,source_key);
CREATE INDEX IF NOT EXISTS tm_context_film_genre ON tm_context_entries(film,genre);
CREATE TABLE IF NOT EXISTS tm_context_history (
 film TEXT NOT NULL, genre TEXT NOT NULL, speaker TEXT NOT NULL, listener TEXT NOT NULL,
 source_key TEXT NOT NULL, translated_text TEXT NOT NULL, updated_at INTEGER NOT NULL,
 PRIMARY KEY(film,genre,speaker,listener,source_key,translated_text)
);
CREATE TABLE IF NOT EXISTS tm_context_resolved (
 film TEXT NOT NULL, genre TEXT NOT NULL, speaker TEXT NOT NULL, listener TEXT NOT NULL,
 source_key TEXT NOT NULL, translated_text TEXT NOT NULL, seen_version INTEGER NOT NULL,
 PRIMARY KEY(film,genre,speaker,listener,source_key,translated_text)
);
CREATE TABLE IF NOT EXISTS tm_context_terms (
 term TEXT NOT NULL, entry_id INTEGER NOT NULL REFERENCES tm_context_entries(id),
 PRIMARY KEY(term,entry_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS tm_context_terms_entry ON tm_context_terms(entry_id);
CREATE TABLE IF NOT EXISTS tm_film_terms (
 film TEXT NOT NULL, zh TEXT NOT NULL, vi TEXT NOT NULL, kind TEXT NOT NULL,
 updated_at INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(film,zh)
);
"""


def init_schema(conn):
    conn.executescript(_SCHEMA)


def compact(text):
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).split())


def source_key(text):
    # Keep punctuation (especially question marks) and digits for exact reuse.
    return hashlib.sha256(compact(text).encode("utf-8")).hexdigest()


def role(text):
    value = compact(text).casefold()[:120]
    return "" if value in _GENERIC else value


def genre_id(genre, fallback="auto:do_thi"):
    return genre if isinstance(genre, str) and genre in GENRES else fallback


def genre_tags(tags, primary=""):
    if not isinstance(tags, (tuple, list)):
        return []
    return list(dict.fromkeys(x for x in tags if isinstance(x, str) and x in GENRES and x != primary))[:4]


def cue_genre(cue, primary, fallback):
    return genre_id(cue.get("scene_genre"), genre_id(primary, fallback))


def genre_note(genre):
    return GENRES.get(AUTO_GENRES.get(genre, genre), "")


def cue_prompt_fields(cue, primary, fallback):
    return {"nguoi_nghe": compact(cue.get("listener"))[:120],
            "giong_canh": genre_note(cue_genre(cue, primary, fallback))}


def tokens(text):
    value = compact(text)
    return list(dict.fromkeys(bg for i in range(len(value)-1)
                              if (bg := value[i:i+2]) and _HAN.fullmatch(bg[0]) and _HAN.fullmatch(bg[1])))[:64]


_NEGATION_VARIANTS = str.maketrans({"會": "会", "沒": "没", "別": "别", "無": "无"})


def compatible(source, example, locked_terms):
    a, b = compact(source), compact(example)
    if (_NUMBER.findall(a) != _NUMBER.findall(b)
            or _NEGATION.findall(a.translate(_NEGATION_VARIANTS)) != _NEGATION.findall(b.translate(_NEGATION_VARIANTS))):
        return False
    return all((term in a) == (term in b) for term in locked_terms)


def _index_row(conn, ident, source):
    conn.execute("DELETE FROM tm_context_terms WHERE entry_id=?", (ident,))
    conn.executemany("INSERT INTO tm_context_terms(term,entry_id) VALUES (?,?)",
                     [(token, ident) for token in tokens(source)])


def _keep_history(conn, key, text, stamp):
    conn.execute("""INSERT INTO tm_context_history VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(film,genre,speaker,listener,source_key,translated_text) DO UPDATE
          SET updated_at=MAX(updated_at,excluded.updated_at)""", (*key, text, stamp))


def _flag_imported_variant(conn, key, ident, vi, stamp):
    resolved = conn.execute("""SELECT seen_version FROM tm_context_resolved
        WHERE film=? AND genre=? AND speaker=? AND listener=? AND source_key=? AND translated_text=?""",
        (*key, vi)).fetchone()
    if not resolved or stamp > resolved[0]:
        conn.execute("UPDATE tm_context_entries SET conflicted=1 WHERE id=?", (ident,))


def _write_entry(conn, row, imported=False):
    key = row[:5]
    old = conn.execute("""SELECT id,source_text,translated_text,updated_at,conflicted
        FROM tm_context_entries WHERE film=? AND genre=? AND speaker=? AND listener=? AND source_key=?""", key).fetchone()
    source, vi, previous, stamp, conflicted = row[5:]
    if old:
        ident, old_src, old_vi, old_stamp, old_conflict = old
        if old_vi != vi:
            _keep_history(conn, key, old_vi, old_stamp)
            _keep_history(conn, key, vi, stamp)
            if imported:
                _flag_imported_variant(conn, key, ident, vi, stamp)
                return
        if not imported:
            conn.execute("""INSERT INTO tm_context_resolved
                SELECT film,genre,speaker,listener,source_key,translated_text,updated_at
                FROM tm_context_history WHERE film=? AND genre=? AND speaker=? AND listener=?
                    AND source_key=? AND translated_text<>?
                ON CONFLICT(film,genre,speaker,listener,source_key,translated_text) DO UPDATE
                    SET seen_version=MAX(seen_version,excluded.seen_version)""", (*key,vi))
        if not imported or (stamp > old_stamp and old_vi == vi):
            conn.execute("""UPDATE tm_context_entries SET source_text=?, translated_text=?,previous_vi=?,
                updated_at=?,conflicted=? WHERE id=?""", (source, vi, previous, stamp,
                old_conflict if imported else 0, ident))
            if source != old_src:
                _index_row(conn, ident, source)
    else:
        ident = conn.execute("""INSERT INTO tm_context_entries
            (film,genre,speaker,listener,source_key,source_text,translated_text,previous_vi,updated_at,conflicted)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", row).lastrowid
        _index_row(conn, ident, source)


def save_approved(tm, film, primary, fallback, cue, vi, previous=""):
    source = str(cue.get("source_text") or "").strip()
    if not film or not source or not vi.strip() or _HAN.search(vi):
        return 0
    row = (film, cue_genre(cue, primary, fallback), role(cue.get("speaker")), role(cue.get("listener")),
           source_key(source), source, vi.strip(), previous.strip(), time.time_ns(), 0)
    with tm._lock, tm._connect() as conn:
        _write_entry(conn, row)
    return 1


def lookup(tm, film, primary, fallback, cues, reasons=None):
    hits, misses = {}, []
    if not film or not cues:
        return hits, list(cues)
    keys = list(dict.fromkeys(source_key(c.get("source_text")) for c in cues
                              if role(c.get("speaker")) and role(c.get("listener")) and compact(c.get("source_text"))))
    by_context = {}
    in_conflict = set()
    with tm._lock, tm._connect() as conn:
        for start in range(0, len(keys), 400):
            chunk = keys[start:start+400]
            placeholders = ",".join("?" for _ in chunk)
            for g, s, l, h, vi, conflict in conn.execute(f"""SELECT genre,speaker,listener,source_key,translated_text,conflicted
                    FROM tm_context_entries WHERE film=? AND source_key IN ({placeholders})""",
                                               [film, *chunk]):
                if not conflict:
                    by_context[(g,s,l,h)] = vi
                elif reasons is not None:
                    in_conflict.add((g,s,l,h))
    for cue in cues:
        speaker, listener = role(cue.get("speaker")), role(cue.get("listener"))
        key = (cue_genre(cue, primary, fallback), speaker, listener, source_key(cue.get("source_text")))
        if speaker and listener and (vi := by_context.get(key)):
            hits[int(cue["index"])] = vi
        else:
            misses.append(cue)
            if reasons is not None:
                reasons[int(cue["index"])] = (
                    "missing_roles" if not (speaker and listener) else
                    "open_conflict" if key in in_conflict else "no_approved_match"
                )
    return hits, misses


def hints(tm, film, primary, fallback, cues, locked_terms=(), limit=8):
    """One film and effective genre; candidates are verified and never auto-filled."""
    if not film or not cues:
        return {}
    result = {}
    with tm._lock, tm._connect() as conn:
        for cue in cues:
            if len(result) >= limit:
                break
            src = compact(cue.get("source_text"))
            grams = tokens(src)[:16]
            if len(src) < 6 or not grams:
                continue
            g, s, l = cue_genre(cue, primary, fallback), role(cue.get("speaker")), role(cue.get("listener"))
            slots = ",".join("?" for _ in grams)
            candidates = conn.execute(f"""SELECT e.source_text,e.translated_text,e.speaker,e.listener,count(*) AS n
                FROM tm_context_terms t JOIN tm_context_entries e ON e.id=t.entry_id
                WHERE t.term IN ({slots}) AND e.film=? AND e.genre=? AND e.conflicted=0
                    AND (?='' OR e.speaker=? OR e.speaker='') AND (?='' OR e.listener=? OR e.listener='')
                GROUP BY e.id ORDER BY n DESC,e.updated_at DESC LIMIT 16""",
                [*grams, film, g, s, s, l, l]).fetchall()
            best = None
            for example, vi, spk, lst, _ in candidates:
                if compact(example) == src or not compatible(src, example, locked_terms):
                    continue
                score = SequenceMatcher(None, src, compact(example), autojunk=False).ratio()
                if score >= .75:
                    rank = (int(bool(s and l and s == spk and l == lst)), score)
                    if best is None or rank > best[0]:
                        best = (rank, example, vi)
            if best:
                result[int(cue["index"])] = (best[1], best[2], best[0][1])
    return result


class TermRevisionConflict(ValueError):
    pass


def _term_snapshot(conn, film):
    rows = conn.execute("SELECT zh,vi,kind,updated_at,deleted FROM tm_film_terms WHERE film=? "
                        "ORDER BY length(zh) DESC,zh", (film,)).fetchall()
    revision = hashlib.sha256(json.dumps([film, rows], ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"terms": [{"zh": z, "vi": v, "kind": k} for z,v,k,_,deleted in rows if not deleted],
            "revision": revision}


def terms_snapshot(tm, film):
    with tm._lock, tm._connect() as conn:
        return _term_snapshot(conn, film)


def effective_rules(locked_terms, name_rules):
    """An explicit film term takes precedence over a previous name rule."""
    overridden = {rule["zh"] for rule in locked_terms}
    return list(locked_terms) + [rule for rule in name_rules if rule["zh"] not in overridden]


def terms_for_film(tm, film):
    return terms_snapshot(tm, film)["terms"] if film else []


def save_terms_snapshot(tm, film, terms, expected_revision=None):
    now = time.time_ns()
    by_zh = {compact(t["zh"]): (compact(t["vi"]), t.get("kind") or "term") for t in terms}
    with tm._lock, tm._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        prior = _term_snapshot(conn, film)
        if expected_revision is not None and expected_revision != prior["revision"]:
            raise TermRevisionConflict("Bảng thuật ngữ đã được thay đổi ở nơi khác. Sao chép phần đang sửa trước khi tải lại.")
        old = {row["zh"] for row in prior["terms"]}
        conn.executemany("UPDATE tm_film_terms SET deleted=1,updated_at=? WHERE film=? AND zh=?",
                         [(now,film,z) for z in old - set(by_zh)])
        conn.executemany("""INSERT INTO tm_film_terms VALUES (?,?,?,?,?,0)
            ON CONFLICT(film,zh) DO UPDATE SET vi=excluded.vi,kind=excluded.kind,updated_at=excluded.updated_at,deleted=0
            WHERE tm_film_terms.vi<>excluded.vi OR tm_film_terms.kind<>excluded.kind OR tm_film_terms.deleted<>0""",
            [(film,z,v,k,now) for z,(v,k) in by_zh.items()])
        return _term_snapshot(conn, film)


def save_terms(tm, film, terms):
    return save_terms_snapshot(tm, film, terms)["terms"]


def conflicts(tm, film):
    with tm._lock, tm._connect() as conn:
        return [dict(genre=g,speaker=s,listener=l,source_text=src,current=cur,alternative=alt)
                for g,s,l,src,cur,alt in conn.execute("""SELECT e.genre,e.speaker,e.listener,e.source_text,
                e.translated_text,h.translated_text FROM tm_context_entries e JOIN tm_context_history h
                 USING(film,genre,speaker,listener,source_key)
                 LEFT JOIN tm_context_resolved r ON (r.film,r.genre,r.speaker,r.listener,r.source_key,r.translated_text)
                    =(h.film,h.genre,h.speaker,h.listener,h.source_key,h.translated_text)
                 WHERE e.film=? AND e.conflicted=1 AND e.translated_text<>h.translated_text
                   AND (r.seen_version IS NULL OR r.seen_version<h.updated_at)
                 ORDER BY e.updated_at DESC LIMIT 200""", (film,))]


def merge(conn, src):
    available = {row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "tm_context_entries" in available:
        for row in src.execute("""SELECT film,genre,speaker,listener,source_key,source_text,
                                       translated_text,previous_vi,updated_at,conflicted FROM tm_context_entries"""):
            _write_entry(conn, row, imported=True)
    if "tm_context_history" in available:
        for row in src.execute("""SELECT h.film,h.genre,h.speaker,h.listener,h.source_key,
                                        h.translated_text,h.updated_at,e.conflicted,e.translated_text
            FROM tm_context_history h LEFT JOIN tm_context_entries e USING(film,genre,speaker,listener,source_key)"""):
            key, vi, stamp = row[:5], row[5], row[6]
            _keep_history(conn, key, vi, stamp)
            if not row[7] or vi == row[8]:
                continue
            if "tm_context_resolved" in available and src.execute("""SELECT 1 FROM tm_context_resolved
                WHERE film=? AND genre=? AND speaker=? AND listener=? AND source_key=?
                  AND translated_text=? AND seen_version>=?""", (*key, vi, stamp)).fetchone():
                continue
            local = conn.execute("""SELECT id,translated_text FROM tm_context_entries
                WHERE film=? AND genre=? AND speaker=? AND listener=? AND source_key=?""", key).fetchone()
            if local and local[1] != vi:
                _flag_imported_variant(conn, key, local[0], vi, stamp)
    if "tm_film_terms" in available:
        conn.executemany("""INSERT INTO tm_film_terms VALUES (?,?,?,?,?,?)
            ON CONFLICT(film,zh) DO UPDATE SET vi=excluded.vi,kind=excluded.kind,
              updated_at=excluded.updated_at,deleted=excluded.deleted WHERE excluded.updated_at>tm_film_terms.updated_at""",
            src.execute("SELECT film,zh,vi,kind,updated_at,deleted FROM tm_film_terms"))
