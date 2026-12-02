import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import flush


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name)
        self.now = dt.datetime.now().astimezone()
        self.key = hashlib.sha256(b'capture').hexdigest()

    def append(self, key=None):
        return flush._append_daily(self.vault, '## Yapılacaklar\n- [ ] Somut işi doğrula.',
                                   'sessionend', self.now, 4, 'offline', key or self.key)

    def test_retry_after_state_loss_writes_same_capture_once(self):
        self.assertTrue(self.append())
        self.assertFalse(self.append())
        body = (self.vault/'daily'/f'{self.now:%Y-%m-%d}.md').read_text()
        self.assertEqual(body.count('Somut işi doğrula.'), 1)

    def test_distinct_concurrent_captures_both_survive(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.append, [self.key, hashlib.sha256(b'other').hexdigest()]))
        self.assertEqual(results, [True, True])
        body = (self.vault/'daily'/f'{self.now:%Y-%m-%d}.md').read_text()
        self.assertEqual(body.count('capture-key:'), 2)

    def test_failed_replace_preserves_original_and_retry_succeeds(self):
        self.append()
        path = self.vault/'daily'/f'{self.now:%Y-%m-%d}.md'
        before = path.read_bytes()
        key = hashlib.sha256(b'next').hexdigest()
        with patch('flush.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.append(key)
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(self.append(key))

    def test_new_content_not_dropped_inside_old_time_window(self):
        state = self.vault/'state'
        state.mkdir()
        flush._write_flush_state(state, 'session', 1000, 'ok', capture={'capture_key': self.key})
        self.assertTrue(flush._is_recent_duplicate(state, 'session', 1001, self.key))
        self.assertFalse(flush._is_recent_duplicate(state, 'session', 1001, 'new-key'))
        self.assertTrue(flush._is_recent_duplicate(state, 'session', 5000, self.key))

    def test_capture_provenance_and_duplicate_through_flush_once(self):
        transcript = self.vault/'session.jsonl'
        transcript.write_text(json.dumps({'role': 'user', 'content': 'Arama hızını kaynakları koruyarak iyileştir.'})+'\n')
        hook = self.vault/'hook.json'
        hook.write_text(json.dumps({'session_id': 'session', 'transcript_path': str(transcript)}))
        state = self.vault/'state'
        args = argparse.Namespace(hook_input=hook, reason='sessionend')
        summary = '## Bağlam\nSomut görev.\n## Önemli Konuşmalar\nYok.\n## Alınan Kararlar\nYok.\n## Öğrenilenler\nYok.\n## Yapılacaklar\n- [ ] Aramayı doğrula.'
        with patch.object(flush, 'VAULT_ROOT', self.vault), patch.object(flush, 'STATE_DIR', state), patch.object(flush, '_summarize_transcript', return_value=(summary, None, [], 'offline')) as model, patch.object(flush.subprocess, 'run'), patch.object(flush, 'maybe_trigger_compile'):
            self.assertEqual(flush._flush_once(args, self.now), 0)
            self.assertEqual(flush._flush_once(args, self.now+dt.timedelta(minutes=10)), 0)
        self.assertEqual(model.call_count, 1)
        receipt = json.loads(flush._session_state_path(state, 'session').read_text())
        self.assertEqual(receipt['provenance'], 'offline')
        self.assertEqual(receipt['source_session_sha256'], hashlib.sha256(b'session').hexdigest())
        self.assertEqual(len(receipt['transcript_text_sha256']), 64)
        self.assertIn(receipt['capture_key'], (self.vault/'daily'/f'{self.now:%Y-%m-%d}.md').read_text())
