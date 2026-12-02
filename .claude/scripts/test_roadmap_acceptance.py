"""Roadmap behavioral regression gates; isolated sources, no cloud/model calls."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import flush
import flush_health
import hybrid_query as hq
import note_schema
import project_health
import project_registry as pr
import note_read


class MeasurementAcceptance(unittest.TestCase):
    def test_e1_running_final_failure_timeout_unknown(self):
        classify = flush_health.classify
        self.assertEqual(classify({'status':'inflight','ts':100}, 101)[0], '🟡')
        self.assertIn('çalışıyor', classify({'status':'inflight','ts':100}, 101)[1])
        self.assertEqual(classify({'status':'ok','ts':100}, 101)[0], '🟢')
        self.assertEqual(classify({'status':'fail','ts':100}, 101)[0], '🔴')
        self.assertIn('timeout', classify({'status':'inflight','ts':100}, 100+flush_health.FLUSH_BUDGET+1)[1])
        self.assertIn('bilinmeyen', classify({'status':'invalid'})[1])
        self.assertIn('bilinmeyen', classify({'status':[]})[1])
        self.assertIn('bilinmeyen', classify({'status':'inflight','ts':float('nan')},101)[1])

    def test_e1_maintenance_observes_final_capture(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);state=root/'state';state.mkdir()
            hook=root/'hook.json';hook.write_text(json.dumps({'session_id':'s','transcript_path':str(root/'transcript')}))
            observed=[]
            def maintain(*args, **kwargs):
                observed.append(json.loads((state/'last-flush.json').read_text())['status'])
            with patch.multiple(flush, STATE_DIR=state, VAULT_ROOT=root), patch('flush.read_transcript',return_value=[]), patch('flush.format_turns',return_value=('captured',2)), patch('flush._summarize_transcript',return_value=('summary',None,[],'offline')), patch('flush._append_daily'), patch('flush.subprocess.run',side_effect=maintain), patch('flush.maybe_trigger_compile'):
                flush._flush_once(argparse.Namespace(hook_input=hook,reason='stop'),dt.datetime.now(dt.timezone.utc))
            self.assertEqual(observed,['ok','ok'])

    def test_e2_safe_yaml_and_role_boundaries(self):
        self.assertIn('invalid-yaml',note_schema.validate('---\ntitle: a: b\n---\nbody')[1])
        self.assertTrue(note_schema.validate('---\n!!python/object/apply:os.system [echo nope]\n---\n')[1])
        self.assertTrue(note_schema.validate('---\ntitle: a\ntitle: b\n---\n')[1])
        self.assertFalse(note_schema.validate('daily text','daily')[1])
        self.assertFalse(note_schema.validate('---\nbaslik: historical\n---\n','archive')[1])
        self.assertIn('missing-or-invalid-type',note_schema.validate('---\ntitle: hand\n---\n')[1])

    def vault(self, folder):
        root=Path(folder);(root/'.claude/config').mkdir(parents=True)
        projects={key:{'aliases':[],'note_paths':['300-Projects/'+key+'.md']} for key in ('a','b')}
        (root/'.claude/config/hybrid-projects.json').write_text(json.dumps({'version':1,'projects':projects}))
        (root/'300-Projects').mkdir();return root

    def test_e3_other_project_unknown_blocks_full_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.vault(folder)
            for key in ('a','b'):(root/'300-Projects'/f'{key}.md').write_text(f'---\nproject: {key}\n---\n')
            report=project_health.collect(root)
            self.assertFalse(report['complete'])
            self.assertEqual(len(report['projects']),2)
            self.assertTrue(all(p['finding_percentage'] is None for p in report['projects']))

    def test_e4_exact_report_scope_search_and_sha_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.vault(folder);checkout=root/'checkout';checkout.mkdir()
            pr.register('a',checkout,vault=root);pr.register('b',root,vault=root)
            path=root/'300-Projects/a.md';path.write_text('---\ntitle: acceptance\ntype: report\n---\nunique acceptance proof\n')
            result=hq.retrieve_notes('unique acceptance','a',root,patterns=('300-Projects/a.md',))
            self.assertEqual(len(result['results']),1)
            digest=result['results'][0]['sha256']
            self.assertEqual(note_read.read('a','300-Projects/a.md',digest,vault=root)['sha256'],digest)
            with self.assertRaisesRegex(ValueError,'outside-active-project'):
                note_read.read('b','300-Projects/a.md',digest,vault=root)
            self.assertFalse(hq.retrieve_notes('unique acceptance','b',root,patterns=('300-Projects/b.md',))['results'])

class RetrievalAcceptance(unittest.TestCase):
    def test_e7_duplicate_sources_do_not_fill_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);notes=root/'300-Projects';notes.mkdir()
            for i in range(7):(notes/f'dup{i}.md').write_text('---\nproject: a\n---\npermission capture policy\n')
            (notes/'different.md').write_text('---\nproject: a\n---\npermission capture policy with distinct constraint\n')
            result=hq.retrieve_notes('permission capture policy','a',root,limit=5)
            self.assertEqual(result['unique_match_count'],2)
            self.assertEqual(result['duplicate_count'],6)
            self.assertEqual(len(result['results']),2)
            self.assertEqual(sum(len(x['duplicate_sources']) for x in result['results']),6)

    def test_e8_condition_context_and_source_lines(self):
        from evidence_window import window
        body='---\ntitle: test\n---\n# Capture\n\nFirst system permission must be granted.\n\nOnly one capture instance can run.\n\nAfterward stop the stream.\n'
        result=window(body,'How many capture instances can run?')
        self.assertIn('permission must',result['text'])
        self.assertEqual(result['text'],''.join(body.splitlines(keepends=True)[result['start_line']-1:result['end_line']]))
        clipped=window('permission\n\n'+'capture '*1000,'capture instance permission',max_chars=100)
        self.assertTrue(clipped['truncated'])
        self.assertFalse(clipped['evidence_sufficient'])

    def test_e8_yaml_title_does_not_anchor_body_passage(self):
        from evidence_window import window
        body = '---\ntitle: capture policy\ntype: report\n---\n\ncapture policy\n\nPermission must be granted first.\n'
        result = window(body, 'capture policy explanation')
        self.assertIn('Permission must be granted first.', result['text'])
        self.assertGreater(result['start_line'], 4)
        self.assertEqual(result['text'], ''.join(body.splitlines(keepends=True)[result['start_line']-1:result['end_line']]))
        self.assertFalse(result['context_omitted'])
        clipped = window(body, 'capture policy explanation', max_chars=15)
        self.assertTrue(clipped['context_omitted'])
        self.assertFalse(clipped['evidence_sufficient'])

    def test_e8_repeated_body_paragraph_keeps_ranked_section_neighbors(self):
        from evidence_window import window
        body = '# General\n\ncapture policy\n\nIrrelevant first rule.\n\n# Capture policy permission\n\ncapture policy\n\nPermission must be granted first.\n'
        result = window(body, 'capture policy permission')
        self.assertIn('Permission must be granted first.', result['text'])
        self.assertIn('Irrelevant first rule.', result['text'])  # complete short note fits the budget
        self.assertEqual(result['text'], ''.join(body.splitlines(keepends=True)[result['start_line']-1:result['end_line']]))

    def test_e8_more_than_one_neighbor_and_complete_small_body(self):
        from evidence_window import window
        body='---\ntitle: capture policy\n---\n# Capture\n\nPermission must be granted.\n\nOnly one instance is allowed.\n\nA further device acceptance remains open.\n\nCapture policy applies.\n'
        result=window(body,'capture policy permission')
        self.assertIn('further device acceptance',result['text'])
        self.assertIn('Permission must be granted',result['text'])
        self.assertFalse(result['context_omitted'])
        self.assertEqual(result['text'],body[result['start_offset']:result['end_offset']])

    def test_e8_large_body_expands_balanced_context_and_reports_omission(self):
        from evidence_window import window
        body=('z'*4000+'\n\nFirst mandatory permission.\n\nSecond mandatory condition.\n\nCapture policy applies.\n\nThird mandatory condition.\n\nFourth mandatory device limit.\n\n'+'z'*4000)
        result=window(body,'capture policy applies',max_chars=250)
        for term in ('First mandatory','Second mandatory','Third mandatory','Fourth mandatory'):
            self.assertIn(term,result['text'])
        self.assertLessEqual(len(result['text']),250)
        self.assertTrue(result['context_omitted']);self.assertFalse(result['evidence_sufficient'])
        self.assertEqual(result['text'],body[result['start_offset']:result['end_offset']])

    def test_e8_huge_single_line_keeps_ranked_anchor_and_true_offsets(self):
        from evidence_window import window
        body='ß'*5000+' camera transport latency is 80ms. '+'x'*5000
        result=window(body,'What is the camera transport latency?',max_chars=500)
        self.assertIn('80ms',result['text']);self.assertTrue(result['context_omitted'])
        self.assertEqual(result['text'],body[result['start_offset']:result['end_offset']])
        self.assertEqual(result['start_line'],1);self.assertGreater(result['start_column'],1)

    def test_e8_disjoint_sections_share_one_budget_and_preserve_source_ranges(self):
        from evidence_window import windows
        body='# Device\n\n## Historical result\n\nengine firmware daemon transfer status\n\n'+('unrelated padding '*400)+'\n\n## Device limits\n\nengine firmware transfer requires explicit permission and device acceptance.\n\n## Another observation\n\nengine daemon transfer observation only.\n'
        result=windows(body,'engine firmware daemon transfer status')
        passages=[result['primary'],*result['additional']]
        self.assertEqual(len(passages),3)
        self.assertTrue(any('requires explicit permission' in p['text'] for p in passages))
        self.assertLessEqual(sum(len(p['text']) for p in passages),3000)
        self.assertEqual(result['exposed_source_chars'],sum(len(p['text']) for p in passages))
        for p in passages:
            self.assertEqual(p['text'],body[p['start_offset']:p['end_offset']])
            self.assertTrue(p['context_omitted'])
            self.assertFalse(p.get('claim_verified',False));self.assertFalse(p['evidence_sufficient'])
        ordered=sorted(passages,key=lambda p:p['start_offset'])
        for first,second in zip(ordered,ordered[1:]):self.assertLessEqual(first['end_offset'],second['start_offset'])

    def test_e8_complete_short_note_does_not_add_duplicate_windows(self):
        from evidence_window import windows
        body='# Device\n\nengine firmware transfer\n\n## Limits\n\nengine transfer requires permission.\n'
        result=windows(body,'engine firmware transfer')
        self.assertEqual(result['primary']['text'],body)
        self.assertFalse(result['additional']);self.assertIsNone(result['primary']['evidence_sufficient'])

    def test_e8_large_primary_dense_line_and_crlf_secondary_offsets(self):
        from evidence_window import windows
        body='# Device\r\n\r\n## Results\r\n\r\n'+('old row filler\r\n'*300)+'engine firmware daemon transfer status\r\n'+('old row filler\r\n'*300)+'\r\n## Limits\r\n\r\nengine transfer needs explicit permission.\r\n'
        result=windows(body,'engine firmware daemon transfer status')
        self.assertIn('engine firmware daemon transfer status',result['primary']['text'])
        self.assertTrue(any('explicit permission' in p['text'] for p in result['additional']))
        for p in [result['primary'],*result['additional']]:
            self.assertEqual(p['text'],body[p['start_offset']:p['end_offset']])
        self.assertLessEqual(result['exposed_source_chars'],3000)

    def test_e8_hybrid_product_exposes_secondary_without_primary_array_alias(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);notes=root/'300-Projects';notes.mkdir()
            body='---\nproject: a\n---\n# Device\n\n## History\n\nengine firmware daemon transfer status\n\n'+('unrelated '*700)+'\n\n## Limits\n\nengine firmware transfer needs permission.\n'
            (notes/'device.md').write_text(body)
            note=hq.retrieve_notes('engine firmware daemon transfer status','a',root)['results'][0]
            self.assertTrue(note['additional_evidence_windows']);self.assertLessEqual(len(note['excerpt']),600)
            self.assertLessEqual(note['evidence_window_budget']['exposed_source_chars'],3000)
            self.assertEqual(note['evidence_window_budget']['exposed_source_chars'],len(note['evidence_window']['text'])+sum(len(p['text']) for p in note['additional_evidence_windows']))
            self.assertFalse(any(p['start_offset']==note['evidence_window']['start_offset'] for p in note['additional_evidence_windows']))

    def test_e8_unheaded_distant_literal_qualifier_fallback_excludes_duplicate_paragraph(self):
        from evidence_window import windows
        original='engine firmware daemon transfer status'
        body=original+'\n\n'+('unrelated filler '*400)+'\n\n'+original+'\n\nengine firmware transfer requires explicit permission.\n'
        result=windows(body,'engine firmware daemon transfer status')
        self.assertEqual(len(result['additional']),1)
        self.assertIn('requires explicit permission',result['additional'][0]['text'])
        self.assertEqual(result['additional'][0]['structural_signal'],'same-section-literal-subject-fallback')
        self.assertIsNone(result['additional'][0]['evidence_sufficient'])
        self.assertLessEqual(result['exposed_source_chars'],3000)

    def test_e8_same_heading_generic_single_word_is_not_subject_qualifier(self):
        from evidence_window import windows
        body='engine firmware daemon transfer status\n\n'+('unrelated '*800)+'\n\nstatus of unrelated record\n'
        self.assertFalse(windows(body,'engine firmware daemon transfer status')['additional'])

class HandoffAndClaimAcceptance(unittest.TestCase):
    vault = MeasurementAcceptance.vault
    def test_e6_newest_valid_handoff_not_foreign_or_stale(self):
        import handoff_select as hs
        import task_records as tr
        with tempfile.TemporaryDirectory() as folder:
            root=self.vault(folder);checkout=root/'checkout';checkout.mkdir()
            source=checkout/'probe.py';source.write_text('def save(): return 1\n')
            pr.register('a',checkout,vault=root)
            args={'project':'a','root':str(checkout),'actor':'test','summary':'old observation','task_id':'old',
                  'source_files':[{'file':'probe.py','sha256':hashlib.sha256(source.read_bytes()).hexdigest()}]}
            tr.record('record_result',args,root)
            tr.record('handoff',dict(args,result_id='old',next_action='old next'),root)
            args.update(task_id='new',summary='new observation')
            tr.record('record_result',args,root)
            tr.record('handoff',dict(args,result_id='new',next_action='new next'),root)
            self.assertEqual(hs.select('a',root)['record']['task_id'],'new')
            self.assertNotIn('record',hs.select('b',root))
            source.write_text('def save(): return 2\n')
            self.assertEqual(hs.select('a',root)['status'],'historical-source-mismatch')
            self.assertIn('revalidate',hs.summary('a',root))

    def test_e11_offline_actor_distinction_and_no_unsupported_closure(self):
        summary=flush._run_offline_summary('**User:** Rapora bak.\n**Assistant:** Proje tamamlandı, karar verildi ve kabul edildi.')
        decisions=summary.split('## Alınan Kararlar')[1].split('## Öğrenilenler')[0]
        self.assertIn('Yok.',decisions)
        self.assertIn('Ajan önerisi/iddiası',summary)
        import memory_maintain as mm
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);daily=root/'daily';daily.mkdir();companion=root/'companion'
            (daily/'2026-01-01.md').write_text('## Yapılacaklar\n- [x] Somut iş tamamlandı\n')
            with patch.multiple(mm,VAULT=root,DAILY=daily,COMPANION=companion,DASHBOARD=root/'status.md'),patch.object(mm,'should_score',return_value=False):
                mm.maintain()
                store=companion/'Memory-Records.json';records=json.loads(store.read_text())['records'];identity=next(iter(records))
                self.assertFalse(records[identity]['checked'])
                before=store.read_bytes()
                with self.assertRaisesRegex(ValueError,'closure-requires'):
                    mm.edit_record(identity,checked=True)
                self.assertEqual(before,store.read_bytes())
                source=daily/'2026-01-01.md'
                mm.edit_record(identity,checked=True,reason='Explicit completion observation',closure_evidence={'file':'daily/2026-01-01.md','sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
                mm.maintain()
                records=json.loads(store.read_text())['records'];self.assertTrue(records[identity]['checked'])
                self.assertEqual(len(records),1);self.assertTrue(records[identity]['edits'])

    def test_e11_queue_checkbox_requires_evidence_and_preserves_reopen(self):
        import memory_maintain as mm
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); daily = root/'daily'; daily.mkdir(); comp = root/'companion'
            source = daily/'2026-01-01.md'; source.write_text('## Yapılacaklar\n- [ ] Somut işi incele\n')
            with patch.multiple(mm, VAULT=root, DAILY=daily, COMPANION=comp, DASHBOARD=root/'status.md'), patch.object(mm, 'should_score', return_value=False):
                mm.maintain()
                store = comp/'Memory-Records.json'; identity = next(iter(json.loads(store.read_text())['records']))
                queue = comp/'Action-Queue.md'; queue.write_text(queue.read_text().replace('[ ]', '[x]'))
                mm.maintain()
                record = json.loads(store.read_text())['records'][identity]
                self.assertFalse(record['checked']); self.assertTrue(record['completion_candidate'])
                self.assertNotIn('closure_evidence', record)
                evidence = {'file':'daily/2026-01-01.md', 'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
                mm.edit_record(identity, checked=True, reason='Explicit source observation', closure_evidence=evidence)
                mm.maintain(); self.assertTrue(json.loads(store.read_text())['records'][identity]['checked'])
                mm.edit_record(identity, checked=False, reason='Reopened for another observation')
                queue.write_text(queue.read_text().replace('[ ]', '[x]'))
                mm.maintain()
                record = json.loads(store.read_text())['records'][identity]
                self.assertFalse(record['checked']); self.assertEqual(len(record['edits']), 2)
                self.assertTrue(record['closure_evidence']); self.assertEqual(record['edits'][1]['previous_checked'], True)

    def test_e11_historical_closed_record_is_preserved_without_fabricated_evidence(self):
        import memory_maintain as mm
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); comp=root/'companion'; comp.mkdir()
            original={'id':'legacy','kind':'tasks','text':'Tarihsel kapanmış görev', 'checked':True, 'source':'old.md', 'sources':['old.md']}
            store=comp/'Memory-Records.json'; store.write_text(json.dumps({'version':1,'records':{'legacy':original}}))
            with patch.multiple(mm,VAULT=root,DAILY=root/'daily',COMPANION=comp,DASHBOARD=root/'status.md'), patch.object(mm,'should_score',return_value=False):
                mm.maintain(); mm.maintain()
                record=json.loads(store.read_text())['records']['legacy']
                self.assertTrue(record['checked']); self.assertNotIn('closure_evidence', record)
                self.assertNotIn('completion_candidate', record)

    def test_e11_noise_exclusion_preserves_original_record(self):
        import memory_maintain as mm
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);comp=root/'companion';comp.mkdir()
            original={'id':'noise','kind':'tasks','text':'<original_task> historical capture','checked':False,'source':'old.md','sources':['old.md']}
            store=comp/'Memory-Records.json';store.write_text(json.dumps({'version':1,'records':{'noise':original}}))
            with patch.multiple(mm,VAULT=root,DAILY=root/'daily',COMPANION=comp,DASHBOARD=root/'status.md'),patch.object(mm,'should_score',return_value=False):mm.maintain()
            data=json.loads(store.read_text());self.assertNotIn('noise',data['records'])
            self.assertEqual(data['retained_noise_records']['noise']['record'],original)
