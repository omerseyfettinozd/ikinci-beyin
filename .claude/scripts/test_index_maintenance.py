import os
import sys
import signal
import time
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_graph as cg
import index_maintenance as im
from _portalock import exclusive, lock_path_for


def process_stopped(pid):
    """Read once: a process may disappear between opening and reading /proc."""
    try:
        # comm can contain spaces/parentheses; state follows its final ')'.
        stat = (Path('/proc')/str(pid)/'stat').read_text()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return stat.rsplit(')', 1)[1].split()[0] == 'Z'


class IndexMaintenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base/'source'; self.root.mkdir()
        self.vault = self.base/'vault'
        self.source = self.root/'probe.py'; self.source.write_text('def save(): return 1\n')
        self.graph = {'nodes': [{'id':'save','label':'save()', 'source_file':'probe.py','source_location':'L1'}], 'edges':[]}
        self.bundle = {'metadata': {'project':'probe','root':str(self.root),'files':cg.inventory(self.root)},'graph':self.graph}
        self.path = cg.index_path('probe',self.root,self.vault)
        cg.atomic_json(self.path,self.bundle)
        self.old = self.path.read_bytes()
        self.exe = self.base/'backend'; self.exe.touch()

    def changed(self): self.source.write_text('def archive(): return 2\n')

    def extract(self, args, **kwargs):
        if args[-1] == '--version': return subprocess.CompletedProcess(args,0,'probe 1','')
        output = Path(args[-1])/'graphify-out'; output.mkdir(parents=True)
        graph = {'nodes': [{'id': 'archive','label':'archive()','source_file':'probe.py','source_location':'L1'}], 'edges': []}
        (output/'graph.json').write_text(json.dumps(graph))
        return subprocess.CompletedProcess(args,0,'','')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux process-state acceptance')
    def test_real_timeout_terminates_backend_worker_group(self):
        pidfile = self.base/'worker.pid'
        script = self.base/'worker.py'
        script.write_text('import subprocess,sys,time\nfrom pathlib import Path\n'
                          'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])\n'
                          'Path('+repr(str(pidfile))+').write_text(str(child.pid))\n'
                          'time.sleep(30)\n')
        with self.assertRaises(subprocess.TimeoutExpired):
            cg.run_backend([sys.executable, str(script)], timeout=1)
        pid = int(pidfile.read_text())
        self.assertTrue(process_stopped(pid))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux signal acceptance')
    def test_real_builder_sigterm_cleans_owned_backend_and_worker(self):
        worker_pid = self.base/'worker.pid'
        backend_pid = self.base/'backend.pid'
        backend = self.base/'backend.py'
        backend.write_text('import os,subprocess,sys,time\nfrom pathlib import Path\n'
                           'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])\n'
                           'Path('+repr(str(backend_pid))+').write_text(str(os.getpid()))\n'
                           'Path('+repr(str(worker_pid))+').write_text(str(child.pid))\n'
                           'time.sleep(30)\n')
        caller = self.base/'caller.py'
        caller.write_text('import sys\nsys.path.insert(0,'+repr(str(Path(cg.__file__).parent))+')\n'
                          'import code_graph as cg\n'
                          'cg.run_backend(['+repr(sys.executable)+','+repr(str(backend))+'],timeout=15)\n')
        process = subprocess.Popen([sys.executable,str(caller)], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE,start_new_session=True)
        try:
            deadline = time.monotonic()+5
            while not worker_pid.exists() and process.poll() is None and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertTrue(worker_pid.exists())
            process.terminate()
            _, stderr = process.communicate(timeout=5)
            self.assertIn(b'backend-interrupted', stderr)
            for pid in (int(backend_pid.read_text()),int(worker_pid.read_text())):
                self.assertTrue(process_stopped(pid))
        finally:
            if process.poll() is None:
                os.killpg(process.pid,signal.SIGKILL)
                process.communicate(timeout=5)
            if backend_pid.exists():
                try: os.killpg(int(backend_pid.read_text()),signal.SIGKILL)
                except ProcessLookupError: pass

    def test_fresh_index_does_not_run_backend(self):
        with patch('code_graph.build',side_effect=AssertionError('unnecessary build')):
            self.assertEqual(im.refresh('probe',self.root,self.vault)['status'],'fresh')

    def test_process_disappearing_during_read_is_stopped(self):
        with patch.object(Path, 'read_text', side_effect=ProcessLookupError):
            self.assertTrue(process_stopped(123))

    def test_live_process_is_not_accepted_as_stopped(self):
        with patch.object(Path, 'read_text', return_value='123 (name with spaces) S 1 2'):
            self.assertFalse(process_stopped(123))

    def test_changed_source_refreshes_once_and_new_evidence_is_fresh(self):
        self.changed()
        with patch('code_graph.run_backend',side_effect=self.extract) as backend:
            result=im.refresh('probe',self.root,self.vault,self.exe)
        self.assertEqual(result['status'],'updated')
        self.assertEqual(backend.call_count,2)
        self.assertTrue(cg.freshness(cg.load('probe',self.root,self.vault))['fresh'])
        self.assertTrue(cg.query(cg.load('probe',self.root,self.vault),'archive')['nodes'])

    def test_timeout_keeps_old_index_and_identical_failure_is_cooled_down(self):
        self.changed()
        with patch('code_graph.run_backend',side_effect=subprocess.TimeoutExpired('probe',1)):
            result=im.refresh('probe',self.root,self.vault,self.exe,timeout=1)
        self.assertEqual(result['status'],'failed')
        self.assertTrue(result['prior_index_unchanged'])
        self.assertEqual(self.path.read_bytes(),self.old)
        with patch('code_graph.build',side_effect=AssertionError('automatic retry')):
            self.assertEqual(im.refresh('probe',self.root,self.vault,self.exe)['status'],'cooldown')
        with self.assertRaisesRegex(ValueError,'stale-index'):
            cg.query(cg.load('probe',self.root,self.vault),'save')
        with patch('code_graph.run_backend',side_effect=self.extract):
            self.assertEqual(im.refresh('probe',self.root,self.vault,self.exe,retry=True)['status'],'updated')

    def test_interrupted_running_record_recovers_on_next_explicit_call(self):
        self.changed()
        cg.atomic_json(self.path.with_suffix('.refresh.json'),{'attempt_at':0,'status':'running','fingerprint':'old'})
        with patch('code_graph.run_backend',side_effect=self.extract):
            result=im.refresh('probe',self.root,self.vault,self.exe)
        self.assertEqual(result['status'],'updated')

    def test_corrupt_index_is_preserved_before_rebuild(self):
        self.path.write_text('{broken')
        with patch('code_graph.run_backend',side_effect=self.extract):
            result=im.refresh('probe',self.root,self.vault,self.exe)
        self.assertEqual(result['reason'],'invalid')
        self.assertEqual(result['status'],'updated')
        backups=list(self.path.parent.glob('*.corrupt.json'))
        self.assertEqual(len(backups),1)
        self.assertEqual(backups[0].read_text(),'{broken')

    def test_corrupt_refresh_record_not_reset(self):
        self.changed(); record=self.path.with_suffix('.refresh.json');record.write_text('{broken')
        with self.assertRaises(ValueError):im.refresh('probe',self.root,self.vault,self.exe)
        self.assertEqual(record.read_text(),'{broken')
        self.assertEqual(self.path.read_bytes(),self.old)

    def test_file_and_byte_budgets_preserve_last_good(self):
        self.changed();(self.root/'extra.py').write_text('def extra(): pass')
        with patch('code_graph.run_backend',side_effect=AssertionError('budget should reject before backend')):
            result=im.refresh('probe',self.root,self.vault,self.exe,max_files=1)
        self.assertIn('file-budget',result['error'])
        self.assertEqual(self.path.read_bytes(),self.old)
        with patch('code_graph.run_backend',side_effect=AssertionError('budget should reject before backend')):
            result=im.refresh('probe',self.root,self.vault,self.exe,max_bytes=1,retry=True)
        self.assertIn('byte-budget',result['error'])
        self.assertEqual(self.path.read_bytes(),self.old)

    def test_busy_checkout_does_not_block_another_checkout(self):
        self.changed()
        with lock_path_for(self.path).open('a+') as handle,exclusive(handle):
            self.assertEqual(im.refresh('probe',self.root,self.vault,self.exe)['status'],'busy')
            other=self.base/'other';other.mkdir();(other/'probe.py').write_text('def archive(): pass')
            with patch('code_graph.run_backend',side_effect=self.extract):
                self.assertEqual(im.refresh('probe',other,self.vault,self.exe)['status'],'updated')
        self.assertEqual(self.path.read_bytes(),self.old)

    def test_refresh_lock_returns_busy_without_backend(self):
        with self.path.with_suffix('.refresh.lock').open('a+') as handle,exclusive(handle), \
                patch('code_graph.build',side_effect=AssertionError('concurrent backend')):
            self.assertEqual(im.refresh('probe',self.root,self.vault,self.exe)['status'],'busy')

    def test_deleted_and_moved_sources_are_reported_before_failed_build(self):
        self.source.rename(self.root/'moved.py')
        with patch('code_graph.build',side_effect=ValueError('probe failure')):
            result=im.refresh('probe',self.root,self.vault,self.exe)
        self.assertEqual(result['freshness']['deleted'],['probe.py'])
        self.assertEqual(result['freshness']['added'],['moved.py'])
        self.assertEqual(self.path.read_bytes(),self.old)


if __name__=='__main__': unittest.main()
