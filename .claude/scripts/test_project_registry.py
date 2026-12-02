from concurrent.futures import ThreadPoolExecutor
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_context as ac
import code_graph as cg
import project_registry as pr
import note_scope_audit as na


class ProjectRoutingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.vault = self.base/'vault'
        (self.vault/'.claude/config').mkdir(parents=True)
        self.manifest = self.vault/'.claude/config/hybrid-projects.json'
        self.manifest.write_text(json.dumps({'version': 1, 'projects': {
            'probe': {'aliases': ['Example Project'], 'note_paths': ['300-Projects/history.md']},
            'other': {'aliases': [], 'note_paths': []}}}))
        self.root = self.base/'checkout'
        self.root.mkdir()
        (self.root/'probe.py').write_text('def save(): return 1\n')
        (self.vault/'300-Projects').mkdir()
        (self.vault/'300-Projects/history.md').write_text('---\ntype: session-note\n---\nsave decision')
        (self.vault/'300-Projects/foreign.md').write_text('---\nproject: other\n---\nsave decision')

    def bind(self, root=None, project='probe', source=None):
        return pr.register(project, root or self.root, source, self.vault)

    def test_hook_guidance_has_shell_parity_and_codex_copy(self):
        hooks = Path(__file__).resolve().parents[1]/'hooks'
        sh = (hooks/'session-start.sh').read_text()
        ps = (hooks/'session-start.ps1').read_text()
        bash_hint = next(line for line in sh.splitlines() if line.startswith('Kod görevinde ')).rstrip("'")
        ps_hint = next(line for line in ps.splitlines() if line.startswith('Kod görevinde '))
        self.assertEqual(bash_hint, ps_hint)
        codex = Path(__file__).resolve().parents[2]/'.codex/hooks/session-start.sh'
        self.assertEqual(codex.read_text(), sh)

    def test_alias_resolves_exactly_no_substring_default(self):
        self.bind()
        result = pr.resolve('example project', cwd=self.base, vault=self.vault)
        self.assertEqual(result['project'], 'probe')
        with self.assertRaisesRegex(ValueError, 'unknown-project'):
            pr.resolve('Example', vault=self.vault)
        with self.assertRaisesRegex(ValueError, 'project-required'):
            pr.resolve(cwd=self.base, vault=self.vault)

    def test_two_worktrees_require_selection_and_keep_separate_indexes(self):
        second = self.base/'second'; second.mkdir()
        self.bind(); self.bind(second)
        result = pr.resolve('probe', cwd=self.base, vault=self.vault)
        self.assertEqual(result['status'], 'ambiguous-checkout')
        self.assertIsNone(result['source_root'])
        self.assertEqual(pr.resolve('probe', cwd=second, vault=self.vault)['source_root'], str(second))
        self.assertEqual(pr.resolve('probe', root=self.root, vault=self.vault)['source_root'], str(self.root))
        self.assertNotEqual(cg.index_path('probe', second, self.vault), cg.index_path('probe', self.root, self.vault))

    def test_cwd_infers_only_registered_nearest_checkout(self):
        self.bind()
        child = self.root/'nested'; child.mkdir()
        self.bind(child, 'other')
        self.assertEqual(pr.resolve(cwd=child, vault=self.vault)['project'], 'other')
        self.assertEqual(pr.resolve('probe', cwd=child, vault=self.vault)['project'], 'probe')

    def test_checkout_and_source_root_are_distinct(self):
        source = self.root/'scripts'; source.mkdir()
        self.bind(source=source)
        result = pr.resolve(cwd=self.root, vault=self.vault)
        self.assertEqual(result['source_root'], str(source))
        self.assertEqual(pr.resolve(root=source, vault=self.vault)['checkout'], str(self.root))
        with self.assertRaisesRegex(ValueError, 'within-checkout'):
            self.bind(source=self.vault)

    def test_registration_idempotent_but_never_reassigns_checkout(self):
        self.bind(); self.bind()
        self.assertEqual(len(pr.bindings(self.vault, pr.manifest(self.vault))), 1)
        with self.assertRaisesRegex(ValueError, 'already-bound'):
            self.bind(project='other')

    def test_concurrent_registration_keeps_both_checkouts(self):
        second = self.base/'second'; second.mkdir()
        with ThreadPoolExecutor(2) as pool:
            entries = list(pool.map(self.bind, [self.root, second]))
        stored = pr.bindings(self.vault, pr.manifest(self.vault))
        self.assertEqual({i['checkout'] for i in entries}, {i['checkout'] for i in stored})

    def test_corrupt_state_is_not_reset(self):
        path = pr.state_path(self.vault); path.parent.mkdir(parents=True)
        path.write_text('{broken')
        with self.assertRaises(ValueError): self.bind()
        self.assertEqual(path.read_text(), '{broken')

    def test_manifest_rejects_colliding_alias_and_escape(self):
        data = json.loads(self.manifest.read_text())
        data['projects']['other']['aliases'] = ['example project']
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'duplicate-project-alias'): pr.manifest(self.vault)
        data['projects']['other']['aliases'] = []
        data['projects']['probe']['note_paths'] = ['../foreign.md']
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'unsafe-note-path'): pr.manifest(self.vault)

    def test_moved_checkout_does_not_use_old_index(self):
        self.bind()
        self.root.rename(self.base/'moved')
        result = pr.resolve('probe', cwd=self.base, vault=self.vault)
        self.assertEqual(result['status'], 'missing-or-moved-checkout')
        self.assertIsNone(result['source_root'])

    def test_unknown_explicit_root_cannot_fall_back(self):
        self.bind()
        result = pr.resolve('probe', root=self.vault, vault=self.vault)
        self.assertEqual(result['status'], 'unregistered-root')
        self.assertIsNone(result['source_root'])

    def test_notes_default_has_no_graph_io_and_reads_mapped_history(self):
        with patch('hybrid_query.cg.load', side_effect=AssertionError('graph read')):
            result = ac.run('save', 'Example Project', cwd=self.base, vault=self.vault)
        self.assertEqual(result['mode'], 'notes')
        self.assertEqual(result['routing']['status'], 'unbound-project')
        self.assertEqual([n['path'] for n in result['notes']['results']], ['300-Projects/history.md'])
        self.assertFalse(result['notes']['results'][0]['claim_verified'])

    def test_ambiguous_graph_retains_notes_without_loading_graph(self):
        second = self.base/'second'; second.mkdir()
        self.bind(); self.bind(second)
        with patch('hybrid_query.cg.load', side_effect=AssertionError('graph read')):
            result = ac.run('save', 'probe', cwd=self.base, symbol='save', vault=self.vault)
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['code_graph']['status'], 'ambiguous-checkout')
        self.assertTrue(result['notes']['results'])

    def test_refresh_is_explicit_and_only_the_selected_checkout_is_passed(self):
        second = self.base/'second'; second.mkdir()
        self.bind(); self.bind(second)
        with patch('agent_context.im.refresh', side_effect=AssertionError('implicit refresh')):
            ac.run('save', 'probe', root=self.root, vault=self.vault)
        with self.assertRaisesRegex(ValueError, 'refresh-requires'):
            ac.run('save', 'probe', root=self.root, vault=self.vault, refresh=True)
        with patch('agent_context.im.refresh', return_value={'status':'fresh'}) as refresh:
            ac.run('save', 'probe', root=self.root, symbol='save', vault=self.vault, refresh=True)
        refresh.assert_called_once_with('probe', self.root, self.vault)

    def test_refresh_state_failure_retains_notes(self):
        self.bind()
        with patch('agent_context.im.refresh', side_effect=ValueError('corrupt state preserved')):
            result = ac.run('save', 'probe', root=self.root, symbol='save', vault=self.vault, refresh=True)
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['maintenance']['status'], 'failed')
        self.assertTrue(result['notes']['results'])

    def test_registered_alias_in_note_field_is_not_foreign_but_near_name_is(self):
        good=self.vault/'300-Projects/history.md'
        good.write_text('---\nproject: Example Project\n---\nsave decision')
        other=self.vault/'300-Projects/near.md'
        other.write_text('---\nproject: Example Project Extra\ntags: [probe]\n---\nsave decision')
        result=ac.run('save', 'probe', cwd=self.base, vault=self.vault)
        self.assertEqual([n['path'] for n in result['notes']['results']], ['300-Projects/history.md'])

    def test_source_association_is_hashed_without_verifying_note_claims(self):
        data=json.loads(self.manifest.read_text())
        data['projects']['probe']['note_sources']={'300-Projects/history.md':['probe.py','deleted.py']}
        self.manifest.write_text(json.dumps(data));self.bind()
        result=ac.run('save','probe',cwd=self.base,vault=self.vault)
        note=result['notes']['results'][0]
        self.assertFalse(note['claim_verified'])
        self.assertEqual(note['source_links'][0]['status'],'present')
        self.assertIn('sha256',note['source_links'][0])
        self.assertEqual(note['source_links'][1]['status'],'missing')
        self.assertFalse(note['source_links'][0]['claim_verified'])

    def test_source_link_manifest_cannot_escape_checkout(self):
        data=json.loads(self.manifest.read_text())
        data['projects']['probe']['note_sources']={'300-Projects/history.md':['../foreign.py']}
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'unsafe-note-source'):pr.manifest(self.vault)

    def test_source_symlink_cannot_supply_current_evidence(self):
        outside=self.base/'outside.py';outside.write_text('sensitive')
        link=self.root/'linked.py';link.symlink_to(outside)
        result={'notes':{'results':[{'path':'300-Projects/history.md'}]}}
        ac.attach_source_links(result,self.root,{'300-Projects/history.md':['linked.py']})
        self.assertEqual(result['notes']['results'][0]['source_links'][0]['status'],'unsafe-path')
        self.assertNotIn('sha256',result['notes']['results'][0]['source_links'][0])

    def test_scope_audit_candidates_are_not_applied_and_lifecycle_is_excluded(self):
        candidate=self.vault/'300-Projects/probe-review.md'
        candidate.write_text('---\ntype: project-note\n---\nsave decision')
        retired=self.vault/'300-Projects/probe-old.md'
        retired.write_text('---\nstatus: retired\n---\nsave decision')
        before=candidate.read_bytes()
        result=na.audit(self.vault)
        self.assertEqual(result['candidate_count'],1)
        self.assertEqual(result['lifecycle_excluded'],1)
        self.assertEqual(candidate.read_bytes(),before)
        queried=ac.run('save','probe',cwd=self.base,vault=self.vault)
        self.assertNotIn('300-Projects/probe-review.md',[n['path'] for n in queried['notes']['results']])

    def test_registered_cwd_uses_graph_then_refuses_changed_source(self):
        self.bind()
        bundle = {'metadata': {'project': 'probe', 'root': str(self.root), 'files': cg.inventory(self.root)},
                  'graph': {'nodes': [{'id': 's', 'label': 'save()', 'source_file': 'probe.py', 'source_location': 'L1'}], 'edges': []}}
        cg.atomic_json(cg.index_path('probe', self.root, self.vault), bundle)
        result = ac.run('save', cwd=self.root, symbol='save', vault=self.vault)
        self.assertEqual(result['code_graph']['status'], 'ready')
        (self.root/'probe.py').write_text('def archive(): return 2\n')
        result = ac.run('save', cwd=self.root, symbol='save', vault=self.vault)
        self.assertEqual(result['code_graph']['status'], 'stale')
        self.assertNotIn('result', result['code_graph'])
        self.assertTrue(result['notes']['results'])

    def test_unregister_removes_missing_checkout_and_rejects_unknown(self):
        second = self.base/'dead-worktree'; second.mkdir()
        self.bind(second)
        import shutil
        shutil.rmtree(second)
        removed = pr.unregister(second, vault=self.vault)
        self.assertEqual(removed['removed']['checkout'], str(second))
        self.assertEqual(pr.bindings(self.vault, pr.manifest(self.vault)), [])
        with self.assertRaisesRegex(ValueError, 'checkout-not-registered'):
            pr.unregister(second, vault=self.vault)


if __name__ == '__main__': unittest.main()
