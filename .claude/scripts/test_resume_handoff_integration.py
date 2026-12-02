"""Exercise guarded handoffs through the normal resume consumer, not MCP search."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import ai_context
import project_registry as pr
import task_records as tr


class ResumeHandoffIntegrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.vault = self.base / 'vault'
        self.root = self.base / 'checkout'
        self.root.mkdir()
        (self.vault / '.claude/config').mkdir(parents=True)
        (self.vault / '.claude/config/hybrid-projects.json').write_text(json.dumps({
            'version': 1, 'projects': {'probe': {'aliases': [], 'note_paths': []}}}))
        pr.register('probe', self.root, vault=self.vault)
        self.source = self.root / 'source.py'
        self.source.write_text('def save(): return 1\n')
        args = dict(project='probe', root=str(self.root), task_id='result', actor='test',
                    summary='attributed observation', source_files=[dict(
                        file='source.py', sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())])
        tr.record('record_result', args, self.vault)
        handoff = tr.record('handoff', dict(args, task_id='handoff', result_id='result',
                                         next_action='inspect before continuing'), self.vault)
        self.handoff = self.vault / handoff['record_path']

    def snapshot(self):
        return {p.relative_to(self.vault): p.read_bytes()
                for p in self.vault.rglob('*') if p.is_file()}

    def resume(self, root=None):
        before = self.snapshot()
        bundle = ai_context.build_context_bundle(project='probe', mode='resume',
                                                  vault=self.vault, checkout=root or self.root)
        self.assertEqual(before, self.snapshot())
        return bundle['last_session']

    def test_resume_preserves_attribution_and_source_change_warning(self):
        normal = self.resume()
        self.assertIn('Handoff status: source-bound-record', normal)
        self.assertIn('claims remain unverified', normal)
        self.assertIn('Checkout: ' + str(self.root), normal)
        self.source.write_text('def save(): return 2\n')
        historical = self.resume()
        self.assertIn('historical-source-mismatch', historical)
        self.assertIn('revalidate before resuming', historical)

    def test_resume_cannot_promote_integrity_valid_wrong_kind(self):
        data = json.loads(self.handoff.read_text())
        data['kind'] = 'result'
        fields = ['task_id', 'actor', 'summary', 'kind', 'project', 'checkout', 'source_files']
        data['input_sha256'] = hashlib.sha256(json.dumps(
            {key: data[key] for key in fields}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.assertTrue(tr.valid_record(data))
        self.handoff.write_text(json.dumps(data))
        selected = self.resume()
        self.assertIn('No current source-bound handoff', selected)
        self.assertNotIn('attributed observation', selected)

    def test_resume_does_not_borrow_another_checkout_handoff(self):
        other = self.base / 'other-checkout'
        other.mkdir()
        pr.register('probe', other, vault=self.vault)
        selected = self.resume(other)
        self.assertIn('No current source-bound handoff', selected)
        self.assertNotIn('attributed observation', selected)


if __name__ == '__main__':
    unittest.main()
