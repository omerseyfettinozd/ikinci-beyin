import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_context as ac
import code_graph as cg
import memory_mcp as mm
import project_registry as pr


class MemoryMCPTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.vault, self.root = base/'vault', base/'code'
        (self.vault/'.claude/config').mkdir(parents=True)
        (self.vault/'300-Projects').mkdir()
        self.root.mkdir()
        (self.root/'probe.py').write_text('def caller():\n    return save()\ndef save():\n    return 1\n')
        manifest = {'version': 1, 'projects': {'probe': {'aliases': [], 'note_paths': ['300-Projects/probe*']},
                                              'other': {'aliases': [], 'note_paths': []}}}
        (self.vault/'.claude/config/hybrid-projects.json').write_text(json.dumps(manifest))
        pr.register('probe', self.root, vault=self.vault)
        (self.vault/'300-Projects/probe.md').write_text('---\nproject: probe\n---\nCamera transport uses WebRTC.')
        (self.vault/'300-Projects/foreign.md').write_text('---\nproject: other\n---\nCamera transport uses WebRTC.')
        graph = {'metadata': {'project': 'probe', 'root': str(self.root), 'files': cg.inventory(self.root)},
                 'graph': {'nodes': [{'id': 'c', 'label': 'caller()', 'source_file': 'probe.py', 'source_location': 'L1'},
                                     {'id': 's', 'label': 'save()', 'source_file': 'probe.py', 'source_location': 'L3'}],
                           'edges': [{'source': 'c', 'target': 's', 'source_file': 'probe.py',
                                      'source_location': 'L2', 'relation': 'calls'}]}}
        cg.atomic_json(cg.index_path('probe', self.root, self.vault), graph)

    def call(self, name, **args):
        return mm.call(name, dict(project='probe', **args), self.vault)

    def test_notes_use_identical_cli_core_and_scope(self):
        query = 'Which transport does the camera use?'
        actual = self.call('search_memory', query=query)
        expected = ac.run(query, 'probe', vault=self.vault, mode='notes')
        self.assertEqual(actual, expected)
        self.assertEqual([n['path'] for n in actual['notes']['results']], ['300-Projects/probe.md'])
        self.assertFalse(actual['notes']['results'][0]['claim_verified'])

    def test_symbols_use_registered_root_and_live_source_windows(self):
        actual = self.call('symbol_context', symbol='save', file='probe.py')
        self.assertEqual(actual['routing']['source_root'], str(self.root))
        self.assertEqual(actual['code_graph']['status'], 'ready')
        self.assertIn('def save', actual['code_graph']['result']['source_context']['windows'][0]['text'])
        self.assertTrue(actual['notes']['not_requested'])

    def test_impact_uses_direct_incoming_edges_and_same_core(self):
        actual = self.call('change_impact', symbol='save')
        expected = ac.run('save', 'probe', symbol='save', mode='code', direction='in', vault=self.vault, calls_only=True)
        self.assertEqual(actual, expected)
        self.assertEqual(actual['code_graph']['result']['edges'][0]['source_label'], 'caller()')

    def test_impact_filters_containment_before_limit_without_hiding_symbol_relations(self):
        path = cg.index_path('probe', self.root, self.vault)
        bundle = json.loads(path.read_text())
        bundle['graph']['edges'].insert(0, {'source':'c', 'target':'s', 'relation':'contains',
                                           'source_file':'probe.py', 'source_location':'L3'})
        cg.atomic_json(path, bundle)
        impact = self.call('change_impact', symbol='save', graph_limit=1)
        result = impact['code_graph']['result']
        self.assertEqual(result['edge_count'], 1)
        self.assertEqual(result['edges'][0]['relation'], 'calls')
        self.assertEqual(result['edges'][0]['evidence']['line'], 2)
        self.assertFalse(result['truncated'])
        full = self.call('symbol_context', symbol='save')
        self.assertEqual(full['code_graph']['result']['edge_count'], 2)

    def test_impact_no_calls_does_not_turn_class_membership_into_caller(self):
        path = cg.index_path('probe', self.root, self.vault)
        bundle = json.loads(path.read_text())
        bundle['graph']['edges'] = [{'source':'c', 'target':'s', 'relation':'method',
                                    'source_file':'probe.py', 'source_location':'L3'}]
        cg.atomic_json(path, bundle)
        result = self.call('change_impact', symbol='save')['code_graph']['result']
        self.assertEqual(result['edges'], [])
        self.assertEqual(result['relation_filter'], 'calls')
        self.assertIn('Static graph evidence', result['notice'])

    def test_stale_graph_is_not_rebuilt_and_notes_are_retained(self):
        (self.root/'probe.py').write_text('def replacement(): return 1\n')
        with patch.object(cg, 'build', side_effect=AssertionError('rebuild forbidden')):
            result = self.call('context', query='camera', symbol='save', mode='hybrid')
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['code_graph']['status'], 'stale')
        self.assertTrue(result['notes']['results'])

    def test_unregistered_root_is_degraded_without_reading_foreign_source(self):
        other = self.root.parent/'foreign'; other.mkdir()
        (other/'probe.py').write_text('def save(): return "foreign secret"')
        result = self.call('symbol_context', symbol='save', root=str(other))
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['code_graph']['status'], 'unregistered-root')
        self.assertNotIn('result', result['code_graph'])

    def test_health_current_graph_is_separate_from_unknown_python_receipt(self):
        result = self.call('health')
        self.assertEqual(result['code_graph']['status'], 'ready')
        self.assertTrue(result['code_graph']['freshness']['fresh'])
        self.assertEqual(result['python_verification']['status'], 'unknown')

    def test_health_stale_graph_does_not_hide_unknown_acceptance(self):
        (self.root/'probe.py').write_text('new source')
        result = self.call('health')
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['code_graph']['status'], 'stale')
        self.assertEqual(result['python_verification']['status'], 'unknown')

    def test_optional_health_inventory_keeps_every_checkout_and_selected_root_separate(self):
        other = self.root.parent/'another'; other.mkdir()
        pr.register('probe', other, vault=self.vault)
        result = self.call('health', root=str(self.root), include_checkouts=True)
        self.assertEqual(result['routing']['source_root'], str(self.root))
        self.assertEqual(result['code_graph']['status'], 'ready')
        inventory = result['checkout_inventory']['projects'][0]
        self.assertEqual(inventory['retrieval_status'], 'root-selection-required')
        self.assertEqual(len(inventory['checkouts']), 2)
        self.assertEqual(inventory['project_acceptance']['status'], 'unknown')
        self.assertNotIn('checkout_inventory', self.call('health', root=str(self.root)))
        with self.assertRaises(ValueError):
            self.call('health', include_checkouts=1)

    def test_missing_candidate_never_switches_backend(self):
        result = self.call('symbol_context', symbol='save', backend='codegraphcontext')
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['code_graph']['status'], 'unavailable')

    def test_invalid_arguments_never_reach_retrieval(self):
        cases = [{'query': 'camera', 'refresh': True}, {'query': 'camera', 'vault': '/private'},
                 {'query': 'camera', 'limit': True}, {'query': 'camera', 'limit': 21},
                 {'query': 'camera', 'root': '.'}, {'query': 'camera', 'file': '../private'},
                 {'query': 'camera', 'file': 'C:\\private.txt'}, {'query': 'camera', 'file': '/etc/passwd'},
                 {'query': 'camera', 'backend': 'unknown'}, {'query': ' '}, {'query': 'x' * 2049},
                 {'query': 'camera', 'source_context': 1}]
        with patch.object(ac, 'run', side_effect=AssertionError('invalid arguments reached retrieval')):
            for args in cases:
                with self.subTest(args=args), self.assertRaises(ValueError):
                    self.call('context', **args)

    def test_project_is_mandatory_and_write_tools_are_not_available(self):
        with self.assertRaisesRegex(ValueError, 'required'):
            mm.call('search_memory', {'query': 'camera'}, self.vault)
        for name in ['record_result', 'handoff', 'refresh', 'write_file']:
            with self.assertRaisesRegex(ValueError, 'unknown-tool'):
                mm.call(name, {}, self.vault)

    def test_corrupt_registry_is_preserved(self):
        path = pr.state_path(self.vault); path.write_text('{corrupt')
        with self.assertRaises(ValueError):
            self.call('health')
        self.assertEqual(path.read_text(), '{corrupt')


class WriteSurfaceTests(unittest.TestCase):
    """D8: ikinci tuketici her kipte dogru araclari gorur, yazma kapisi calisir."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name) / 'vault'
        self.vault.mkdir(parents=True)

    def test_visible_tools_read_mode_hides_writers(self):
        shown = mm.visible_tools(False)
        self.assertEqual(len(shown), 5)
        self.assertNotIn('record_result', shown)
        self.assertNotIn('handoff', shown)
        for name in ('context', 'search_memory', 'symbol_context', 'change_impact', 'health'):
            self.assertIn(name, shown)

    def test_visible_tools_write_mode_lists_all_seven(self):
        shown = mm.visible_tools(True)
        self.assertEqual(len(shown), 7)
        self.assertIn('record_result', shown)
        self.assertIn('handoff', shown)

    def test_schema_rejects_unknown_tool(self):
        with self.assertRaises(ValueError):
            mm.schema('bogus-tool')
        spec = mm.schema('context')
        self.assertIn('project', spec['required'])
        self.assertIn('query', spec['required'])
        self.assertFalse(spec['additionalProperties'])

    def test_validate_rejects_coerced_and_unsafe_arguments(self):
        base = {'project': 'probe', 'query': 'kamera', 'limit': 5}
        with self.assertRaises(ValueError):
            mm.validate('search_memory', {**base, 'limit': True})
        with self.assertRaises(ValueError):
            mm.validate('search_memory', {**base, 'en fazla': 5})
        with self.assertRaises(ValueError):
            mm.validate('search_memory', {**base, 'project': '   '})
        with self.assertRaises(ValueError):
            mm.validate('context', {'project': 'probe', 'query': 'x', 'root': 'relative/path'})
        with self.assertRaises(ValueError):
            mm.validate('symbol_context', {'project': 'probe', 'symbol': 's',
                                           'file': '../disari.py'})

    def test_write_call_gating_both_modes(self):
        args = {'project': 'probe', 'root': '/tmp/code', 'task_id': 't-1',
                'actor': 'A', 'summary': 'S', 'source_files': []}
        with self.assertRaises(ValueError):
            mm.call('record_result', args, self.vault)
        with self.assertRaises(ValueError):
            mm.call('record_result', {k: v for k, v in args.items() if k != 'summary'},
                    self.vault, enable_writes=True)


if __name__ == '__main__':
    unittest.main()
