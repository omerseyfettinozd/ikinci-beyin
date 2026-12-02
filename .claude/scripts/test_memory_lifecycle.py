"""Regression evidence for durable lifecycle, report noise and metadata repairs."""
import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import memory_maintain as memory
import score
import vault_healer as healer


class LifecycleTests(unittest.TestCase):
    def test_retired_and_closed_are_excluded_but_old_open_work_remains(self):
        old = (dt.date.today() - dt.timedelta(days=30)).isoformat()
        records = {k: dict(id=k, kind='tasks', checked=False, first_seen=old,
                           text='Gerçek açık görev burada', **extra)
                   for k, extra in [('active', {}), ('retired', {'retired': True})]}
        self.assertEqual([r['id'] for r, _ in memory.detect_stale_records(records)], ['active'])
        self.assertEqual(memory.detect_similar_records(records), [])

    def test_similar_reports_real_duplicates_not_events_or_different_ids(self):
        def rec(i, kind, text):
            return dict(id=i, kind=kind, text=text, checked=False)
        records = {r['id']: r for r in [
            rec('a', 'decisions', 'Commit 0356ad3 ile push tamamlandı'),
            rec('b', 'decisions', 'Commit a4bd902 ile push tamamlandı'),
            rec('c', 'tasks', 'MS-5 için Muse yönlendirmesi beklemede ortak açıklama'),
            rec('d', 'tasks', 'MS-6 için Muse yönlendirmesi beklemede ortak açıklama'),
            rec('e', 'tasks', 'Gerçek görev aynı metin burada'),
            rec('f', 'tasks', 'Gerçek görev aynı metin burada'),
            rec('g', 'decisions', 'Gerçek görev aynı metin burada'),
        ]}
        pairs = {frozenset((a['id'], b['id'])) for a,b,_ in memory.detect_similar_records(records)}
        # Kararlar (g) benzerlik taramasina girmez; yalniz acik gorev/soru.
        self.assertEqual(pairs, {frozenset(('e','f'))})

    def test_ambiguous_rewrite_preserves_old_active_record(self):
        records = {'old': dict(id='old', kind='tasks', checked=False,
                               source_present=False, text='ortak eski görev'),
                   'a': dict(id='a', kind='tasks', source_present=True, text='ortak eski görev A'),
                   'b': dict(id='b', kind='tasks', source_present=True, text='ortak eski görev B')}
        self.assertEqual(memory.prune_superseded_tasks(records), [])
        self.assertNotIn('retired', records['old'])

    def test_explicit_replacement_and_closure_survive_two_maintenance_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); daily=root/'daily'; daily.mkdir()
            source='## Yapılacaklar\n- Eski plan sözcükleri\n- Yeni plan notu açıklaması\n- Başlatılmış iş burada\n'
            (daily/'2026-09-22.md').write_text(source)
            companion=root/'companion'
            with patch.multiple(memory, VAULT=root, DAILY=daily, COMPANION=companion,
                                DASHBOARD=root/'status.md',
                                SCORE_STATE_PATH=root/'.claude/scripts/.state/score-state.json'):
                memory.maintain()
                path=companion/'Memory-Records.json'
                records=json.loads(path.read_text())['records']
                ids={r['text']:r['id'] for r in records.values()}
                old=ids['Eski plan sözcükleri']; new=ids['Yeni plan notu açıklaması']
                job=ids['Başlatılmış iş burada']
                memory.edit_record(old, superseded_by=new, reason='Kaynak karşılaştırması ile doğrulandı')
                memory.edit_record(job, checked=True,
                                   text='Başlatılmış iş burada → kapandı (kanıt: c9c6c85).', reason='Explicit fixture completion observation', closure_evidence={'file':'daily/2026-09-22.md','sha256':__import__('hashlib').sha256((daily/'2026-09-22.md').read_bytes()).hexdigest()})
                for _ in range(2): memory.maintain()
                result=memory.load_registry_with_archive(path)['records']
                self.assertEqual(result[old]['superseded_by'],new)
                self.assertTrue(result[old]['retired'])
                self.assertTrue(result[job]['checked'])
                self.assertIn('c9c6c85',result[job]['display_text'])
                self.assertIn('edits',result[old])
                self.assertNotIn('Eski plan sözcükleri',(companion/'Action-Queue.md').read_text())
                self.assertEqual((daily/'2026-09-22.md').read_text(),source)
                before=path.read_bytes()
                with self.assertRaises(ValueError): memory.edit_record(new,superseded_by=old,reason='cycle')
                self.assertEqual(path.read_bytes(),before)

    def test_schema_repair_preserves_body_and_does_not_fabricate_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); path=root/'evidence.md'
            body='# Eski "kanıt": örnek\n\n**Tarih:** 2026-09-19\n```python\nprint(1)\n```\n'
            path.write_text(body);path.chmod(0o644)
            healer.lint_frontmatter(root,fix=True)
            repaired=path.read_text()
            self.assertTrue(repaired.endswith(body))
            self.assertEqual(path.stat().st_mode & 0o777,0o644)
            self.assertNotIn('created:',repaired)
            self.assertNotIn('modified:',repaired)
            once=path.read_bytes(); healer.lint_frontmatter(root,fix=True)
            self.assertEqual(path.read_bytes(),once)

    def test_schema_repair_preserves_interleaved_note_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'note.md';path.write_text('# Original\n')
            def title(body, fallback):
                path.write_text('# Concurrent edit\n')
                return 'Original'
            with patch.object(healer,'extract_title_from_body',side_effect=title):
                result=healer.lint_frontmatter(root,fix=True)
            self.assertEqual(path.read_text(),'# Concurrent edit\n')
            self.assertEqual(result['fixed'],[])
            self.assertEqual(result['concurrent_skipped'],[Path('note.md')])

    def test_quality_blocker_is_visible_without_claiming_automation_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); state=root/'.claude/scripts/.state'; state.mkdir(parents=True)
            stamp=dt.datetime.now().astimezone().isoformat()
            (state/'score-state.json').write_text(json.dumps(dict(overall=8.7,generated=stamp,blocking=['schema'])))
            with patch.multiple(memory,VAULT=root,DAILY=root/'daily',
                                SCORE_STATE_PATH=state/'score-state.json'):
                memory.publish_health(state,dict(status='ok',last_attempt=stamp,last_success=stamp))
            text=(root/'🎯 100-Command-Center/Automation-Health.md').read_text()
            self.assertIn('| Puanlama | 🔴 |',text)
            self.assertIn('olcum:',text)
            # Missing daily really is a runtime failure. Once present, only quality is red.
            (root/'daily').mkdir(); (root/'daily/2026-10-07.md').write_text('# Günlük')
            with patch.multiple(memory,VAULT=root,DAILY=root/'daily',SCORE_STATE_PATH=state/'score-state.json'):
                memory.publish_health(state,dict(status='ok',last_attempt=stamp,last_success=stamp))
            text=(root/'🎯 100-Command-Center/Automation-Health.md').read_text()
            self.assertNotIn('OTOMASYON ARIZASI',text)
            self.assertIn('veri kalitesi',text)

    def test_score_does_not_feed_its_own_quality_alarm_back_into_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'Automation-Health.md').write_text(
                '| Bakım | 🟢 | başarılı |\n| Puanlama | 🔴 | şema |\n')
            with patch.object(score,'COMMAND_CENTER',root):
                value,detail=score.metric_l5_health(root,time.time())
            self.assertEqual(value,0)
            self.assertIn('0/1',detail)

    def test_closed_weekly_gate_still_scans_current_open_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); daily=root/'daily'; daily.mkdir()
            (daily/'2026-09-01.md').write_text('## Yapılacaklar\n- Gerçek bekleyen görev\n')
            companion=root/'companion'
            with patch.multiple(memory,VAULT=root,DAILY=daily,COMPANION=companion,
                                DASHBOARD=root/'status.md',
                                SCORE_STATE_PATH=root/'.claude/scripts/.state/score-state.json'), \
                 patch.object(memory,'should_curate',return_value=(False,'7 gun dolmadi')):
                memory.maintain()
            review=(companion/'Memory-Review.md').read_text()
            self.assertIn('Tarama: 1 açık madde',review)
            self.assertIn('Kaynak tarihi 14 günü aşan madde: **1**',review)

    def test_retired_identity_is_not_reused_and_atomic_replace_preserves_mode(self):
        records={'r':dict(id='r',kind='tasks',retired=True,text='Eski görev metni')}
        self.assertIsNone(memory.find_rewritten_identity(records,'tasks','Eski görev metni ve yeni açıklama'))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'script.py'; path.write_text('old'); path.chmod(0o755)
            memory.atomic_write(path,'new')
            self.assertEqual(path.read_text(),'new')
            self.assertEqual(path.stat().st_mode & 0o777,0o755)
