"""Emekli kayitlar ayri arsiv dosyasinda; bakim ikisini birlestirir."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory_maintain as mm


class TestRecordArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'Memory-Records.json'

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, records):
        self.path.write_text(json.dumps({'version': 1, 'records': records}))

    def test_split_and_merge_roundtrip(self):
        reg = {'version': 1, 'retained_noise_records': {}, 'records': {
            'a': {'kind': 'tasks', 'text': 'canli'},
            'b': {'kind': 'loops', 'text': 'emekli', 'retired': True}}}
        mm.write_registry_split(self.path, reg)
        main = json.loads(self.path.read_text())
        arch = json.loads(mm.record_archive_path(self.path).read_text())
        self.assertEqual(list(main['records']), ['a'])
        self.assertEqual(list(arch['records']), ['b'])
        self.assertIn('retained_noise_records', main)
        merged = mm.load_registry_with_archive(self.path)
        self.assertEqual(sorted(merged['records']), ['a', 'b'])

    def test_live_copy_wins_over_archive(self):
        mm.record_archive_path(self.path).write_text(json.dumps(
            {'version': 1, 'records': {'a': {'text': 'eski', 'retired': True}}}))
        self._write({'a': {'text': 'yeni'}})
        self.assertEqual(mm.load_registry_with_archive(self.path)['records']['a']['text'], 'yeni')

    def test_unretire_from_archive_moves_back(self):
        mm.write_registry_split(self.path, {'version': 1, 'records': {
            'x': {'kind': 'loops', 'text': 'geri gelecek soru', 'retired': True, 'aged_out': True}}})
        self.assertEqual(mm.unretire_records(self.path, 'geri gelecek'), ['x'])
        main = json.loads(self.path.read_text())['records']
        self.assertTrue(main['x']['keep'])
        self.assertEqual(json.loads(mm.record_archive_path(self.path).read_text())['records'], {})

    def test_retire_moves_to_archive(self):
        self._write({'y': {'kind': 'tasks', 'text': 'gereksiz is'}})
        self.assertEqual(mm.retire_records(self.path, 'gereksiz', 'deneme'), ['y'])
        self.assertEqual(json.loads(self.path.read_text())['records'], {})
        self.assertIn('y', json.loads(mm.record_archive_path(self.path).read_text())['records'])

    def test_maintain_keeps_retired_out_of_live_file(self):
        root = Path(self.tmp.name)
        daily = root / 'daily'; daily.mkdir()
        comp = root / 'companion'; comp.mkdir()
        (daily / '2026-01-01.md').write_text('## Yapılacaklar\n- [ ] Somut işi incele\n- [ ] Başka işi yap\n')
        with patch.multiple(mm, VAULT=root, DAILY=daily, COMPANION=comp, DASHBOARD=root / 's.md'), \
                patch.object(mm, 'should_score', return_value=False):
            mm.maintain()
            store = comp / 'Memory-Records.json'
            self.assertEqual(len(mm.retire_records(store, 'başka işi', 'test')), 1)
            mm.maintain()
            live = json.loads(store.read_text())['records']
            arch = json.loads(mm.record_archive_path(store).read_text())['records']
            self.assertEqual([r['text'] for r in live.values()], ['Somut işi incele'])
            self.assertEqual([r['text'] for r in arch.values()], ['Başka işi yap'])
            self.assertNotIn('Başka işi yap', (comp / 'Action-Queue.md').read_text())

    def test_similarity_ignores_decisions(self):
        recs = {str(i): {'id': str(i), 'kind': 'decisions', 'text': 'aynı karar metni burada', 'source': 'd'}
                for i in range(3)}
        self.assertEqual(mm.detect_similar_records(recs), [])
        recs = {str(i): {'id': str(i), 'kind': 'tasks', 'text': 'aynı görev metni burada', 'source': 'd'}
                for i in range(2)}
        self.assertEqual(len(mm.detect_similar_records(recs)), 1)


if __name__ == '__main__':
    unittest.main()
