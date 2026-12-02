import datetime as dt
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import system_verify as sv
from _verification import acceptance, source_digest


class VerificationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.source=self.root/'.claude/scripts/probe.py'
        self.source.parent.mkdir(parents=True);self.source.write_text('def probe(): return 1\n')

    def run_receipt(self, summary, code=0):
        with patch('system_verify.cg.run_backend',return_value=subprocess.CompletedProcess([],code,'',summary)):
            return sv.verify(self.root)

    def test_receipt_invalidated_by_source_change_even_same_mtime(self):
        self.run_receipt('Ran 2 tests in 0.1s\n\nOK\n')
        self.assertEqual(acceptance(self.root)['status'],'passed')
        import os
        stat=self.source.stat();self.source.write_text('def probe(): return 2\n')
        os.utime(self.source,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.assertEqual(acceptance(self.root)['status'],'stale')

    def test_failed_run_replaces_previous_green(self):
        self.run_receipt('Ran 2 tests in 0.1s\n\nOK\n')
        self.run_receipt('Ran 2 tests in 0.1s\n\nFAILED (errors=1)\n',1)
        self.assertEqual(acceptance(self.root)['status'],'failed')

    def test_skips_are_partial_not_full_platform_acceptance(self):
        self.run_receipt('Ran 2 tests in 0.1s\n\nOK (skipped=1)\n')
        self.assertEqual(acceptance(self.root)['status'],'partial')

    def test_timeout_replaces_green_and_is_failed(self):
        self.run_receipt('Ran 2 tests in 0.1s\n\nOK\n')
        with patch('system_verify.cg.run_backend',side_effect=subprocess.TimeoutExpired('probe',1)):
            data=sv.verify(self.root)
        self.assertTrue(data['timed_out']);self.assertEqual(acceptance(self.root)['status'],'failed')

    def test_checkout_receipt_cannot_be_reused_elsewhere(self):
        data=self.run_receipt('Ran 2 tests in 0.1s\n\nOK\n')
        data['vault']='/foreign/checkout'
        (self.root/'.claude/scripts/.state/test-acceptance.json').write_text(json.dumps(data))
        self.assertEqual(acceptance(self.root)['status'],'unknown')

    def test_source_change_during_run_cannot_publish_green(self):
        def changed(*a,**k):
            self.source.write_text('changed')
            return subprocess.CompletedProcess([],0,'','Ran 2 tests in 0.1s\n\nOK\n')
        with patch('system_verify.cg.run_backend',side_effect=changed):data=sv.verify(self.root)
        self.assertTrue(data['source_changed']);self.assertNotEqual(data['exit_code'],0)

    def test_missing_receipt_is_unknown(self):
        self.assertEqual(acceptance(self.root)['status'],'unknown')


if __name__=='__main__':unittest.main()
