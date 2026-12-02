"""Kuyruk yaslandirma: eski acik maddeler emekli, tazelenen geri gelir."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import memory_maintain as mm

TODAY = dt.date(2026, 12, 2)


def rec(kind, source, **extra):
    return {'kind': kind, 'text': 't', 'source': source, **extra}


class TestAgeOut(unittest.TestCase):
    def test_thresholds(self):
        records = {
            'eski_soru': rec('loops', '2026-11-10.md'),
            'taze_soru': rec('loops', '2026-11-25.md'),
            'eski_gorev': rec('tasks', '2026-10-20.md'),
            'orta_gorev': rec('tasks', '2026-11-10.md'),
            'karar': rec('decisions', '2020-01-01.md'),
        }
        hit = mm.age_out_records(records, 'loops', TODAY) + mm.age_out_records(records, 'tasks', TODAY)
        self.assertEqual(sorted(hit), ['eski_gorev', 'eski_soru'])
        self.assertTrue(records['eski_soru']['aged_out'])
        self.assertNotIn('retired', records['taze_soru'])
        self.assertNotIn('retired', records['karar'])

    def test_skips_checked_keep_manual(self):
        records = {
            'isaretli': rec('loops', '2026-01-01.md', checked=True),
            'korunan': rec('loops', '2026-01-01.md', keep=True),
            'elle': rec('loops', '2026-01-01.md', retired=True, retired_reason='rüya'),
            'tarihsiz': rec('loops', 'yok.md'),
        }
        self.assertEqual(mm.age_out_records(records, 'loops', TODAY), [])
        self.assertEqual(records['elle']['retired_reason'], 'rüya')

    def test_refreshed_source_revives(self):
        r = rec('loops', '2026-01-01.md')
        records = {'a': r}
        mm.age_out_records(records, 'loops', TODAY)
        self.assertTrue(r['retired'])
        r['source'] = '2026-12-01.md'
        mm.age_out_records(records, 'loops', TODAY)
        self.assertNotIn('retired', r)
        # elle emekli edilen tazelenince geri gelmez
        m = rec('loops', '2026-12-01.md', retired=True)
        mm.age_out_records({'m': m}, 'loops', TODAY)
        self.assertTrue(m['retired'])

    def test_unretire_sets_keep(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'r.json'
            path.write_text(json.dumps({'records': {'a': rec('loops', '2026-01-01.md', text='bir soru',
                                                             retired=True, aged_out=True)}}))
            self.assertEqual(mm.unretire_records(path, 'bir soru'), ['a'])
            r = json.loads(path.read_text())['records']['a']
            self.assertTrue(r['keep'])
            self.assertEqual(mm.age_out_records({'a': r}, 'loops', TODAY), [])

    def test_reference_is_newest_daily_not_today(self):
        records = {
            'eski': rec('loops', '2026-01-01.md'),
            'yeni': rec('tasks', '2026-01-20.md'),
        }
        # bugun parametresi yok: referans en yeni gunluk (20 Ocak) -> 19 gun
        self.assertEqual(mm.age_out_records(records, 'loops'), ['eski'])
        records = {'tek': rec('loops', '2026-01-01.md')}
        self.assertEqual(mm.age_out_records(records, 'loops'), [])

    def test_approval_questions(self):
        yes = ['Kullanıcı, ajanın önerdiği planı onaylıyor mu?',
               'v2.0.1 yayını kullanıcı tarafından doğrulandı ve kabul edildi mi?',
               'Animasyonlar kullanıcının görsel beklentisini karşılıyor mu?',
               'Ajanın eleme listesi kullanıcı tarafından onaylanıyor mu?']
        no = ['Drive dosyası herkese açık bağlantıyla mı paylaşılacak?',
              'Hangi modla başlanacak?',
              'Kapı 1 çıktıları onaylandığında Kapı 2 aşamasına geçilecek mi?']
        for text in yes:
            self.assertTrue(mm.is_approval_question(text), text)
        for text in no:
            self.assertFalse(mm.is_approval_question(text), text)
        records = {'a': rec('loops', '2026-12-01.md', text=yes[0]),
                   'b': rec('loops', '2026-12-01.md', text=no[0]),
                   'c': rec('tasks', '2026-12-01.md', text=yes[0]),
                   'd': rec('loops', '2026-12-01.md', text=yes[1], keep=True)}
        self.assertEqual(mm.retire_approval_questions(records), ['a'])


if __name__ == '__main__':
    unittest.main()
