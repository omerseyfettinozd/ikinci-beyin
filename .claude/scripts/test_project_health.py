import json
from pathlib import Path
import unittest
from unittest.mock import patch

import code_graph as cg
import graph_backend_contract as gb
import project_health as ph
import project_registry as pr
import test_memory_mcp as fixtures


class ProjectHealthTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.MemoryMCPTests(); fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.vault, self.root = fixture.vault, fixture.root

    def row(self, report, key='probe'):
        return next(p for p in report['projects'] if p['project'] == key)

    def test_all_projects_show_fresh_missing_and_unknown_acceptance_separately(self):
        with patch.object(ph, 'acceptance', return_value={'status': 'passed', 'tests': 648}):
            report = ph.inspect(self.vault)
        row = self.row(report)
        self.assertEqual(row['checkouts'][0]['graphs']['graphify']['status'], 'fresh')
        self.assertEqual(row['checkouts'][0]['graphs']['codegraphcontext']['status'], 'missing')
        self.assertEqual(row['retrieval_status'], 'ready')
        self.assertEqual(row['project_acceptance']['status'], 'unknown')
        self.assertEqual(self.row(report, 'other')['binding_status'], 'unbound-project')
        self.assertEqual(report['status'], 'observed')

    def test_two_checkouts_are_never_collapsed_to_a_default(self):
        other = self.root.parent/'other-code'; other.mkdir()
        pr.register('probe', other, vault=self.vault)
        row = self.row(ph.inspect(self.vault))
        self.assertEqual(row['retrieval_status'], 'root-selection-required')
        self.assertEqual(len(row['checkouts']), 2)
        self.assertEqual({c['graphs']['graphify']['status'] for c in row['checkouts']}, {'fresh', 'missing'})

    def test_timestamp_preserving_source_change_is_stale(self):
        import os
        source = self.root/'probe.py'; old = source.stat()
        source.write_text('def replacement(): return 2\n')
        os.utime(source, ns=(old.st_atime_ns, old.st_mtime_ns))
        graph = self.row(ph.inspect(self.vault))['checkouts'][0]['graphs']['graphify']
        self.assertEqual(graph['status'], 'stale')
        self.assertEqual(graph['freshness']['changed'], ['probe.py'])

    def test_missing_checkout_is_not_discovered_elsewhere(self):
        self.root.rename(self.root.parent/'moved')
        checkout = self.row(ph.inspect(self.vault))['checkouts'][0]
        self.assertEqual(checkout['route_status'], 'missing-or-moved-checkout')
        self.assertEqual(checkout['graphs'], {})

    def test_corrupt_index_is_invalid_and_preserved(self):
        path = cg.index_path('probe', self.root, self.vault); path.write_text('{broken')
        graph = self.row(ph.inspect(self.vault))['checkouts'][0]['graphs']['graphify']
        self.assertEqual(graph['status'], 'invalid')
        self.assertEqual(path.read_text(), '{broken')

    def test_index_symlink_is_not_read_as_fresh(self):
        path = cg.index_path('probe', self.root, self.vault)
        outside = self.root.parent/'outside.json'; outside.write_bytes(path.read_bytes())
        path.unlink(); path.symlink_to(outside)
        graph = self.row(ph.inspect(self.vault))['checkouts'][0]['graphs']['graphify']
        self.assertEqual(graph['status'], 'invalid')
        self.assertEqual(graph['error'], 'unsafe-index-path')

    def test_source_disappearing_during_observation_is_not_missing_index(self):
        with patch.object(cg, 'freshness', side_effect=FileNotFoundError('source disappeared')):
            graph = ph.graph_state('probe', self.root, 'graphify', self.vault)
        self.assertEqual(graph['status'], 'invalid')
        self.assertIn('source-read-failed', graph['error'])

    def test_candidate_freshness_does_not_replace_default(self):
        bundle = cg.load('probe', self.root, self.vault)
        bundle['metadata'].update(contract=1, backend='codegraphcontext', engine='tree-sitter',
                                  backend_version='probe-v1', backend_revision='source-pinned',
                                  relationship_claim_verified=False)
        gb.publish(bundle, 'probe', self.root, self.vault)
        cg.index_path('probe', self.root, self.vault).unlink()
        row = self.row(ph.inspect(self.vault))
        graphs = row['checkouts'][0]['graphs']
        self.assertEqual(graphs['codegraphcontext']['status'], 'fresh')
        self.assertEqual(graphs['graphify']['status'], 'missing')
        self.assertEqual(row['retrieval_status'], 'degraded')
        self.assertFalse(graphs['codegraphcontext']['relationship_claim_verified'])

    def test_broken_registry_returns_unknown_and_keeps_original(self):
        path = pr.state_path(self.vault); path.write_text('{broken')
        report = ph.inspect(self.vault)
        self.assertEqual(report['status'], 'unknown')
        self.assertEqual(report['projects'], [])
        self.assertEqual(path.read_text(), '{broken')

    def test_report_and_note_review_do_not_write_or_rebuild(self):
        def files():
            return {str(p): p.read_bytes() for p in self.vault.rglob('*') if p.is_file()}
        before = files()
        with patch.object(cg, 'build', side_effect=AssertionError('automatic indexing')):
            report = ph.inspect(self.vault, include_notes=True)
        self.assertEqual(files(), before)
        self.assertIn('note_scope_review', report)
        self.assertEqual(self.row(report)['routable_historical_notes'], 1)

    def test_unknown_project_is_explicit_failure_not_default_scope(self):
        report = ph.inspect(self.vault, project='not-a-project')
        self.assertEqual(report['status'], 'unknown')
        self.assertEqual(report['projects'], [])

    def test_render_is_honest_about_coverage_and_preserves_separate_rows(self):
        report = ph.inspect(self.vault)
        text = ph.render(report)
        self.assertIn('unknown', text)
        self.assertIn(str(self.root), text)
        self.assertIn('yalnız kasa kaynakları', text)
        self.assertNotIn('🟢', text)

    def collect_row(self):
        import score
        with patch.object(score, 'VAULT', self.vault):
            return next(p for p in ph.collect(self.vault)['projects'] if p['project'] == 'probe')

    def test_non_git_checkout_contributes_no_lag_instead_of_vetoing_project(self):
        import time
        import score
        scratch = self.root.parent / 'scratch-code'; scratch.mkdir()
        pr.register('probe', scratch, vault=self.vault)
        now = time.time()
        with patch.object(score, 'VAULT', self.vault), patch.object(
                score, 'git_head_date',
                side_effect=lambda p: None if Path(p) == scratch else now):
            row = self.collect_row()
        self.assertIsNotNone(row['lag_days'])
        self.assertGreaterEqual(row['lag_days'], 0)

    def test_all_headless_checkouts_keep_lag_explicitly_missing(self):
        import score
        with patch.object(score, 'VAULT', self.vault), patch.object(
                score, 'git_head_date', return_value=None):
            row = self.collect_row()
        self.assertIsNone(row['lag_days'])

    def test_newer_note_has_zero_lag_instead_of_abs_penalty(self):
        import time
        import score
        now = time.time()
        # Not bugün, HEAD ise 10 gün önce -> gecikme 0.0 olmalı
        note = self.vault / '300-Projects' / 'probe.md'
        note.write_text('---\nproject: probe\ncreated: 2026-12-02\nmodified: 2026-12-02\n---\nsave\n')
        head_older = now - 10 * 86400
        with patch.object(score, 'VAULT', self.vault), patch.object(
                score, 'git_head_date', return_value=head_older):
            row = self.collect_row()
        self.assertEqual(row['lag_days'], 0.0)
        # HEAD bugüne yakın, not 10 gün önce -> gecikme ~10 gün olmalı
        note.write_text('---\nproject: probe\ncreated: 2026-11-20\nmodified: 2026-11-20\n---\nsave\n')
        with patch.object(score, 'VAULT', self.vault), patch.object(
                score, 'git_head_date', return_value=now):
            row = self.collect_row()
        self.assertGreater(row['lag_days'], 9.0)


if __name__ == '__main__':
    unittest.main()
