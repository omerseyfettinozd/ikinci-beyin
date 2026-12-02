import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import memory_search as ms
import note_search_cache as nc
from _portalock import exclusive


class NoteCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name)
        self.note = self.vault/'300-Projects'/'probe.md'
        self.note.parent.mkdir()
        self.note.write_text('old decision')

    def fetch(self, query='old'):
        return nc.retrieve(self.vault, query)

    def test_warm_cache_skips_document_normalization_and_fts_writes(self):
        self.fetch()
        original = ms.normalize
        with patch.object(ms, 'normalize', wraps=original) as normalize:
            matches, bodies, info = self.fetch()
        self.assertEqual(normalize.call_count, 1)  # only the query; no eager excerpts
        self.assertEqual(bodies['300-Projects/probe.md'], 'old decision')
        self.assertEqual(info['mode'], 'sha256-incremental')
        self.assertTrue(matches)

    def test_timestamp_preserving_edit_is_seen(self):
        self.fetch()
        stat = self.note.stat()
        self.note.write_text('new decision')
        os.utime(self.note, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertFalse(self.fetch()[0])
        self.assertTrue(self.fetch('new')[0])

    def test_delete_and_archive_retire_cached_notes(self):
        self.fetch()
        archive = self.note.parent/'900-Archive'
        archive.mkdir()
        self.note.rename(archive/self.note.name)
        self.assertFalse(self.fetch()[0])
        (archive/self.note.name).unlink()
        self.assertFalse(self.fetch()[0])

    def test_busy_cache_uses_current_bytes_without_wait(self):
        self.fetch()
        lock = nc._state(self.vault)/'hybrid-note-search.lock'
        with lock.open('a+b') as handle, exclusive(handle):
            self.note.write_text('new decision')
            matches, _, info = self.fetch('new')
        self.assertTrue(matches)
        self.assertIn('cache-busy', info['fallback_reason'])
        self.assertEqual(info['mode'], 'fresh-memory-fallback')

    def test_corruption_is_preserved_and_current_results_still_work(self):
        self.fetch()
        path = nc._state(self.vault)/'hybrid-note-search.sqlite3'
        path.write_bytes(b'not a sqlite database')
        self.note.write_text('new decision')
        matches, _, info = self.fetch('new')
        self.assertTrue(matches)
        self.assertEqual(info['mode'], 'fresh-memory-fallback')
        self.assertEqual(path.read_bytes(), b'not a sqlite database')

    def test_foreign_root_cache_is_not_served(self):
        self.fetch()
        path = nc._state(self.vault)/'hybrid-note-search.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute("UPDATE cache_identity SET root = '/foreign'")
        self.note.write_text('new decision')
        matches, _, info = self.fetch('new')
        self.assertTrue(matches)
        self.assertIn('cache-root-mismatch', info['fallback_reason'])

    def test_unwritable_cache_falls_back_to_fresh_search(self):
        with patch.object(nc, '_state', side_effect=PermissionError('read only')):
            matches, _, info = self.fetch()
        self.assertTrue(matches)
        self.assertEqual(info['mode'], 'fresh-memory-fallback')

    def test_cache_symlink_is_not_followed(self):
        state = nc._state(self.vault)
        outside = self.vault/'private.db'
        outside.write_bytes(b'preserve')
        (state/'hybrid-note-search.sqlite3').symlink_to(outside)
        self.assertTrue(self.fetch()[0])
        self.assertEqual(outside.read_bytes(), b'preserve')

    def test_legacy_mtime_cache_migrates_without_losing_note_dates(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE notes_meta (path TEXT PRIMARY KEY, mtime REAL, note_date TEXT)')
            ms.refresh(db, self.vault)
            self.assertTrue(ms.search(db, 'old'))
            self.assertEqual(len(db.execute('SELECT content_hash FROM notes_meta').fetchone()[0]), 64)


if __name__ == '__main__':
    unittest.main()


class LimitWiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name)
        scripts = self.vault/'.claude'/'scripts'; scripts.mkdir(parents=True)
        (scripts/'a.py').write_text('x=1\n')
        config = self.vault/'.claude'/'config'; config.mkdir(parents=True)
        (config/'c.json').write_text('{}')
        bodies, pool = {}, []
        for i in range(8):
            p = f'300-Projects/copy-{i}.md'
            bodies[p] = '---\ntitle: Marker\n---\n\nMarker marker marker ortak kayit.\n'
            pool.append({'path': p, 'sha256': 'copysha'})
        for i in range(2):
            p = f'300-Projects/distinct-{i}.md'
            bodies[p] = '---\ntitle: Marker\n---\n\nMarker ozel kosul zeta kabul acik.\n'
            pool.append({'path': p, 'sha256': f'distinctsha{i}'})
        self.bodies, self.pool = bodies, pool
        notes = self.vault/'300-Projects'; notes.mkdir(parents=True, exist_ok=True)
        for p, body in bodies.items():
            (self.vault/p).write_text(body)
        nc.retrieve(self.vault, 'marker')
    def ranked(self, limit):
        return nc.ranked(self.vault, [dict(x) for x in self.pool], dict(self.bodies), 'marker kosul', limit)
    def test_limit_flows_and_cache_replay_stable(self):
        r5a, _ = self.ranked(5)
        r5b, i5b = self.ranked(5)
        r10, _ = self.ranked(10)
        rn, _ = self.ranked(None)
        paths = lambda r: [x['path'] for x in r]
        self.assertEqual(paths(r5a), paths(r5b))
        self.assertEqual(i5b.get('mode'), 'source-sha-pool-bound')
        self.assertEqual(set(paths(r5a)), set(paths(r10)))
        self.assertEqual(set(paths(r5a)), set(paths(rn)))
        self.assertTrue(any('distinct' in p for p in paths(r5a)[:5]))
        self.assertTrue(all(isinstance(x.get('rank_signals'), dict) for x in r5a))
