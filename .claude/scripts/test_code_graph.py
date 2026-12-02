"""Behavior gates for graph freshness, scope, evidence and atomic publication."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_graph as cg
import ai_context


class CodeGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name)/'vault'
        self.root = Path(self.tmp.name)/'source'
        self.root.mkdir()
        (self.root/'probe.py').write_text('def save():\n    return 1\n')
        self.files = cg.inventory(self.root)
        self.graph = {'nodes': [{'id':'a', 'label':'save()', 'source_file':'probe.py', 'source_location':'L1'}],
                      'edges': []}
        self.bundle = {'metadata': {'project':'probe', 'root':str(self.root), 'files':self.files},
                       'graph':self.graph}

    def publish(self):
        cg.atomic_json(cg.index_path('probe', self.root, self.vault), self.bundle)

    def test_same_size_restored_mtime_edit_is_stale(self):
        import os
        p = self.root/'probe.py'; old = p.stat()
        p.write_text('def save():\n    return 2\n')
        os.utime(p, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(cg.freshness(self.bundle)['changed'], ['probe.py'])
        with self.assertRaisesRegex(ValueError, 'stale-index'):
            cg.query(self.bundle, 'save')

    def test_added_and_deleted_sources_detected(self):
        (self.root/'probe.py').unlink()
        (self.root/'added.cs').write_text('class Added {}')
        status = cg.freshness(self.bundle)
        self.assertEqual(status['added'], ['added.cs'])
        self.assertEqual(status['deleted'], ['probe.py'])

    def test_explicit_stale_result_is_labelled(self):
        (self.root/'probe.py').unlink()
        result = cg.query(self.bundle, 'save', allow_stale=True)
        self.assertFalse(result['freshness']['fresh'])

    def test_checkout_and_project_identity_are_separate(self):
        self.assertNotEqual(cg.index_path('probe',self.root,self.vault),
                            cg.index_path('probe',self.root.parent/'other',self.vault))
        self.assertNotEqual(cg.index_path('probe',self.root,self.vault),
                            cg.index_path('probe-docs',self.root,self.vault))
        self.publish()
        self.bundle['metadata']['root'] = '/wrong-checkout'
        self.publish()
        with self.assertRaisesRegex(ValueError,'scope-mismatch'):
            cg.load('probe',self.root,self.vault)

    def test_hidden_build_and_symlink_sources_excluded(self):
        for d in ['.secret', 'build-debug', 'node_modules']:
            (self.root/d).mkdir();(self.root/d/'ignored.py').write_text('secret')
        (self.root/'linked.py').symlink_to(self.root/'probe.py')
        self.assertEqual(cg.inventory(self.root),self.files)

    def test_external_placeholder_has_no_fake_source(self):
        self.graph['nodes'].append({'id':'x','label':'Path','source_file':'','source_location':''})
        cg.validate_graph(self.graph,self.files)
        result=cg.query(self.bundle,'Path')
        self.assertTrue(result['nodes'][0]['source_unresolved'])
        self.assertIsNone(result['nodes'][0]['source']['file'])
        self.graph['edges']=[{'source':'a','target':'x','source_file':'probe.py','relation':'references'}]
        cg.validate_graph(self.graph,self.files)
        edge=cg.query(self.bundle,'save')['edges'][0]
        self.assertFalse(edge['target_resolved'])
        self.assertIsNone(edge['target_definition']['file'])

    def test_out_of_root_and_dangling_data_rejected(self):
        self.graph['nodes'][0]['source_file']='../private.py'
        with self.assertRaisesRegex(ValueError,'outside-snapshot'):
            cg.validate_graph(self.graph,self.files)
        self.graph['nodes'][0]['source_file']='probe.py'
        self.graph['edges']=[{'source':'missing','target':'missing'}]
        with self.assertRaisesRegex(ValueError,'unbound-edge'):
            cg.validate_graph(self.graph,self.files)

    def test_external_edge_does_not_invent_definition(self):
        self.graph['edges']=[{'source':'a','target':'pathlib','source_file':'probe.py',
                             'source_location':'L1','relation':'imports'}]
        cg.validate_graph(self.graph,self.files)
        edge=cg.query(self.bundle,'save')['edges'][0]
        self.assertFalse(edge['target_resolved'])
        self.assertIsNone(edge['target_label'])

    def test_avalonia_alias_restores_original_source(self):
        self.assertEqual(cg.snapshot_alias('Views/Main.axaml'), 'Views/Main.xaml')
        self.assertEqual(cg.snapshot_alias('Views/Main.axaml.cs'), 'Views/Main.xaml.cs')
        graph={'nodes':[{'id':'view','label':'Main.xaml','source_file':'Views/Main.xaml'}],'edges':[]}
        cg.restore_sources(graph, {'Views/Main.xaml':'Views/Main.axaml'})
        self.assertEqual(graph['nodes'][0]['source_file'],'Views/Main.axaml')
        self.assertEqual(graph['nodes'][0]['label'],'Main.axaml')

    def test_extensionless_bin_scripts_included_but_scratch_and_binary_excluded(self):
        (self.root/'bin').mkdir()
        script = self.root/'bin/cli'
        script.write_text('#!/usr/bin/env python3\ndef cli(): return 1\n')
        (self.root/'bin/binary').write_bytes(b'\x00\x01')
        (self.root/'work').mkdir()
        (self.root/'work/vendor.py').write_text('def vendor(): pass')
        files = cg.inventory(self.root)
        self.assertIn('bin/cli', files)
        self.assertNotIn('bin/binary', files)
        self.assertNotIn('work/vendor.py', files)
        self.assertEqual(cg.snapshot_alias('bin/cli', script.read_bytes()), 'bin/cli.py')
        self.assertEqual(cg.shebang_extension(b'#!/usr/bin/env -S bash -eu\n'), '.sh')
        self.assertIsNone(cg.shebang_extension(b'#!/bin/notpython3\n'))
        graph = {'nodes': [{'id': 'cli', 'label': 'cli', 'source_file': 'bin/cli.py'}], 'edges': []}
        cg.restore_sources(graph, {'bin/cli.py': 'bin/cli'})
        self.assertEqual(graph['nodes'][0]['source_file'], 'bin/cli')

    def test_extensionless_alias_collision_preserves_previous_index(self):
        (self.root/'probe').write_text('#!/usr/bin/python3\ndef main(): pass\n')
        self.publish()
        destination = cg.index_path('probe', self.root, self.vault)
        old = destination.read_bytes()
        executable = Path(self.tmp.name)/'graphify'; executable.touch()
        with self.assertRaisesRegex(ValueError, 'snapshot-alias-collision'):
            cg.build('probe', self.root, executable, self.vault)
        self.assertEqual(destination.read_bytes(), old)

    def test_live_source_window_rejects_changed_bytes_and_symlinks(self):
        nodes=cg.query(self.bundle,'save')['nodes']
        (self.root/'probe.py').write_text('def save(): return 99')
        with self.assertRaisesRegex(ValueError,'source-changed-during-window'):
            cg.source_windows(self.bundle,nodes)
        (self.root/'probe.py').unlink()
        outside=self.root.parent/'outside.py';outside.write_text('private')
        (self.root/'probe.py').symlink_to(outside)
        with self.assertRaisesRegex(ValueError,'unsafe-source-window'):
            cg.source_windows(self.bundle,nodes)

    def test_source_window_lines_and_context_budget_are_bounded(self):
        p=self.root/'probe.py'
        p.write_text('def save():\n'+''.join('    x = '+str(i)+'\n' for i in range(100)))
        self.bundle['metadata']['files']=cg.inventory(self.root)
        nodes=cg.query(self.bundle,'save')['nodes']
        result=cg.source_windows(self.bundle,nodes,max_lines=2,max_chars=20)
        window=result['windows'][0]
        self.assertEqual(window['start_line'],1)
        self.assertLessEqual(window['end_line'],2)
        self.assertLessEqual(len(window['text']),20)
        self.assertTrue(window['truncated'])
        self.assertIn('sha256',window)

    def test_query_direction_file_and_truncation(self):
        self.graph['nodes'].append({'id':'b','label':'caller()', 'source_file':'probe.py','source_location':'L2'})
        self.graph['edges']=[{'source':'b','target':'a','source_file':'probe.py','source_location':'L3',
                             'relation':'calls','confidence':'INFERRED'}]
        result=cg.query(self.bundle,'save',direction='in',file='probe.py')
        self.assertEqual(result['edges'][0]['confidence'],'INFERRED')
        self.assertEqual(result['edges'][0]['evidence']['line'],3)
        self.assertFalse(cg.query(self.bundle,'save',direction='out')['edges'])
        self.assertFalse(cg.query(self.bundle,'save',file='other.py')['nodes'])
        self.assertTrue(cg.query(self.bundle,'',limit=1)['truncated'])

    def test_failed_build_preserves_previous_index(self):
        self.publish(); destination=cg.index_path('probe',self.root,self.vault)
        old=destination.read_bytes()
        executable=Path(self.tmp.name)/'graphify';executable.touch()
        with patch('code_graph.run_backend',return_value=subprocess.CompletedProcess([],1,'','broken')):
            with self.assertRaisesRegex(ValueError,'graphify-failed'):
                cg.build('probe',self.root,executable,self.vault)
        self.assertEqual(destination.read_bytes(),old)

    def test_source_changed_during_build_not_published(self):
        executable=Path(self.tmp.name)/'graphify';executable.touch()
        def extract(args,**kwargs):
            out=Path(args[-1])/'graphify-out';out.mkdir(parents=True)
            (out/'graph.json').write_text(json.dumps(self.graph))
            (self.root/'probe.py').write_text('changed')
            return subprocess.CompletedProcess(args,0,'','')
        with patch('code_graph.run_backend',side_effect=extract):
            with self.assertRaisesRegex(ValueError,'source-changed-during-build'):
                cg.build('probe',self.root,executable,self.vault)
        self.assertFalse(cg.index_path('probe',self.root,self.vault).exists())

    def test_pointer_project_match_and_deep_only_context(self):
        destination=cg.index_path('probe',self.root,self.vault)
        metadata=dict(self.bundle['metadata'],built_at='2026-10-07',node_count=1,edge_count=0)
        cg.atomic_json(destination.with_suffix('.meta.json'),metadata)
        self.assertEqual(len(cg.pointers('Probe',self.vault)),1)
        self.assertFalse(cg.pointers('probe-docs',self.vault))
        bundle=ai_context.build_context_bundle(project='Probe',vault=self.vault)
        self.assertNotIn('code_graphs',bundle['project'])
        self.assertNotIn('Code Graph',ai_context.render_markdown(bundle))
        deep_bundle=ai_context.build_context_bundle(project='Probe',vault=self.vault,deep=True)
        self.assertIn('Code Graph',ai_context.render_markdown(deep_bundle))


    def test_project_key_and_inventory_root_validation(self):
        self.assertEqual(cg.project_key('  Probe  '), 'probe')
        for bad in ('', '   '):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'project-required'):
                cg.project_key(bad)
        with self.assertRaisesRegex(ValueError, 'root-not-directory'):
            cg.inventory(self.root / 'probe.py')

    def test_shebang_extension_variants(self):
        self.assertEqual(cg.shebang_extension(b'#!/usr/bin/python3\n'), '.py')
        self.assertEqual(cg.shebang_extension(b'#!/usr/bin/env python -u\n'), '.py')
        self.assertEqual(cg.shebang_extension(b'#!/bin/bash\n'), '.sh')
        self.assertEqual(cg.shebang_extension(b'#!/usr/bin/env sh\n'), '.sh')
        self.assertIsNone(cg.shebang_extension(b'not a shebang\n'))
        self.assertIsNone(cg.shebang_extension(b'#!\n'))
        self.assertIsNone(cg.shebang_extension(b'#!/usr/bin/env -S\n'))
        self.assertIsNone(cg.shebang_extension(b'#!/bin/notpython3\n'))

    def test_snapshot_alias_passthrough(self):
        self.assertEqual(cg.snapshot_alias('src/main.py'), 'src/main.py')
        self.assertEqual(cg.snapshot_alias('bin/cli'), 'bin/cli')
        self.assertEqual(cg.snapshot_alias('bin/cli', b'plain text\n'), 'bin/cli')
        self.assertEqual(
            cg.snapshot_alias('bin/cli', b'#!/usr/bin/env python3\n'),
            'bin/cli.py',
        )

    def test_validate_graph_rejects_malformed(self):
        with self.assertRaisesRegex(ValueError, 'invalid-graph-schema'):
            cg.validate_graph({'nodes': 'x', 'edges': []}, self.files)
        dup = {'nodes': [dict(self.graph['nodes'][0]), dict(self.graph['nodes'][0])], 'edges': []}
        with self.assertRaisesRegex(ValueError, 'duplicate-node-id'):
            cg.validate_graph(dup, self.files)
        nolabel = {'nodes': [{'id': 'a', 'source_file': 'probe.py'}], 'edges': []}
        with self.assertRaisesRegex(ValueError, 'invalid-node-label'):
            cg.validate_graph(nolabel, self.files)
        noid = {'nodes': [{'label': 'x', 'source_file': 'probe.py'}], 'edges': []}
        with self.assertRaisesRegex(ValueError, 'invalid-node'):
            cg.validate_graph(noid, self.files)
        badedge = {'nodes': self.graph['nodes'],
                   'edges': [{'source': 'a', 'target': 'a', 'source_file': 'other.py'}]}
        with self.assertRaisesRegex(ValueError, 'edge-outside-snapshot'):
            cg.validate_graph(badedge, self.files)

    def test_source_pointer_edges(self):
        ptr = cg.source_pointer(self.root, {'source_file': 'probe.py', 'source_location': 'L12'})
        self.assertTrue(ptr['file'].endswith('probe.py'))
        self.assertEqual(ptr['line'], 12)
        empty = cg.source_pointer(self.root, {'source_file': '', 'source_location': 'L5'})
        self.assertIsNone(empty['file'])
        self.assertIsNone(empty['line'])
        noline = cg.source_pointer(self.root, {'source_file': 'probe.py', 'source_location': 'C3'})
        self.assertIsNone(noline['line'])
        missing = cg.source_pointer(self.root, {'source_file': 'probe.py'})
        self.assertIsNone(missing['line'])

    def test_query_calls_only_filter_and_bool_guard(self):
        self.graph['nodes'].append({'id': 'b', 'label': 'caller()', 'source_file': 'probe.py', 'source_location': 'L2'})
        self.graph['edges'] = [
            {'source': 'b', 'target': 'a', 'source_file': 'probe.py', 'source_location': 'L3', 'relation': 'calls'},
            {'source': 'b', 'target': 'a', 'source_file': 'probe.py', 'source_location': 'L4', 'relation': 'references'},
        ]
        result = cg.query(self.bundle, 'save', calls_only=True)
        self.assertEqual(len(result['edges']), 1)
        self.assertEqual(result['edges'][0]['relation'], 'calls')
        self.assertEqual(result.get('relation_filter'), 'calls')
        self.assertEqual(len(cg.query(self.bundle, 'save')['edges']), 2)
        with self.assertRaisesRegex(ValueError, 'calls-only-must-be-boolean'):
            cg.query(self.bundle, 'save', calls_only='yes')

    def test_svelte_supported_and_unindexed_in_root_import_placeholder_safe(self):
        (self.root/'App.svelte').write_text('<script>\n  function mount() { return 1; }\n</script>\n')
        files = cg.inventory(self.root)
        self.assertIn('App.svelte', files)
        raw = {
            'nodes': [
                {'id': 'a', 'label': 'save()', 'source_file': 'probe.py', 'source_location': 'L1'},
                {'id': 'app', 'label': 'App.svelte', 'source_file': 'App.svelte', 'source_location': 'L1'},
                {'id': 'css', 'label': './style.css', 'source_file': 'ui/style.css'},
            ],
            'edges': [{'source': 'a', 'target': 'css', 'source_file': 'probe.py', 'relation': 'imports_from'}],
        }
        validated = cg.validate_graph(cg.normalize_unresolved_imports(raw, files), files)
        css_node = next(n for n in validated['nodes'] if n['id'] == 'css')
        self.assertEqual(css_node['source_file'], '')
        self.assertTrue(css_node['source_unresolved'])
        escape = {'nodes': [{'id': 'esc', 'label': '../secret.css', 'source_file': '../secret.css'}], 'edges': []}
        with self.assertRaisesRegex(ValueError, 'outside-snapshot'):
            cg.validate_graph(cg.normalize_unresolved_imports(escape, files), files)


if __name__=='__main__':
    unittest.main()
