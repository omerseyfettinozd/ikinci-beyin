import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_graph as cg
import direct_source_evidence as ds
import hybrid_query as hq


class DirectSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)/'code'; self.root.mkdir()
        self.vault = Path(self.tmp.name)/'vault'; self.vault.mkdir()
        self.source = self.root/'probe.py'
        self.source.write_text('def save():\n    callback = analyze\n    return 1\n')

    def test_missing_graph_provides_literal_witness_without_graph_claim(self):
        result = hq.run('save callback', 'probe', self.root, 'save', mode='code', vault=self.vault)
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['code_graph']['status'], 'unavailable')
        self.assertNotIn('result', result['code_graph'])
        self.assertIn('callback = analyze', result['direct_source']['windows'][0]['text'])
        self.assertFalse(result['direct_source']['relationships_inferred'])
        self.assertFalse(result['direct_source']['claim_verified'])
        self.assertIn('Direct source witnesses', hq.render(result))

    def test_stale_graph_is_not_promoted_and_same_mtime_reads_current_sha(self):
        bundle = {'metadata': {'project':'probe','root':str(self.root),'files':cg.inventory(self.root)},
                  'graph': {'nodes':[], 'edges':[]}}
        cg.atomic_json(cg.index_path('probe',self.root,self.vault),bundle)
        old = self.source.stat()
        self.source.write_text('def save():\n    return 99\n')
        os.utime(self.source, ns=(old.st_atime_ns,old.st_mtime_ns))
        result = hq.run('save', 'probe', self.root, 'save', mode='code', vault=self.vault)
        self.assertEqual(result['code_graph']['status'],'stale')
        window = result['direct_source']['windows'][0]
        self.assertEqual(window['sha256'],hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertIn('99',window['text'])

    def test_disabled_context_notes_and_unresolved_root_never_scan(self):
        with patch.object(ds,'retrieve',side_effect=AssertionError('unrequested scan')):
            result = hq.run('save','probe',self.root,'save',mode='code',vault=self.vault,source_context=False)
            self.assertNotIn('direct_source',result)
            self.assertNotIn('direct_source',hq.run('save','probe',symbol='save',mode='code',vault=self.vault))

    def test_links_parent_links_outside_and_path_traversal_rejected(self):
        outside = self.root.parent/'outside'; outside.mkdir()
        (outside/'foreign.py').write_text('def save(): return "foreign-secret"')
        (self.root/'link.py').symlink_to(outside/'foreign.py')
        (self.root/'linked').symlink_to(outside, target_is_directory=True)
        for relative in ('link.py','linked/foreign.py','../outside/foreign.py',str(outside/'foreign.py')):
            result = ds.retrieve(self.root,'save','save',relative)
            self.assertFalse(result['windows'],relative)
        result = ds.retrieve(self.root,'save','save')
        self.assertNotIn('foreign-secret', json.dumps(result))

    def test_budgets_and_truncation_are_visible(self):
        self.source.write_text('\n'.join('save '+str(n) for n in range(200)))
        result = ds.retrieve(self.root,'save','save',budgets={'max_files':1,'max_chars':40,'max_lines':3})
        self.assertLessEqual(result['files_read'],1)
        self.assertLessEqual(sum(len(w['text']) for w in result['windows']),40)
        self.assertTrue(result['windows'][0]['truncated'])
        limited = ds.retrieve(self.root,'save','save',budgets={'max_seconds':0})
        self.assertEqual(limited['windows'],[])
        self.assertIn('max_seconds',limited['budget_exhausted'])
        oversized = ds.retrieve(self.root,'save','save',file='probe.py',budgets={'max_file_bytes':8})
        self.assertFalse(oversized['windows'])
        self.assertEqual(oversized['bytes_read'],0)

    def test_hidden_state_excluded_but_explicit_authored_source_allowed(self):
        private = self.root/'.claude/scripts/.state'; private.mkdir(parents=True)
        (private/'private.py').write_text('save secret')
        authored = private.parent/'authored.py'; authored.write_text('def save(): return 7')
        self.assertFalse(ds.retrieve(self.root,'save','save','.claude/scripts/.state/private.py')['windows'])
        self.assertEqual(ds.retrieve(self.root,'save','save','.claude/scripts/authored.py')['windows'][0]['source_file'],
                         '.claude/scripts/authored.py')
        self.assertNotIn('secret',json.dumps(ds.retrieve(self.root,'save','save')))

    def test_no_lexical_match_is_unknown_not_absence_proof(self):
        result = ds.retrieve(self.root,'unicorn telemetry','unicorn')
        self.assertEqual(result['status'],'no-lexical-match')
        self.assertFalse(result['windows'])

    def test_registered_agent_route_rejects_foreign_explicit_root(self):
        import agent_context
        import project_registry as pr
        config = self.vault/'.claude/config'; config.mkdir(parents=True)
        (config/'hybrid-projects.json').write_text(json.dumps({'version':1,'projects':{
            'probe': {'aliases':[], 'note_paths':[]}}}))
        pr.register('probe', self.root, vault=self.vault)
        foreign = self.root.parent/'foreign'; foreign.mkdir()
        (foreign/'secret.py').write_text('def save(): return "foreign-secret"')
        with patch.object(ds,'retrieve',side_effect=AssertionError('unregistered root scan')):
            result = agent_context.run('save',project='probe',root=foreign,symbol='save',mode='code',vault=self.vault)
        self.assertEqual(result['routing']['status'],'unregistered-root')
        self.assertNotIn('direct_source',result)

    def test_far_same_file_helper_definition_has_same_sha_and_keeps_primary(self):
        self.source.write_text('def entry(value):\n    return validate(value)\n'+'\n'*140+
                               'def validate(value):\n    return bool(value)\n')
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(result['windows'][0]['matched_line'],1)
        secondary = result['windows'][1]
        self.assertIn('def validate(value):',secondary['text'])
        self.assertEqual(secondary['sha256'],result['windows'][0]['sha256'])
        association = secondary['literal_association']
        self.assertEqual(association['source_call_line'],2)
        self.assertEqual(association['literal_name'],'validate')
        self.assertFalse(association['binding_verified'])
        self.assertEqual(result['files_read'],1)
        self.assertEqual(result['definition_expansion']['additional_files_read'],0)

    def test_shadowed_argument_is_candidate_with_unknown_runtime_binding(self):
        self.source.write_text('def entry(validate):\n    return validate(1)\n'+'\n'*100+
                               'def validate(value):\n    return value\n')
        result = ds.retrieve(self.root,'entry','entry')
        secondary = result['windows'][1]
        self.assertFalse(secondary['literal_association']['binding_verified'])
        self.assertIn('runtime target unknown',secondary['notice'])
        self.assertFalse(result['relationships_inferred'])

    def test_nearest_observed_calls_get_shared_window_budget_before_other_files(self):
        self.source.write_text('def entry(value):\n    a = nearby(value)\n    b = later(value)\n'
                               '    c = third(value)\n'+'\n'*100+
                               'def nearby(value):\n    return 1\n'+'\n'*100+
                               'def later(value):\n    return 2\n'+'\n'*100+
                               'def third(value):\n    return 3\n')
        (self.root/'unrelated.py').write_text('entry = 4\n')
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(len(result['windows']),3)
        self.assertEqual([w.get('literal_association',{}).get('literal_name') for w in result['windows']],
                         [None,'nearby','later'])
        self.assertTrue(all(w['source_file']=='probe.py' for w in result['windows']))
        self.assertLessEqual(sum(len(w['text']) for w in result['windows']),12000)
        self.assertTrue(all(w['end_line']-w['start_line']+1<=80 for w in result['windows']))

    def test_attribute_nested_and_unobserved_calls_do_not_expand(self):
        self.source.write_text('def entry(value):\n    return object.validate(value)\n'+'\n'*100+
                               'def validate(value):\n    return value\n'
                               'def outer():\n    def nested():\n        return 1\n    return nested()\n')
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(len(result['windows']),1)
        self.assertEqual(result['definition_expansion']['candidate_count'],0)

    def test_expansion_does_not_open_other_files_and_truncated_call_is_not_observed(self):
        self.source.write_text('def entry(value):\n    return remote(value)\n')
        (self.root/'foreign.py').write_text('def remote(value): return "foreign-body"\n')
        result = ds.retrieve(self.root,'entry','entry',file='probe.py')
        self.assertEqual(len(result['windows']),1)
        self.assertEqual(result['files_read'],1)
        self.assertNotIn('foreign-body',json.dumps(result))
        self.source.write_text('def entry(value):\n    return validate(value)\n'+'\n'*100+'def validate(value): return 1\n')
        clipped = ds.retrieve(self.root,'entry','entry',budgets={'max_chars':17})
        self.assertEqual(len(clipped['windows']),1)
        self.assertEqual(clipped['definition_expansion']['candidate_count'],0)
        clipped_line = ds.retrieve(self.root,'entry','entry',budgets={'max_chars':32})
        self.assertEqual(clipped_line['definition_expansion']['candidate_count'],0)

    def test_unparseable_python_keeps_literal_window_without_expansion_claim(self):
        self.source.write_text('def entry(:\n    return validate(value)\n')
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(len(result['windows']),1)
        self.assertEqual(result['definition_expansion']['status'],'unparseable-python')

    def test_non_utf8_decode_offset_mismatch_never_authorizes_helper(self):
        source = ('# coding: latin-1\ndef entry(value):\n    return "é" + validate(value)\n'
                  +'\n'*100+'def validate(value): return value\n')
        self.source.write_bytes(source.encode('latin-1'))
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(len(result['windows']),1)
        self.assertEqual(result['definition_expansion']['candidate_count'],0)
        # Replacement UTF-8 occupies three bytes instead of the parser's two;
        # a clipped name must remain unauthorized despite the inflated length.
        displayed = self.source.read_bytes().decode('utf-8',errors='replace')
        clipped = ds.retrieve(self.root,'entry','entry',budgets={
            'max_chars':displayed.index('validate(value)')+len('validat')})
        self.assertEqual(clipped['definition_expansion']['candidate_count'],0)

    def test_nfkc_identifier_is_not_promoted_as_literal_spelling(self):
        self.source.write_text('def entry(value):\n    return ｖａｌｉｄａｔｅ(value)\n'+'\n'*100+
                               'def validate(value): return value\n')
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(result['definition_expansion']['candidate_count'],0)
        self.assertEqual(len(result['windows']),1)

    def test_utf8_unicode_before_exact_identifier_preserves_valid_span(self):
        self.source.write_text('def entry(value):\n    return "é" + validate(value)\n'+'\n'*100+
                               'def validate(value): return value\n')
        result = ds.retrieve(self.root,'entry','entry')
        self.assertEqual(result['windows'][1]['literal_association']['literal_name'],'validate')


if __name__ == '__main__': unittest.main()
