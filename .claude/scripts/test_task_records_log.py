import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
import task_records as tr
import project_registry as pr


class TaskRecordLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.base = Path(folder.name); self.vault = self.base / 'vault'; self.root = self.base / 'code'
        (self.vault / '.claude/config').mkdir(parents=True); self.root.mkdir()
        (self.vault / '.claude/config/hybrid-projects.json').write_text(
            json.dumps({'version': 1, 'projects': {'probe': {'aliases': [], 'note_paths': []}}}))
        pr.register('probe', self.root, vault=self.vault)
        self.source = self.root / 'code.py'; self.source.write_text('def save(): return 1\n')

    def args(self, task_id='repair-1', summary='Saved result.'):
        return {'project': 'probe', 'root': str(self.root), 'task_id': task_id, 'actor': 'Codex',
                'summary': summary,
                'source_files': [{'file': 'code.py', 'sha256': hashlib.sha256(self.source.read_bytes()).hexdigest()}]}

    def handoff_args(self, task_id='handoff-1', result_id='repair-1'):
        return dict(self.args(task_id=task_id), result_id=result_id, next_action='Inspect saved source.')

    def run_log(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = tr.main(['log', '--project', 'probe', '--root', str(self.root), '--vault', str(self.vault)])
        return code, json.loads(out.getvalue())

    def record_dir(self):
        digest = hashlib.sha256(str(self.root).encode()).hexdigest()[:16]
        return self.vault / '300-Projects' / 'Agent-Tasks' / 'probe' / digest

    def test_empty_checkout_reports_empty_without_creating_directory(self):
        code, data = self.run_log()
        self.assertEqual(code, 0); self.assertEqual(data['status'], 'empty')
        self.assertEqual(data['record_count'], 0); self.assertIsNone(data['latest_handoff'])
        self.assertFalse((self.vault / '300-Projects' / 'Agent-Tasks').exists())

    def test_fresh_records_complete_with_latest_handoff(self):
        tr.record('record_result', self.args(), self.vault)
        tr.record('handoff', self.handoff_args(), self.vault)
        code, data = self.run_log()
        self.assertEqual(code, 0); self.assertEqual(data['status'], 'complete')
        self.assertEqual(data['record_count'], 2); self.assertEqual(data['stale_count'], 0)
        self.assertTrue(all(r['fresh'] and not r['stale_files'] for r in data['records']))
        self.assertEqual(data['latest_handoff']['task_id'], 'handoff-1')
        self.assertEqual(data['latest_handoff']['next_action'], 'Inspect saved source.')
        self.assertFalse(any(r['claim_verified'] or r['task_auto_closed'] for r in data['records']))
        self.assertFalse((self.vault / '🔮 850-Companion/Session-Handoff.md').exists())

    def test_source_change_marks_old_records_stale_and_keeps_new_current(self):
        tr.record('record_result', self.args(), self.vault)
        tr.record('handoff', self.handoff_args(), self.vault)
        self.source.write_text('def save(): return 2\n')
        tr.record('record_result', self.args(task_id='repair-2', summary='New behavior.'), self.vault)
        tr.record('handoff', dict(self.handoff_args(task_id='handoff-2', result_id='repair-2'),
                                  next_action='Verify new behavior.'), self.vault)
        code, data = self.run_log()
        self.assertEqual(code, 2); self.assertEqual(data['status'], 'degraded')
        by_id = {(r['task_id'], r['kind']): r for r in data['records']}
        self.assertFalse(by_id[('repair-1', 'result')]['fresh'])
        self.assertEqual(by_id[('repair-1', 'result')]['stale_files'], ['code.py'])
        self.assertFalse(by_id[('handoff-1', 'handoff')]['fresh'])
        self.assertTrue(by_id[('repair-2', 'result')]['fresh'])
        self.assertTrue(by_id[('handoff-2', 'handoff')]['fresh'])
        self.assertEqual(data['latest_handoff']['task_id'], 'handoff-2')
        self.assertEqual(data['latest_handoff']['next_action'], 'Verify new behavior.')

    def test_log_is_read_only_on_corruption_and_missing_derived_md(self):
        receipt = tr.record('record_result', self.args(), self.vault)
        path = self.vault / receipt['record_path']
        (self.vault / receipt['note_path']).unlink()
        path.write_bytes(b'{bad json')
        before = {p.name: p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
        code, data = self.run_log()
        self.assertEqual(code, 2)
        self.assertEqual(data['records'][0]['error'], 'corrupt-record-rejected')
        self.assertFalse(data['records'][0]['fresh'])
        after = {p.name: p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
        self.assertEqual(before, after)
        self.assertFalse((self.vault / receipt['note_path']).exists())

    def test_unregistered_checkout_is_rejected(self):
        other = self.base / 'elsewhere'; other.mkdir()
        out = io.StringIO()
        with redirect_stdout(out):
            code = tr.main(['log', '--project', 'probe', '--root', str(other), '--vault', str(self.vault)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue())['status'], 'error')


if __name__ == '__main__':
    unittest.main()
