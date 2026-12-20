"""Film-scoped name evidence stored in the translation-memory database."""
import json
import re
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS name_evidence (
    film TEXT, zh TEXT, vi TEXT, source TEXT, sample TEXT,
    PRIMARY KEY(film, zh, vi, source)
);
CREATE TABLE IF NOT EXISTS film_names (
    film TEXT, zh TEXT, vi TEXT, locked INTEGER, changed INTEGER,
    PRIMARY KEY(film, zh)
);
"""
UPSERT = """INSERT INTO film_names VALUES(?,?,?,?,?)
ON CONFLICT(film,zh) DO UPDATE SET vi=excluded.vi, locked=excluded.locked, changed=excluded.changed
WHERE (excluded.locked,excluded.changed,excluded.vi) >
      (film_names.locked,film_names.changed,film_names.vi)"""


def merge(conn, source):
    tables = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if {'name_evidence', 'film_names'} <= tables:
        conn.executemany('INSERT OR IGNORE INTO name_evidence VALUES(?,?,?,?,?)',
                         source.execute('SELECT film,zh,vi,source,sample FROM name_evidence'))
        conn.executemany(UPSERT, source.execute('SELECT film,zh,vi,locked,changed FROM film_names'))


def mentions(text, name):
    return re.search(r'(?<!\w)' + r'\s+'.join(map(re.escape, name.split())) + r'(?!\w)', text, re.I)


def collect(conn, film, zh, vi, source, translation):
    if not (film and re.fullmatch(r'[\u3400-\u9fff]{2,16}', zh) and 1 < len(vi) <= 80
            and not re.search(r'[\u3400-\u9fff]', vi) and zh in source and mentions(translation, vi)):
        return
    key = re.sub(r'[\W_]+', '', source)
    inserted = conn.execute('INSERT OR IGNORE INTO name_evidence VALUES(?,?,?,?,?)',
                            (film, zh, vi, key, translation)).rowcount
    if inserted:
        votes = conn.execute('SELECT vi,count(*) FROM name_evidence WHERE film=? AND zh=? '
                             'GROUP BY vi ORDER BY count(*) DESC', (film, zh)).fetchall()
        if votes[0][1] >= 3 and (len(votes) == 1 or votes[0][1] >= 2 * votes[1][1]):
            conn.execute('INSERT OR IGNORE INTO film_names VALUES(?,?,?,?,?)',
                         (film, zh, votes[0][0], 0, time.time_ns()))


def names_in_response(raw):
    try:
        rows = json.loads(re.sub(r'^\s*```(?:json)?|```\s*$', '', raw.strip()))
        if isinstance(rows, dict):
            rows = rows.get('translations', rows.get('cues', []))
        return {int(row['index']): row['names'] for row in rows
                if isinstance(row, dict) and isinstance(row.get('names'), list)}
    except (TypeError, ValueError, KeyError):
        return {}


def matching_rules(rules, source):
    return [r for r in rules if r['zh'] in source]


def conflicts(rules, source, text):
    return [r for r in matching_rules(rules, source) if not mentions(text, r['vi'])]


def review_cue(cue, rules):
    text = cue.get('translated_text') or ''
    return conflicts(rules, cue.get('source_text') or '', text) if text else []


def reset_voice(cue):
    for key in ('tts_file', 'tts_audio_url', 'tts_duration_ms', 'tts_speed',
                'tts_raw_trimmed_ms', 'tts_baked_duration_ms', 'tts_baked_speed',
                'tts_playback_rate', 'tts_engine', 'over_speed', 'tts_content_key',
                'tts_timing_key', 'tts_legacy_edited', 'tts_retry'):
        cue.pop(key, None)


def pending(cue, rules):
    missing = review_cue(cue, rules)
    signature = [cue.get('source_text'), cue.get('translated_text'), [(r['zh'], r['vi']) for r in missing]]
    stamp = json.dumps(signature, ensure_ascii=False)
    return ([] if cue.get('name_approval') == stamp else missing), stamp


def reconcile_names(cues, rules, evidence):
    """Repair only a unique, attested spelling in newly translated lines."""
    owners = {}
    variants = {}
    for row in [*rules, *evidence]:
        spelling = " ".join(row["vi"].split()).casefold()
        owners.setdefault(spelling, set()).add(row["zh"])
        variants.setdefault(row["zh"], set()).add(spelling)

    for cue in cues:
        missing = review_cue(cue, rules)
        if not missing:
            cue.pop("name_review", None)
            continue
        cue["name_review"] = True
        if len(missing) != 1 or cue.get("name_approval"):
            continue
        rule = missing[0]
        text = cue["translated_text"]
        matches = []
        for variant in variants[rule["zh"]]:
            match = mentions(text, variant)
            if match:
                if len(owners[variant]) != 1 or mentions(text[match.end():], variant):
                    break
                matches.append(match)
        else:
            if len(matches) != 1:
                continue
            match = matches[0]
            old = match.group()
            name = rule["vi"].upper() if old.isupper() else rule["vi"]
            if len(old.split()) == len(name.split()):
                words = iter(name.split())
                name = re.sub(r"\S+", lambda _: next(words), old)
            fixed = text[:match.start()] + name + text[match.end():]
            if not conflicts(rules, cue["source_text"], fixed):
                cue["translated_text"] = fixed
                cue.pop("name_review", None)
                reset_voice(cue)
