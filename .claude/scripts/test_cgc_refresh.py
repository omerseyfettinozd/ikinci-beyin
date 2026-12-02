import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cgc_refresh as cr
import code_graph as cg
import graph_backend_contract as gb
from _portalock import exclusive


class CGCRefreshTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base/'source'
        self.root.mkdir()
        self.source = self.root/'probe.py'
        self.source.write_text('def caller(): return 1\n')
        self.vault = self.base/'vault'
        self.path = gb.candidate_path('probe', self.root, self.vault)
        self.path.parent.mkdir(parents=True)
        self.journal = self.path.with_suffix('.refresh.json')

    def refresh(self, **kwargs):
        return cr.refresh('probe', self.root, Path(sys.executable), self.vault, **kwargs)

    def worker(self, args, **kwargs):
        output = Path(args[args.index('--output')+1])
        output.write_text(json.dumps({'graph': {'nodes': [{'id': 'caller', 'label': 'caller()',
            'source_file': 'probe.py', 'source_location': 'L1'}], 'edges': []},
            'skipped': {'outside_nodes': 0, 'unbound_edges': 0},
            'backend_version': 'fixture', 'backend_revision': 'fixture-revision'}))
        return {'status': 'passed', 'exit_code': 0}

    def publish(self):
        with patch('cgc_refresh.budget.run', side_effect=self.worker):
            self.assertEqual(self.refresh()['status'], 'updated')
        return self.path.read_bytes()

    def test_success_is_fresh_and_never_replaces_default(self):
        default = cg.index_path('probe', self.root, self.vault)
        default.parent.mkdir(parents=True, exist_ok=True)
        default.write_bytes(b'unchanged-default')
        self.publish()
        bundle = gb.load('probe', self.root, 'codegraphcontext', self.vault)
        self.assertTrue(cg.freshness(bundle)['fresh'])
        self.assertFalse(bundle['metadata']['relationship_claim_verified'])
        self.assertEqual(default.read_bytes(), b'unchanged-default')
        with patch('cgc_refresh.budget.run', side_effect=AssertionError('must skip fresh')):
            self.assertEqual(self.refresh()['status'], 'fresh')

    def test_budget_failure_keeps_old_candidate_and_cooldown_requires_retry(self):
        before = self.publish()
        self.source.write_text('def changed(): return 2\n')
        with patch('cgc_refresh.budget.run', return_value={'status': 'rss-budget-exceeded'}):
            result = self.refresh()
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(result['prior_index_unchanged'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(cg.freshness(gb.load('probe', self.root, 'codegraphcontext', self.vault))['fresh'])
        with patch('cgc_refresh.budget.run', side_effect=AssertionError('no implicit retry')):
            self.assertEqual(self.refresh()['status'], 'cooldown')
        with patch('cgc_refresh.budget.run', side_effect=self.worker):
            self.assertEqual(self.refresh(retry=True)['status'], 'updated')

    def test_source_drift_during_backend_cannot_publish(self):
        before = self.publish()
        def changed(args, **kwargs):
            result = self.worker(args, **kwargs)
            self.source.write_text('def raced(): pass\n')
            return result
        with patch('cgc_refresh.budget.run', side_effect=changed):
            result = self.refresh(force=True)
        self.assertEqual(result['error'], 'source-changed-during-cgc-build')
        self.assertEqual(self.path.read_bytes(), before)

    def test_backend_mutating_snapshot_cannot_publish(self):
        before = self.publish()
        def changed(args, **kwargs):
            result = self.worker(args, **kwargs)
            (Path(args[args.index('--snapshot')+1])/'probe.py').write_text('def replaced():pass\n')
            return result
        with patch('cgc_refresh.budget.run', side_effect=changed):
            self.assertEqual(self.refresh(force=True)['status'], 'failed')
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_index_saved_before_replacement(self):
        self.path.write_bytes(b'{bad')
        with patch('cgc_refresh.budget.run', side_effect=self.worker):
            self.assertEqual(self.refresh()['status'], 'updated')
        backup = self.path.with_name(self.path.stem+'.'+hashlib.sha256(b'{bad').hexdigest()[:12]+'.corrupt.json')
        self.assertEqual(backup.read_bytes(), b'{bad')

    def test_corrupt_journal_preserved_without_backend_run(self):
        self.journal.write_bytes(b'{bad-journal')
        with patch('cgc_refresh.budget.run', side_effect=AssertionError('must not run')):
            with self.assertRaises(ValueError):
                self.refresh()
        self.assertEqual(self.journal.read_bytes(), b'{bad-journal')
        backup = self.journal.with_name(self.journal.stem+'.'+hashlib.sha256(b'{bad-journal').hexdigest()[:12]+'.corrupt.json')
        self.assertEqual(backup.read_bytes(), b'{bad-journal')

    def test_terminal_running_journal_recovers_own_abandoned_directory(self):
        old_work = self.path.parent/('cgc-'+self.path.stem+'-old')
        old_work.mkdir()
        (old_work/'partial.db').touch()
        other = self.path.parent/'cgc-other-checkout-old'
        other.mkdir()
        cg.atomic_json(self.journal, {'attempt_at': time.time(), 'status': 'running',
            'work_directory': old_work.name, 'process_identity': {'pid': 999999999, 'start_ticks': '0'}})
        with patch('cgc_refresh.budget.run', side_effect=self.worker):
            self.assertEqual(self.refresh()['status'], 'updated')
        self.assertFalse(old_work.exists())
        self.assertTrue(other.exists())
        self.assertTrue(json.loads(self.journal.read_text())['recovered_terminal_attempt'])

    def test_running_journal_without_identity_cannot_prove_stopped(self):
        cg.atomic_json(self.journal, {'attempt_at': time.time(), 'status': 'running'})
        before = self.journal.read_bytes()
        with patch('cgc_refresh.budget.run', side_effect=AssertionError('unknown process state')):
            self.assertEqual(self.refresh()['status'], 'attention')
        self.assertEqual(self.journal.read_bytes(), before)

    def test_invalid_process_identity_preserved_as_corrupt(self):
        cg.atomic_json(self.journal, {'attempt_at': time.time(), 'status': 'running',
            'process_identity': {'pid': '../foreign', 'start_ticks': '0'}})
        before = self.journal.read_bytes()
        with self.assertRaisesRegex(ValueError, 'invalid-cgc-refresh-journal'):
            self.refresh()
        self.assertEqual(self.journal.read_bytes(), before)
        self.assertTrue(list(self.path.parent.glob(self.journal.stem+'.*.corrupt.json')))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux live process identity')
    def test_running_backend_identity_must_not_restart(self):
        process = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)'], start_new_session=True)
        try:
            fields = (Path('/proc')/str(process.pid)/'stat').read_text().rsplit(')', 1)[1].split()
            cg.atomic_json(self.journal, {'attempt_at': time.time(), 'status': 'running',
                'process_identity': {'pid': process.pid, 'start_ticks': fields[19]}})
            with patch('cgc_refresh.budget.run', side_effect=AssertionError('cannot restart live attempt')):
                self.assertEqual(self.refresh()['status'], 'busy')
            self.assertIsNone(process.poll())
        finally:
            process.kill()
            process.wait(timeout=5)

    def test_source_size_and_export_limits_preserve_old_candidate(self):
        before = self.publish()
        with patch('cgc_refresh.budget.run', side_effect=AssertionError('source preflight')):
            result = self.refresh(force=True, max_bytes=1)
        self.assertEqual(result['error'], 'cgc-source-byte-budget-exceeded')
        with patch('cgc_refresh.budget.run', side_effect=self.worker):
            result = self.refresh(force=True, retry=True, max_export_bytes=1)
        self.assertEqual(result['error'], 'cgc-export-missing-or-budget-exceeded')
        self.assertEqual(self.path.read_bytes(), before)

    def test_malformed_graph_does_not_replace_index(self):
        before = self.publish()
        def invalid(args, **kwargs):
            self.worker(args, **kwargs)
            path = Path(args[args.index('--output')+1])
            data = json.loads(path.read_text())
            data['graph']['nodes'][0]['source_file'] = '../foreign.py'
            path.write_text(json.dumps(data))
            return {'status': 'passed', 'exit_code': 0}
        with patch('cgc_refresh.budget.run', side_effect=invalid):
            self.assertEqual(self.refresh(force=True)['status'], 'failed')
        self.assertEqual(self.path.read_bytes(), before)

    def test_refresh_lock_is_nonblocking(self):
        with self.path.with_suffix('.refresh.lock').open('a+') as handle, exclusive(handle):
            with patch('cgc_refresh.budget.run', side_effect=AssertionError('already owned')):
                self.assertEqual(self.refresh()['status'], 'busy')

    def test_invalid_budget_has_no_journal_or_backend(self):
        with self.assertRaisesRegex(ValueError, 'invalid-cgc-refresh-budget'):
            self.refresh(timeout=0)
        self.assertFalse(self.journal.exists())

    def test_runtime_interpreter_symlink_keeps_venv_identity(self):
        interpreter = self.base/'venv-python'
        interpreter.symlink_to(sys.executable)
        def check(args, **kwargs):
            self.assertEqual(args[0], str(interpreter))
            return self.worker(args, **kwargs)
        with patch('cgc_refresh.budget.run', side_effect=check):
            self.assertEqual(cr.refresh('probe', self.root, interpreter, self.vault)['status'], 'updated')

    def test_symlink_state_refused_without_reading_or_running(self):
        other = self.base/'other.json'
        other.write_text('foreign-data')
        self.journal.symlink_to(other)
        with self.assertRaisesRegex(ValueError, 'unsafe-cgc-state-symlink'):
            self.refresh()
        self.assertEqual(other.read_text(), 'foreign-data')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux SIGTERM refresh acceptance')
    def test_sigterm_keeps_candidate_cleans_worker_and_allows_explicit_retry(self):
        before = self.publish()
        backend = self.base/'backend'
        worker_pid = self.base/'worker.pid'
        backend.write_text('#!'+sys.executable+'\nimport subprocess,sys,time\nfrom pathlib import Path\n'
            'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])\n'
            'Path('+repr(str(worker_pid))+').write_text(str(p.pid))\ntime.sleep(30)\n')
        backend.chmod(0o700)
        caller = self.base/'caller.py'
        caller.write_text('import sys,json\nfrom pathlib import Path\nsys.path.insert(0,'+
            repr(str(Path(cr.__file__).parent))+')\nimport cgc_refresh as cr\n'
            'print(json.dumps(cr.refresh("probe",Path('+repr(str(self.root))+'),Path('+repr(str(backend))+
            '),Path('+repr(str(self.vault))+'),force=True)))\n')
        process = subprocess.Popen([sys.executable, str(caller)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic()+5
            while not worker_pid.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(worker_pid.exists())
            process.terminate()
            out, error = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0, error)
            result = json.loads(out)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('backend-interrupted', result['error'])
            self.assertEqual(self.path.read_bytes(), before)
            from test_process_budget import stopped
            self.assertTrue(stopped(int(worker_pid.read_text())))
            self.assertEqual(json.loads(self.journal.read_text())['status'], 'failed')
            with patch('cgc_refresh.budget.run', side_effect=self.worker):
                self.assertEqual(self.refresh(force=True, retry=True)['status'], 'updated')
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux hard-kill recovery acceptance')
    def test_hard_killed_parent_cannot_restart_surviving_backend(self):
        before = self.publish()
        backend = self.base/'backend'
        ready = self.base/'ready'
        backend.write_text('#!'+sys.executable+'\nimport time\nfrom pathlib import Path\n'
            'Path('+repr(str(ready))+').touch()\ntime.sleep(30)\n')
        backend.chmod(0o700)
        caller = self.base/'caller.py'
        caller.write_text('import sys\nfrom pathlib import Path\nsys.path.insert(0,'+
            repr(str(Path(cr.__file__).parent))+')\nimport cgc_refresh as cr\n'
            'cr.refresh("probe",Path('+repr(str(self.root))+'),Path('+repr(str(backend))+
            '),Path('+repr(str(self.vault))+'),force=True)\n')
        process = subprocess.Popen([sys.executable, str(caller)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        identity = None
        try:
            deadline = time.monotonic()+5
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            identity = json.loads(self.journal.read_text())['process_identity']
            process.kill()
            process.wait(timeout=5)
            with patch('cgc_refresh.budget.run', side_effect=AssertionError('backend still live')):
                self.assertEqual(self.refresh(force=True)['status'], 'busy')
            self.assertEqual(self.path.read_bytes(), before)
            # Terminate only the actual identity started by this controlled fixture.
            os.killpg(identity['pid'], signal.SIGKILL)
            from test_process_budget import stopped
            self.assertTrue(stopped(identity['pid']))
            with patch('cgc_refresh.budget.run', side_effect=self.worker):
                self.assertEqual(self.refresh(force=True, retry=True)['status'], 'updated')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if identity:
                try:
                    os.killpg(identity['pid'], signal.SIGKILL)
                except ProcessLookupError:
                    pass
