import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_graph as cg
import hybrid_query as hq


class HybridQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name)/'vault'
        (self.vault/'300-Projects').mkdir(parents=True)
        self.root = Path(self.tmp.name)/'code'
        self.root.mkdir()
        (self.root/'probe.py').write_text('def save():\n    return 1\n')

    def note(self, name, metadata='tags: [probe]', text='save decision'):
        path=self.vault/'300-Projects'/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text('---\n'+metadata+'\n---\n\n'+text)
        return path

    def graph(self):
        bundle={'metadata': {'project':'probe','root':str(self.root), 'files':cg.inventory(self.root)},
                'graph': {'nodes':[{'id':'s','label':'save()','source_file':'probe.py','source_location':'L1'}],
                          'edges':[]}}
        cg.atomic_json(cg.index_path('probe',self.root,self.vault),bundle)

    def test_notes_only_never_loads_graph_and_claims_remain_unverified(self):
        self.note('decision.md')
        with patch('hybrid_query.cg.load',side_effect=AssertionError('graph loaded')):
            result=hq.run('save','probe',vault=self.vault)
        self.assertEqual(result['mode'],'notes')
        self.assertFalse(result['notes']['results'][0]['claim_verified'])
        self.assertIsNone(result['notes']['results'][0]['note_date'])

    def test_strict_project_scope_no_foreign_starvation(self):
        for i in range(12): self.note(f'foreign{i}.md','project: other','save save save')
        self.note('good.md','tags:\n  - probe\n  - architecture')
        self.note('probe-other.md','tags: [probe-other]')
        result=hq.run('save','probe',vault=self.vault,limit=1)
        self.assertEqual([n['path'] for n in result['notes']['results']],['300-Projects/good.md'])

    def test_sentence_content_terms_work_without_foreign_scope_leak(self):
        self.note('good.md', text='Camera transport uses WebRTC.')
        for i in range(15):
            self.note(f'foreign{i}.md', 'project: other', 'camera transport camera WebRTC')
        result = hq.run('Which transport does the camera use?', 'probe', vault=self.vault, limit=1)
        notes = result['notes']['results']
        self.assertEqual([n['path'] for n in notes], ['300-Projects/good.md'])
        self.assertIn('WebRTC', notes[0]['excerpt'])
        self.assertFalse(notes[0]['claim_verified'])
        self.assertEqual(result['notes']['cache']['query_policy'], 'literal-sentence-suffix-v2')

    def test_sentence_has_no_hit_when_only_function_words_or_no_content_overlap(self):
        self.note('good.md', text='Which transport does the camera use?')
        for query in ['how how how', 'ne nasil hangi', 'unicorn spaceship telemetry']:
            self.assertFalse(hq.run(query, 'probe', vault=self.vault)['notes']['results'], query)

    def test_short_query_keeps_exact_intersection(self):
        self.note('good.md', text='camera transport')
        self.note('partial.md', text='camera only')
        result = hq.run('camera transport', 'probe', vault=self.vault)
        self.assertEqual([n['path'] for n in result['notes']['results']], ['300-Projects/good.md'])

    def test_sentence_ranking_prefers_distinct_content_matches_to_repeated_one_word(self):
        self.note('good.md', text='camera transport latency budget')
        self.note('partial.md', text='camera ' * 100)
        result = hq.run('What is the camera transport latency budget?', 'probe', vault=self.vault, limit=1)
        self.assertEqual(result['notes']['results'][0]['path'], '300-Projects/good.md')

    def test_sentence_changed_bytes_still_invalidate_the_cache(self):
        p = self.note('good.md', text='camera transport')
        stat = p.stat()
        self.assertTrue(hq.run('Which transport does the camera use?', 'probe', vault=self.vault)['notes']['results'])
        p.write_text('---\ntags: [probe]\n---\nunicorn spaceship')
        os.utime(p, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertFalse(hq.run('Which transport does the camera use?', 'probe', vault=self.vault)['notes']['results'])

    def test_retired_archive_and_symlink_not_returned(self):
        self.note('retired.md','tags: [probe]\nstatus: retired')
        self.note('replaced.md','tags: [probe]\nsuperseded_by: newer')
        p=self.note('900-Archive/old.md')
        (self.vault/'300-Projects/link.md').symlink_to(p)
        self.assertFalse(hq.run('save','probe',vault=self.vault)['notes']['results'])

    def test_explicit_path_does_not_override_foreign_project(self):
        self.note('history.md','type: session-note')
        self.note('foreign.md','project: other')
        result=hq.run('save','probe',vault=self.vault,patterns=('300-Projects/*',))
        self.assertEqual([n['path'] for n in result['notes']['results']],['300-Projects/history.md'])

    def test_same_mtime_changed_note_is_retrieved_live(self):
        p=self.note('decision.md',text='old decision');stat=p.stat()
        self.assertTrue(hq.run('old','probe',vault=self.vault)['notes']['results'])
        p.write_text('---\ntags: [probe]\n---\nnew decision')
        os.utime(p, ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.assertFalse(hq.run('old','probe',vault=self.vault)['notes']['results'])
        self.assertTrue(hq.run('new','probe',vault=self.vault)['notes']['results'])

    def test_hybrid_fresh_then_stale_retains_notes_without_old_graph(self):
        self.note('decision.md');self.graph()
        result=hq.run('save','probe',self.root,'save',vault=self.vault)
        self.assertEqual(result['code_graph']['status'],'ready')
        self.assertEqual(result['code_graph']['result']['nodes'][0]['source']['line'],1)
        (self.root/'probe.py').write_text('def archive(): return 2')
        with patch('hybrid_query.cg.build',side_effect=AssertionError('automatic build')):
            result=hq.run('save','probe',self.root,'save',vault=self.vault)
        self.assertEqual(result['status'],'degraded')
        self.assertEqual(result['code_graph']['status'],'stale')
        self.assertNotIn('result',result['code_graph'])
        self.assertTrue(result['notes']['results'])

    def test_missing_root_or_checkout_index_explicit(self):
        self.graph()
        self.assertEqual(hq.run('save','probe',symbol='save',vault=self.vault)['code_graph']['status'],
                         'root-required')
        other=self.root.parent/'other';other.mkdir()
        result=hq.run('save','probe',other,'save',vault=self.vault)
        self.assertEqual(result['code_graph']['status'],'unavailable')

    def test_corrupt_index_preserved_and_failure_visible(self):
        self.graph();path=cg.index_path('probe',self.root,self.vault)
        path.write_text('{broken')
        result=hq.run('save','probe',self.root,'save',vault=self.vault)
        self.assertEqual(result['status'],'degraded')
        self.assertEqual(path.read_text(),'{broken')

    def test_graph_limit_is_independent_of_small_note_limit(self):
        self.note('a.md',text='save first decision');self.note('b.md',text='save distinct decision');self.graph()
        path=cg.index_path('probe',self.root,self.vault)
        import json
        bundle=json.loads(path.read_text())
        bundle['graph']['edges']=[{'source':'s','target':'external'+str(i),
                                  'source_file':'probe.py','relation':'calls'} for i in range(11)]
        cg.atomic_json(path,bundle)
        result=hq.run('save','probe',self.root,'save',vault=self.vault,limit=1,graph_limit=20)
        self.assertEqual(len(result['notes']['results']),1)
        self.assertTrue(result['notes']['truncated'])
        self.assertEqual(len(result['code_graph']['result']['edges']),11)
        self.assertFalse(result['code_graph']['result']['truncated'])
        with self.assertRaisesRegex(ValueError,'graph-limit'):
            hq.run('save','probe',vault=self.vault,graph_limit=101)

    def test_callback_source_window_does_not_invent_graph_edge(self):
        import json
        source=self.root/'probe.py'
        source.write_text('def save():\n    callback = analyze\n')
        self.graph()
        result=hq.run('save','probe',self.root,'save',vault=self.vault)
        graph=result['code_graph']['result']
        self.assertEqual(graph['edges'],[])
        self.assertIn('callback = analyze',graph['source_context']['windows'][0]['text'])
        self.assertEqual(graph['source_context']['windows'][0]['evidence_type'],'current-source-window')
        disabled=hq.run('save','probe',self.root,'save',vault=self.vault,source_context=False)
        self.assertNotIn('source_context',disabled['code_graph']['result'])

    def test_code_mode_skips_note_scan_and_requires_symbol(self):
        self.graph()
        with patch('hybrid_query.retrieve_notes',side_effect=AssertionError('unrequested note scan')):
            result=hq.run('save','probe',self.root,'save',mode='code',vault=self.vault)
        self.assertEqual(result['mode'],'code')
        self.assertTrue(result['notes']['not_requested'])
        self.assertEqual(result['code_graph']['status'],'ready')
        with self.assertRaisesRegex(ValueError,'code-mode-requires'):
            hq.run('save','probe',mode='code',vault=self.vault)

    def test_limits_and_modes_are_explicit(self):
        with self.assertRaisesRegex(ValueError,'requires-explicit-symbol'):
            hq.run('save','probe',mode='hybrid',vault=self.vault)
        with self.assertRaises(ValueError):hq.run('save','probe',limit=0,vault=self.vault)
        self.note('a.md',text='save first decision');self.note('b.md',text='save distinct decision')
        result=hq.run('save','probe',vault=self.vault,limit=1)
        self.assertTrue(result['notes']['truncated'])
        self.assertEqual(len(result['notes']['results']),1)

    def test_ranking_guarantee_and_byte_only_grouping(self):
        self.note('copy-0.md',text='save ortak kayit satiri')
        self.note('copy-1.md',text='save ortak kayit satiri')
        self.note('distinct.md',text='save zorunlu ek kosul satiri')
        result=hq.run('save ortak kayit','probe',vault=self.vault,limit=5)
        notes=result['notes']
        self.assertIn('en çok 2',notes['ranking_guarantee'])
        paths=[n['path'] for n in notes['results']]
        self.assertIn('300-Projects/distinct.md',paths)
        copies=[n for n in notes['results'] if 'copy-' in n['path']]
        self.assertLessEqual(len(copies),2)
        for note in notes['results']:
            for dup in note.get('duplicate_sources',[]):
                self.assertEqual(dup['sha256'],note['sha256'])


if __name__=='__main__': unittest.main()
