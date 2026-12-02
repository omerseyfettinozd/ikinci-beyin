"""Offline scoped repair regressions."""
import copy, hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import memory_maintain as m

def sha(data): return hashlib.sha256(data).hexdigest()

class ScopedRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.companion=self.root/'🔮 850-Companion';self.companion.mkdir()
        state=self.root/'.claude/scripts/.state';state.mkdir(parents=True);(state/'maintenance.lock').touch()
        self.store=self.companion/'Memory-Records.json';self.queue=self.companion/'Action-Queue.md'
        self.audit=self.root/'audit.json';self.audit.write_text('{"acceptance":"unverified"}')
        self.evidence={'file':'audit.json','sha256':sha(self.audit.read_bytes())}
        self.ids=[f'{n:024x}' for n in range(53)]
        self.records={i:{'id':i,'kind':'tasks','text':'Task '+i,'display_text':'~~Task '+i+'~~ old closure','source':'2026-10-01.md','checked':True,'closure_evidence':[{'file':'old.md','sha256':'0'*64}],'closure_reason':'historical claim','edits':[{'reason':'old edit'}]} for i in self.ids}
        self.save();self.queue.write_bytes(('header\r\n'+'\r\n'.join(self.row(r['display_text'],True) for r in self.records.values())+'\r\nfooter').encode())
    def save(self): self.store.write_text(json.dumps({'version':1,'records':self.records},ensure_ascii=False))
    def read(self): return json.loads(self.store.read_text())['records']
    def row(self,text,checked): return f'- [{"x" if checked else " "}] {text} — kaynak: `daily/2026-10-01.md`'
    def reopen(self,i=None,**extra):
        i=i or self.ids[0]
        return m.reopen_record_scoped(i,expected_record_sha256=m.record_digest(self.read()[i]),actor='root audit',reason='acceptance unverified',review_evidence=self.evidence,vault=self.root,**extra)
    def project(self,ids=None,**extra):
        ids=ids or self.ids[:1]
        return m.publish_scoped_queue({i:m.record_digest(self.read()[i]) for i in ids},expected_queue_sha256=sha(self.queue.read_bytes()),vault=self.root,**extra)
    def test_exact_five_only_preserve_history_no_generated_write(self):
        before=copy.deepcopy(self.records);queue=self.queue.read_bytes()
        with patch.object(m,'_maintain_locked',side_effect=AssertionError('broad maintenance')):
            for i in self.ids[:5]: self.reopen(i)
        after=self.read()
        for i in self.ids[5:]: self.assertEqual(before[i],after[i])
        for i in self.ids[:5]:
            self.assertFalse(after[i]['checked']);self.assertFalse(after[i]['pending_checked']);self.assertEqual(after[i]['acceptance_status'],'unverified')
            self.assertEqual(after[i]['closure_evidence'],before[i]['closure_evidence']);self.assertEqual(after[i]['edits'],before[i]['edits'])
            self.assertEqual(after[i]['closure_history'][-1]['previous_fields']['display_text'],before[i]['display_text'])
        self.assertEqual(queue,self.queue.read_bytes())
    def test_stale_record_and_whole_store_cas(self):
        old=m.record_digest(self.records[self.ids[0]]);self.records[self.ids[0]]['closure_reason']='changed';self.save();before=self.store.read_bytes()
        with self.assertRaisesRegex(ValueError,'record-cas-conflict'):
            m.reopen_record_scoped(self.ids[0],expected_record_sha256=old,actor='a',reason='r',review_evidence=self.evidence,vault=self.root)
        with self.assertRaisesRegex(ValueError,'registry-cas-conflict'):self.reopen(expected_registry_sha256='0'*64)
        self.assertEqual(before,self.store.read_bytes())
    def test_unrelated_edit_and_idempotent_history(self):
        self.records[self.ids[-1]]['extra']='unrelated';self.save();self.reopen();before=self.store.read_bytes()
        self.assertEqual(self.reopen()['status'],'already-reopened');self.assertEqual(before,self.store.read_bytes());self.assertEqual(self.read()[self.ids[-1]]['extra'],'unrelated')
    def test_dry_run_zero_writes(self):
        before={str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()};self.reopen(dry_run=True)
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
    def test_stale_evidence_corrupt_store_symlink_no_backup(self):
        self.audit.write_text('changed');before=self.store.read_bytes()
        with self.assertRaisesRegex(ValueError,'source-evidence-stale'):self.reopen()
        self.assertEqual(before,self.store.read_bytes());self.store.write_text('{bad')
        with self.assertRaises(ValueError):m.reopen_record_scoped(self.ids[0],expected_record_sha256='0'*64,actor='a',reason='r',review_evidence=self.evidence,vault=self.root)
        self.assertEqual(self.store.read_text(),'{bad');self.assertFalse(list(self.root.rglob('*.corrupt*')))
        self.store.unlink();self.store.symlink_to(self.audit)
        with self.assertRaisesRegex(ValueError,'unsafe-scoped-record-path'):m.reopen_record_scoped(self.ids[0],expected_record_sha256='0'*64,actor='a',reason='r',review_evidence=self.evidence,vault=self.root)
    def test_concurrent_different_records(self):
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(self.reopen,self.ids[:2]))
        for i in self.ids[:2]:self.assertFalse(self.read()[i]['checked'])
    def test_exact_projection_other_bytes_registry_replay(self):
        for i in self.ids[:5]:self.reopen(i)
        expected=self.queue.read_bytes();store=self.store.read_bytes()
        for i in self.ids[:5]:expected=expected.replace(self.row(self.records[i]['display_text'],True).encode(),self.row(self.records[i]['text'],False).encode())
        self.project(self.ids[:5]);self.project(self.ids[:5]);self.assertEqual(expected,self.queue.read_bytes());self.assertEqual(store,self.store.read_bytes())
    def test_projection_conflict_and_ambiguous_batch_no_partial_write(self):
        for i in self.ids[:2]:self.reopen(i)
        selected={i:m.record_digest(self.read()[i]) for i in self.ids[:2]}
        with self.assertRaisesRegex(ValueError,'queue-cas-conflict'):m.publish_scoped_queue(selected,expected_queue_sha256='0'*64,vault=self.root)
        self.queue.write_bytes(self.queue.read_bytes()+b'\n'+self.row(self.records[self.ids[1]]['display_text'],True).encode());before=self.queue.read_bytes()
        with self.assertRaisesRegex(ValueError,'row-missing-or-ambiguous'):self.project(self.ids[:2])
        self.assertEqual(before,self.queue.read_bytes());selected[self.ids[0]]='0'*64
        with self.assertRaisesRegex(ValueError,'projection-record-cas-conflict'):m.publish_scoped_queue(selected,expected_queue_sha256=sha(before),vault=self.root)
        self.assertEqual(before,self.queue.read_bytes())
    def test_publication_failure_retry(self):
        self.reopen();before=self.queue.read_bytes()
        with patch.object(m,'_scoped_atomic_write',side_effect=OSError('write failure')):
            with self.assertRaises(OSError):self.project()
        self.assertEqual(before,self.queue.read_bytes());self.assertFalse(self.read()[self.ids[0]]['checked']);self.project()
    def test_annotation_guard_explicit_evidenced_reclosure(self):
        self.reopen();self.assertFalse(m.annotation_checked(self.read()[self.ids[0]],(True,'old closure')))
        with patch.multiple(m,VAULT=self.root,COMPANION=self.companion),patch.object(m,'_maintain_locked'):
            m.edit_record(self.ids[0],checked=True,reason='new observation',closure_evidence=self.evidence)
        r=self.read()[self.ids[0]];self.assertEqual(r['status'],'closed');self.assertTrue(r['pending_checked']);self.assertFalse(r['closure_claim_verified']);self.assertEqual(len(r['closure_history']),1)

    def test_registry_replace_failure_preserves_old_bytes_and_mode(self):
        before=self.store.read_bytes();self.store.chmod(0o640)
        with patch.object(m.os,'replace',side_effect=OSError('replace failure')):
            with self.assertRaises(OSError):self.reopen()
        self.assertEqual(before,self.store.read_bytes())
        self.assertEqual(self.store.stat().st_mode & 0o777,0o640)
        self.assertFalse(list(self.companion.glob('.Memory-Records.json.*')))

    def test_stale_closed_display_survives_next_isolated_maintenance(self):
        import inbox_processor
        self.reopen();history=copy.deepcopy(self.read()[self.ids[0]]['closure_history'])
        with patch.multiple(m,VAULT=self.root,COMPANION=self.companion,DAILY=self.root/'daily',DASHBOARD=self.root/'status.md'), \
             patch.object(m,'should_score',return_value=False), \
             patch.object(m,'should_refresh_restore_proof',return_value=False), \
             patch.object(inbox_processor,'process_inbox'):
            m._maintain_locked()
        record=self.read()[self.ids[0]]
        self.assertFalse(record['checked']);self.assertEqual(record['display_text'],record['text'])
        self.assertEqual(record['acceptance_status'],'unverified');self.assertEqual(record['closure_history'],history)
        self.assertIn(self.row(record['text'],False),self.queue.read_text())

    def test_projection_dry_run_and_missing_lock_are_read_only(self):
        self.reopen();before={str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.project(dry_run=True)
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        lock=self.root/'.claude/scripts/.state/maintenance.lock';lock.unlink()
        with self.assertRaises(FileNotFoundError):self.project(dry_run=True)
        self.assertFalse(lock.exists())
        with self.assertRaises(FileNotFoundError):self.reopen(dry_run=True)
        self.assertFalse(lock.exists())

    def test_same_record_concurrent_cas_one_winner(self):
        expected=m.record_digest(self.records[self.ids[0]])
        def attempt(_):
            try:
                return m.reopen_record_scoped(self.ids[0],expected_record_sha256=expected,actor='root audit',reason='acceptance unverified',review_evidence=self.evidence,vault=self.root)['status']
            except ValueError as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,range(2)))
        self.assertCountEqual(results,['reopened','record-cas-conflict'])
        self.assertEqual(len(self.read()[self.ids[0]]['closure_history']),1)

    def drift_row(self, identity=None, *, struck=True):
        identity=identity or self.ids[0]
        text=self.records[identity]['text']
        display=('~~'+text+'~~' if struck else text)+' → kapandı (kanıt: changed-review).'
        return self.row(display,True)

    def install_drift(self, identity=None, *, struck=True):
        identity=identity or self.ids[0]
        reviewed=self.drift_row(identity,struck=struck)
        self.queue.write_bytes(self.queue.read_bytes().replace(
            self.row(self.records[identity]['display_text'],True).encode(),reviewed.encode()))
        return reviewed

    def test_drift_requires_explicit_reviewed_row_preserves_store_other_bytes(self):
        self.reopen();reviewed=self.install_drift();before=self.queue.read_bytes();store=self.store.read_bytes()
        with self.assertRaisesRegex(ValueError,'row-missing-or-ambiguous'):self.project()
        self.assertEqual(before,self.queue.read_bytes())
        with patch.object(m,'_maintain_locked',side_effect=AssertionError('broad maintenance')):
            self.project(expected_prior_rows={self.ids[0]:reviewed})
        expected=before.replace(reviewed.encode(),self.row(self.records[self.ids[0]]['text'],False).encode())
        self.assertEqual(expected,self.queue.read_bytes());self.assertEqual(store,self.store.read_bytes())
        self.project(expected_prior_rows={self.ids[0]:reviewed})
        self.assertEqual(expected,self.queue.read_bytes());self.assertEqual(store,self.store.read_bytes())

    def test_reviewed_arrow_original_text_accepted(self):
        self.reopen();reviewed=self.install_drift(struck=False);store=self.store.read_bytes()
        self.project(expected_prior_rows={self.ids[0]:reviewed})
        self.assertIn(self.row(self.records[self.ids[0]]['text'],False),self.queue.read_text())
        self.assertEqual(store,self.store.read_bytes())

    def test_reviewed_map_id_bounds_checkbox_source_and_task_reject_no_writes(self):
        self.reopen();reviewed=self.install_drift();before=self.queue.read_bytes();store=self.store.read_bytes()
        invalid_maps=[{}, {self.ids[1]:reviewed}, {self.ids[0]:reviewed,self.ids[1]:reviewed},
                      {self.ids[0]:None}, {self.ids[0]:reviewed+'\n'},
                      {self.ids[0]:'x'*16385},
                      {self.ids[0]:reviewed.replace('[x]','[ ]')},
                      {self.ids[0]:reviewed.replace('2026-10-01.md','different.md')},
                      {self.ids[0]:reviewed.replace(self.records[self.ids[0]]['text'],'Other task')},
                      {self.ids[0]:'arbitrary text'}]
        for mapping in invalid_maps:
            with self.subTest(mapping=mapping):
                with self.assertRaises(ValueError):self.project(expected_prior_rows=mapping)
                self.assertEqual(before,self.queue.read_bytes());self.assertEqual(store,self.store.read_bytes())

    def test_reviewed_drift_stale_queue_and_record_cas_preserve_bytes(self):
        self.reopen();reviewed=self.install_drift();selected={self.ids[0]:m.record_digest(self.read()[self.ids[0]])}
        expected=sha(self.queue.read_bytes());self.queue.write_bytes(self.queue.read_bytes()+b'changed footer')
        before=self.queue.read_bytes();store=self.store.read_bytes()
        with self.assertRaisesRegex(ValueError,'queue-cas-conflict'):
            m.publish_scoped_queue(selected,expected_queue_sha256=expected,vault=self.root,expected_prior_rows={self.ids[0]:reviewed})
        selected[self.ids[0]]='0'*64
        with self.assertRaisesRegex(ValueError,'projection-record-cas-conflict'):
            m.publish_scoped_queue(selected,expected_queue_sha256=sha(before),vault=self.root,expected_prior_rows={self.ids[0]:reviewed})
        self.assertEqual(before,self.queue.read_bytes());self.assertEqual(store,self.store.read_bytes())

    def test_reviewed_drift_duplicate_row_rejected(self):
        self.reopen();reviewed=self.install_drift();original=self.queue.read_bytes()
        for extra in (reviewed,self.row(self.records[self.ids[0]]['text'],False)):
            with self.subTest(extra=extra):
                self.queue.write_bytes(original+b'\n'+extra.encode());before=self.queue.read_bytes()
                with self.assertRaisesRegex(ValueError,'row-missing-or-ambiguous'):
                    self.project(expected_prior_rows={self.ids[0]:reviewed})
                self.assertEqual(before,self.queue.read_bytes())

    def test_reopen_preserves_original_acceptance_claim_verified_in_previous_fields(self):
        self.records[self.ids[0]]['acceptance_claim_verified']=True;self.save()
        self.reopen();record=self.read()[self.ids[0]]
        self.assertIs(record['acceptance_claim_verified'],False)
        previous=record['closure_history'][-1]['previous_fields']
        self.assertIs(previous['acceptance_claim_verified'],True)
        self.assertEqual(previous['display_text'],'~~Task '+self.ids[0]+'~~ old closure')
        self.assertIs(previous['checked'],True);self.assertEqual(previous['closure_reason'],'historical claim')
        # Records that never carried the field keep the previous (field-absent) shape.
        self.reopen(self.ids[1])
        self.assertNotIn('acceptance_claim_verified',self.read()[self.ids[1]]['closure_history'][-1]['previous_fields'])

    def test_reopen_rejects_unrenderable_text_or_source_with_bytes_unchanged(self):
        base=copy.deepcopy(self.records);identity=self.ids[0]
        cases=[('text',None,'record-text-required'),('text',5,'record-text-required'),
               ('text','   ','record-text-required'),('text','a\nb','record-text-must-be-single-line'),
               ('text','a\rb','record-text-must-be-single-line'),('text','a\u2028b','record-text-must-be-single-line'),
               ('text','!!!','record-row-not-renderable'),
               ('source',None,'record-source-required'),('source',5,'record-source-required'),
               ('source','','record-source-required'),('source','  ','record-source-required'),
               ('source','a\nb.md','record-source-must-be-single-line'),
               ('source','a\r\nb.md','record-source-must-be-single-line'),
               ('display_text',7,'record-display-text-must-be-single-line'),
               ('display_text','x\ny','record-display-text-must-be-single-line')]
        for field,value,reason in cases:
            with self.subTest(field=field,value=value):
                self.records=copy.deepcopy(base)
                if value is None: self.records[identity].pop(field)
                else: self.records[identity][field]=value
                self.save();store=self.store.read_bytes();queue=self.queue.read_bytes()
                with self.assertRaisesRegex(ValueError,reason):self.reopen(identity)
                self.assertEqual(store,self.store.read_bytes());self.assertEqual(queue,self.queue.read_bytes())
        # Legitimate nested/dated sources and ordinary text remain accepted.
        self.records=copy.deepcopy(base);self.records[identity]['source']='2026-10-01-notes.md';self.save()
        self.assertEqual(self.reopen(identity)['status'],'reopened')

    def test_projection_malformed_history_raises_value_error_without_writes(self):
        self.reopen();base=copy.deepcopy(self.read());identity=self.ids[0]
        def history(record): return record['closure_history'][-1]
        def previous(record): return history(record)['previous_fields']
        mutators={
            'history-string':lambda r:r.update(closure_history='x'),
            'history-empty':lambda r:r.update(closure_history=[]),
            'history-entry-not-dict':lambda r:r.update(closure_history=[1]),
            'previous-fields-missing':lambda r:history(r).pop('previous_fields'),
            'previous-fields-list':lambda r:history(r).update(previous_fields=[]),
            'previous-fields-none':lambda r:history(r).update(previous_fields=None),
            'previous-checked-missing':lambda r:previous(r).pop('checked'),
            'previous-checked-string':lambda r:previous(r).update(checked='yes'),
            'previous-display-int':lambda r:previous(r).update(display_text=5),
            'record-text-missing':lambda r:r.pop('text'),
            'record-text-int':lambda r:r.update(text=5),
            'record-source-missing':lambda r:r.pop('source'),
            'record-source-list':lambda r:r.update(source=['a']),
            'record-display-int':lambda r:r.update(display_text=5)}
        for name,mutate in mutators.items():
            with self.subTest(name=name):
                self.records=copy.deepcopy(base);mutate(self.records[identity]);self.save()
                store=self.store.read_bytes();queue=self.queue.read_bytes()
                with self.assertRaises(ValueError):self.project()
                with self.assertRaises(ValueError):self.project(dry_run=True)
                self.assertEqual(store,self.store.read_bytes());self.assertEqual(queue,self.queue.read_bytes())

    def test_projection_still_succeeds_with_preserved_acceptance_field(self):
        self.records[self.ids[0]]['acceptance_claim_verified']=True;self.save();self.reopen()
        store=self.store.read_bytes();self.project()
        self.assertIn(self.row(self.records[self.ids[0]]['text'],False),self.queue.read_text())
        self.assertEqual(store,self.store.read_bytes())

if __name__=='__main__':unittest.main()
