import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import _process_budget as budget


def stopped(pid):
    end = time.monotonic()+1
    while time.monotonic() < end:
        try:
            if (Path('/proc')/str(pid)/'stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z':
                return True
        except (FileNotFoundError, ProcessLookupError):
            return True
        time.sleep(.01)
    return False


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux process-group acceptance')
class ProcessBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def run_script(self, code, **kwargs):
        return budget.run([sys.executable, '-c', code], cwd=self.base, **kwargs)

    def worker(self, body, parent='time.sleep(30)'):
        return ('import subprocess,sys,time\nfrom pathlib import Path\n'
                'p=subprocess.Popen([sys.executable,"-c",'+repr(body)+'])\n'
                'Path("worker.pid").write_text(str(p.pid))\n'+parent)

    def test_success_and_nonzero_capture_both_streams(self):
        result = self.run_script('import sys,time;print("ok");print("error",file=sys.stderr);time.sleep(.1)')
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['stdout'], 'ok\n')
        self.assertEqual(result['stderr'], 'error\n')
        self.assertGreater(result['peak_sampled_group_rss_bytes'], 0)
        self.assertEqual(self.run_script('raise SystemExit(7)')['exit_code'], 7)

    def test_timeout_kills_real_worker(self):
        result = self.run_script(self.worker('import time;time.sleep(30)'), timeout=.4)
        self.assertEqual(result['status'], 'timeout')
        self.assertTrue(stopped(int((self.base/'worker.pid').read_text())))

    def test_worker_memory_counts_toward_group_budget(self):
        result = self.run_script(self.worker('import time;x=bytearray(80*1024**2);time.sleep(30)'),
                                 max_rss_bytes=48*1024**2, timeout=5)
        self.assertEqual(result['status'], 'rss-budget-exceeded')
        self.assertGreater(result['peak_sampled_group_rss_bytes'], 48*1024**2)
        self.assertTrue(stopped(int((self.base/'worker.pid').read_text())))

    def test_output_flood_cannot_grow_capture(self):
        result = self.run_script('import os\nwhile True:os.write(1,b"x"*65536)', max_output_bytes=1024)
        self.assertEqual(result['status'], 'output-budget-exceeded')
        self.assertEqual(result['captured_output_bytes'], 1024)
        self.assertEqual(len(result['stdout'].encode()), 1024)

    def test_success_leader_cleans_worker_with_closed_streams(self):
        code = ('import subprocess,sys\nfrom pathlib import Path\n'
                'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"],'
                'stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n'
                'Path("worker.pid").write_text(str(p.pid))')
        self.assertEqual(self.run_script(code)['status'], 'passed')
        self.assertTrue(stopped(int((self.base/'worker.pid').read_text())))

    def test_success_leader_cleans_worker_holding_inherited_pipes(self):
        result = self.run_script(self.worker('import time;time.sleep(30)', parent='pass'), timeout=2)
        self.assertEqual(result['status'], 'passed')
        self.assertTrue(stopped(int((self.base/'worker.pid').read_text())))

    def test_parent_sigterm_cleans_backend_and_worker(self):
        backend = self.base/'backend.py'
        backend.write_text(self.worker('import time;time.sleep(30)'))
        caller = self.base/'caller.py'
        caller.write_text('import sys\nfrom pathlib import Path\nsys.path.insert(0,'+
                          repr(str(Path(budget.__file__).parent))+')\nimport _process_budget as b\n'
                          'b.run([sys.executable,'+repr(str(backend))+'],cwd=Path('+repr(str(self.base))+'))')
        proc = subprocess.Popen([sys.executable, str(caller)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            end = time.monotonic()+5
            while not (self.base/'worker.pid').exists() and time.monotonic() < end:
                time.sleep(.02)
            self.assertTrue((self.base/'worker.pid').exists())
            proc.terminate()
            _, error = proc.communicate(timeout=5)
            self.assertIn(b'backend-interrupted', error)
            self.assertTrue(stopped(int((self.base/'worker.pid').read_text())))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)

    def test_invalid_budget_does_not_start_backend(self):
        with self.assertRaisesRegex(ValueError, 'invalid-process-budget'):
            self.run_script('from pathlib import Path;Path("unexpected").touch()', timeout=0)
        self.assertFalse((self.base/'unexpected').exists())

    def test_failed_identity_record_cleans_started_process(self):
        pids = []
        def failed(process):
            pids.append(process.pid)
            raise OSError('journal-write-failed')
        with self.assertRaisesRegex(OSError, 'journal-write-failed'):
            self.run_script('import time;time.sleep(30)', on_start=failed)
        self.assertEqual(len(pids), 1)
        self.assertTrue(stopped(pids[0]))
