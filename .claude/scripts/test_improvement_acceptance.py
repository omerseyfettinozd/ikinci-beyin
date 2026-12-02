"""User-visible source selection, scoped resume and durable-history regressions."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import ai_context as ac
import evidence_window as ew
import note_rank as nr

class ImprovementTests(unittest.TestCase):
    def manifest(self, root):
        p=root/'.claude/config';p.mkdir(parents=True)
        (p/'hybrid-projects.json').write_text(json.dumps({'version':1,'projects':{'probe':{'aliases':[],'note_paths':['300-Projects/current.md'],'context_note':'300-Projects/current.md'}}}))
        notes=root/'300-Projects';notes.mkdir();return notes

    def test_decisive_paragraph_beats_earliest_general_link(self):
        bodies={'docs/a.md':'# Project archive\n\nproject graph\n\n[[docs/b]]',
                'docs/b.md':'# Editor prerequisites\n\nBefore graph changes preserve save failure, global undo and dirty state.'}
        items=[{'path':p,'sha256':hashlib.sha256(b.encode()).hexdigest()} for p,b in bodies.items()]
        result=nr.rank(items,bodies,'project graph save undo dirty prerequisites')
        self.assertEqual(result[0]['path'],'docs/b.md')
        self.assertGreater(result[0]['rank_signals']['body_coverage'],result[1]['rank_signals']['body_coverage'])

    def test_different_heading_one_generic_term_not_extra_evidence(self):
        body='# Subject\n\ncapture firmware permission required\n\n'+'padding '*1000+'\n\n# Another\n\nfirmware archive unrelated observation\n'
        result=ew.windows(body,'capture firmware permission')
        self.assertFalse(result['additional'])
        self.assertEqual(result['primary']['text'],body[result['primary']['start_offset']:result['primary']['end_offset']])

    def test_registered_context_beats_similar_report_and_missing_is_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);notes=self.manifest(root)
            (notes/'probe.md').write_text('# Old\nold report')
            (notes/'current.md').write_text('# Current\ncurrent source and open acceptance')
            result=ac.get_project_summary('probe',root)
            self.assertEqual(result['doc_file'],'300-Projects/current.md')
            (notes/'current.md').unlink()
            result=ac.get_project_summary('probe',root)
            self.assertIsNone(result['doc_file']);self.assertIn('unavailable',result['context_status'])

    def test_substring_only_context_is_not_selected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);p=root/'300-Projects';p.mkdir()
            (p/'probe-audit.md').write_text('# Audit\nnot project context')
            self.assertIsNone(ac.get_project_summary('probe',root)['doc_file'])

    def test_project_queue_excludes_unattributed_and_foreign_records(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);notes=self.manifest(root)
            (notes/'current.md').write_text('# Current\nregistered source')
            companion=root/'🔮 850-Companion';companion.mkdir()
            records={str(i):dict(kind='tasks',checked=False,text=text,sources=sources,**extra) for i,(text,sources,extra) in enumerate([
                ('own task',[{'file':'300-Projects/current.md'}],{}),
                ('foreign task',[],{'project':'foreign'}),('unattributed task',[],{}),
                ('retired task',[{'file':'300-Projects/current.md'}],{'retired':True})])}
            (companion/'Memory-Records.json').write_text(json.dumps({'records':records}))
            self.assertEqual(ac.get_open_tasks(root,project='probe'),['- [ ] own task'])
            bundle=ac.build_context_bundle(project='probe',vault=root,mode='minimal')
            self.assertEqual(bundle['open_tasks'],[]);self.assertEqual(bundle['last_session'],'')


class LiteralQueryTests(unittest.TestCase):
    def test_sentence_suffix_variant_and_exact_short_lookup(self):
        import memory_search as ms
        self.assertIn('prototip',ms.query_terms('prototipinde hangi işlem var',sentence=True))
        self.assertEqual(ms.query_terms('prototipinde',sentence=True),['prototipinde'])
        self.assertEqual(ms.term_root('capture_ids'),'capture_ids')

    def test_number_in_question_remains_a_relevance_anchor(self):
        bodies={'a.md':'# Device evidence\n\nDevice acceptance GUI evidence',
                'b.md':'# Test receipt\n\n43 Node checks; GUI acceptance remains open.'}
        items=[{'path':p,'sha256':hashlib.sha256(b.encode()).hexdigest()} for p,b in bodies.items()]
        self.assertEqual(nr.rank(items,bodies,'43 Node device acceptance GUI evidence')[0]['path'],'b.md')

    def test_warm_features_are_reused_and_same_mtime_change_invalidates(self):
        import os
        import note_search_cache as nc
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);p=root/'300-Projects/probe.md';p.parent.mkdir();p.write_text('capture permission old')
            nc.retrieve(root,'capture permission status')
            with patch.object(nr,'features',wraps=nr.features) as build:
                nc.retrieve(root,'capture permission status');self.assertEqual(build.call_count,0)
            stamp=p.stat();p.write_text('capture permission new');os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            with patch.object(nr,'features',wraps=nr.features) as build:
                _,bodies,_=nc.retrieve(root,'capture permission status');self.assertEqual(build.call_count,1)
                self.assertIn('new',bodies['300-Projects/probe.md'])

class LegacyRuntimeTests(unittest.TestCase):
    def test_new_ranker_works_with_preloaded_legacy_search_module(self):
        import memory_search as ms
        from unittest.mock import patch
        import types
        legacy=types.SimpleNamespace(normalize=ms.normalize,query_terms=lambda q,sentence=False:['prototipinde','save'])
        with patch.dict('sys.modules',{'memory_search':legacy}):
            ranked=nr.rank([{'path':'p.md','sha256':'a'*64}],{'p.md':'# Prototip\n\nsave requires permission'},'prototipinde save permission')
            self.assertEqual(ranked[0]['path'],'p.md')
            self.assertGreater(ranked[0]['rank_signals']['literal_relevance'],0)

class RankCacheTests(unittest.TestCase):
    def test_warm_rank_reused_but_timestamp_preserving_source_edit_invalidates(self):
        import os
        import hybrid_query as hq
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);p=root/'300-Projects/probe.md';p.parent.mkdir();p.write_text('---\nproject: probe\n---\ncapture permission old')
            # Source identity is required even in disposable fixtures.
            source=root/'.claude/scripts/source.py';source.parent.mkdir(parents=True);source.write_text('pass\n')
            first=hq.retrieve_notes('capture permission old','probe',root)
            with patch.object(nr,'rank',wraps=nr.rank) as build:
                second=hq.retrieve_notes('capture permission old','probe',root)
                self.assertEqual(build.call_count,0)
                self.assertEqual(second['ranking_cache']['mode'],'source-sha-pool-bound')
            stamp=p.stat();p.write_text('---\nproject: probe\n---\ncapture permission new');os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            with patch.object(nr,'rank',wraps=nr.rank) as build:
                third=hq.retrieve_notes('capture permission old','probe',root)
                self.assertEqual(build.call_count,1)
            self.assertNotEqual(first['results'][0]['sha256'],third['results'][0]['sha256'])
            self.assertEqual(third['ranking_cache']['mode'],'source-sha-pool-bound')

if __name__=='__main__':unittest.main()
