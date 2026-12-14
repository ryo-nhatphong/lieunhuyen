import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import knowledge_tm as module
from backend.knowledge_tm import KnowledgeTM, hash_zh_key, normalize_zh_key

STYLE = 'tien_hiep'
SOURCE = '掌门今日下山巡查弟子'


def cue(value, source=SOURCE, index=1):
    return dict(index=index, source_text=source, translated_text=value)


class TMStorageV2(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = KnowledgeTM(self.root / 'tm.db')

    def read(self, *fields):
        with sqlite3.connect(self.db.db_path) as conn:
            return conn.execute('SELECT ' + ','.join(fields) + ' FROM tm_entries').fetchone()

    def save(self, db, translation, *, source=SOURCE, engine='user', time=100, quality=1):
        with patch.object(module.time, 'time', return_value=time):
            db.save_batch([cue(translation, source)], STYLE, engine, quality)

    def test_lookup_does_not_change_edit_stamp_and_merge_keeps_full_approved_record(self):
        self.save(self.db, 'Chưởng môn hôm nay xuống núi kiểm tra đệ tử')
        with patch.object(module.time, 'time', return_value=150):
            matches, missed = self.db.lookup_batch([cue('')], STYLE)
        self.assertEqual(len(matches), 1)
        self.assertFalse(missed)
        self.assertEqual(self.read('updated_at','last_used_at','hit_count'), (100, 150, 1))

        remote = KnowledgeTM(self.root / 'remote.db')
        self.save(remote, 'Một bản máy dịch mới hơn nhưng sai tên đệ tử', source=SOURCE+'。', engine='gemini', time=200, quality=1.5)
        self.db.merge_from_sqlite(remote.db_path)
        self.assertEqual(self.read('source_text','translated_text','source_engine','quality_score','updated_at','last_used_at'),
                         (SOURCE,'Chưởng môn hôm nay xuống núi kiểm tra đệ tử','user',1.0,100,150))

    def test_two_approved_versions_are_kept_on_repeat_and_forwarded(self):
        self.save(self.db, 'Bản đã duyệt bên máy này')
        remote = KnowledgeTM(self.root / 'remote.db')
        self.save(remote, 'Bản đã duyệt trên máy kia', time=200)
        self.db.merge_from_sqlite(remote.db_path)
        self.db.merge_from_sqlite(remote.db_path)
        variants = self.db.get_merge_conflicts(STYLE)
        expected = {'Bản đã duyệt bên máy này': True, 'Bản đã duyệt trên máy kia': False}
        self.assertEqual({x['translated_text']: x['active'] for x in variants}, expected)
        third = KnowledgeTM(self.root / 'third.db')
        third.merge_from_sqlite(self.db.db_path)
        self.assertEqual({x['translated_text']: x['active'] for x in third.get_merge_conflicts(STYLE)}, expected)

    def test_corrections_merge_without_discarding_local_and_alternative(self):
        remote = KnowledgeTM(self.root / 'remote.db')
        self.db.record_correction(STYLE, '长老', 'sếp', 'Trưởng lão')
        remote.record_correction(STYLE, '长老', 'ông lớn', 'Đại trưởng lão')
        remote.record_correction(STYLE, '师尊', 'thầy', 'Sư tôn')
        self.db.merge_from_sqlite(remote.db_path)
        rules = self.db.get_correction_rules(STYLE, batch_text='长老拜见师尊')
        self.assertEqual({r['zh']:r['good_vi'] for r in rules}, {'长老':'Trưởng lão','师尊':'Sư tôn'})
        with sqlite3.connect(self.db.db_path) as conn:
            conflicts = conn.execute('SELECT good_vi FROM tm_correction_conflicts').fetchall()
        self.assertEqual({row[0] for row in conflicts}, {'Trưởng lão','Đại trưởng lão'})

    def test_legacy_db_migrates_existing_entries_to_id_index(self):
        legacy = self.root / 'legacy.db'
        with sqlite3.connect(legacy) as conn:
            conn.executescript("""
                CREATE TABLE tm_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, zh_hash TEXT NOT NULL,
                    source_text TEXT NOT NULL, translated_text TEXT NOT NULL,
                    style_profile TEXT NOT NULL DEFAULT '', source_engine TEXT NOT NULL DEFAULT 'gemini',
                    quality_score REAL NOT NULL DEFAULT 1, hit_count INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL, UNIQUE(zh_hash,style_profile)
                );
            """)
            conn.execute("INSERT INTO tm_entries VALUES (91,?,?,?,?,?,?,?,?)",
                         (hash_zh_key(normalize_zh_key(SOURCE)), SOURCE, 'Bản có sẵn', STYLE,'user',1,0,123))
        old = KnowledgeTM(legacy)
        if not old._fts_enabled:
            self.skipTest('SQLite without FTS5')
        with sqlite3.connect(legacy) as conn:
            self.assertEqual(conn.execute('SELECT id,last_used_at,updated_at FROM tm_entries').fetchone(), (91,0,123))
            self.assertEqual(conn.execute('SELECT rowid FROM tm_fts_v2').fetchall(), [(91,)])
        self.assertTrue(old.get_contextual_few_shot([cue('')], STYLE))

    def test_bulk_write_indexes_only_changed_sources(self):
        if not self.db._fts_enabled:
            self.skipTest('SQLite without FTS5')
        self.save(self.db, 'Bản gốc không đổi')
        batch = [cue(f'Tập phim số {i} hôm nay đã chiếu', f'今天电影第{i}集已经上映', i) for i in range(230)]
        with patch.object(self.db, '_put_fts', wraps=self.db._put_fts) as put:
            self.db.save_batch(batch, STYLE, 'user')
            self.assertEqual(put.call_count, len(batch))
            put.reset_mock()
            self.db.save_batch(batch, STYLE, 'user')
            self.assertEqual(put.call_count, 0)
        with sqlite3.connect(self.db.db_path) as conn:
            entries = conn.execute('SELECT id FROM tm_entries ORDER BY id').fetchall()
            indexed = conn.execute('SELECT rowid FROM tm_fts_v2 ORDER BY rowid').fetchall()
        self.assertEqual(entries, indexed)

    def test_fuzzy_rejects_number_or_negation_mismatch_before_candidate_limit(self):
        if not self.db._fts_enabled:
            self.skipTest('SQLite without FTS5')
        approved = '本派弟子今日可以出手第三次'
        self.save(self.db, 'Đệ tử có thể ra tay lần thứ ba', source=approved)
        entries = [cue(f'Gợi ý có số {i}', f'本派弟子今日可以出手第{i}次') for i in range(20)]
        self.db.save_batch(entries, STYLE, 'user')
        negated = '本派弟子今日不可以出手第三次'
        different_num = '本派弟子今日可以出手第四次'
        harmless = '本宗弟子今日可以出手第三次'
        self.assertEqual(self.db.lookup_fuzzy_hints([cue('',negated),cue('',different_num,2)], STYLE), {})
        self.assertEqual(self.db.lookup_fuzzy_hints([cue('',harmless)], STYLE)[1][0], approved)
