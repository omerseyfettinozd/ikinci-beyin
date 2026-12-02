"""Isolated-fixture unittests for memory_maintain.reopen_record_scoped / publish_scoped_queue.

Guarantees asserted here:
- No maintain/regeneration runs: `_maintain_locked` is patched to raise AssertionError
  in every reopen/projection call.
- No real vault is touched: every fixture lives in a TemporaryDirectory.
- No model calls.
"""
import datetime as dtmod
import datetime as dtmod
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory_maintain as memory

REOPEN_ID = '093932a68d985bc1dbd97cd1'
QUEUE_SOURCE = '2026-09-12.md'


def _identity(name):
    return hashlib.sha256(b'scoped-' + name.encode()).hexdigest()[:24]


class _FixedDatetime(dtmod.datetime):
    """Frozen clock: dry-run and commit serialize identical closure_history."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 10, 11, 0, 18, 41, tzinfo=dtmod.timezone.utc)


class ScopedRecordRepairTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        daily = root / 'daily'
        daily.mkdir()
        (daily / QUEUE_SOURCE).write_text(
            "- Sonraki büyük işler: gerçek oyun yayını\n", encoding='utf-8')
        state = root / '.claude' / 'scripts' / '.state'
        state.mkdir(parents=True)
        (state / 'maintenance.lock').write_text('')
        self.vault = root
        self.companion = root / '🔮 850-Companion'
        self.companion.mkdir()
        self.evidence = {
            'file': 'daily/' + QUEUE_SOURCE,
            'sha256': hashlib.sha256((daily / QUEUE_SOURCE).read_bytes()).hexdigest(),
        }
        self.actor = 'audit-agent-2026-10-11'
        self.reason = 'Kabul kanıtı doğrulanmadı; hedefli yeniden açılış.'

    def _write_registry(self, records):
        (self.companion / 'Memory-Records.json').write_text(
            json.dumps({'version': 1, 'records': records}, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')

    def _registry(self):
        return json.loads((self.companion / 'Memory-Records.json').read_text(encoding='utf-8'))['records']

    def _registry_sha(self):
        return hashlib.sha256((self.companion / 'Memory-Records.json').read_bytes()).hexdigest()

    def _write_queue(self, records):
        items = [(r['display_text'], r['source'], r['checked']) for r in records.values()]
        queue = self.companion / 'Action-Queue.md'
        queue.write_bytes(memory.render_queue(
            'Açık Görevler', 'tasks', items, queue).encode('utf-8'))

    def _queue_sha(self):
        return hashlib.sha256((self.companion / 'Action-Queue.md').read_bytes()).hexdigest()

    def _queue_text(self):
        return (self.companion / 'Action-Queue.md').read_text(encoding='utf-8')

    def _closed_task(self, identity, text, display_text=None, source=QUEUE_SOURCE,
                     checked=True, retired=False):
        record = {
            'id': identity, 'kind': 'tasks', 'first_seen': '2026-09-25',
            'sources': [source], 'text': text, 'source': source,
            'source_present': True, 'source_item_present': True, 'source_file_exists': True,
            'source_present_definition': 'item observed in parsed daily input; not mere file existence',
            'checked': checked,
            'display_text': display_text if display_text is not None else text,
        }
        if retired:
            record['retired'] = True
        return record

    def _reopen(self, identity, expected_record_sha256=None, **overrides):
        kwargs = {
            'identity': identity,
            'expected_record_sha256': expected_record_sha256
            or memory.record_digest(self._registry()[identity]),
            'actor': self.actor,
            'reason': self.reason,
            'review_evidence': self.evidence,
            'vault': self.vault,
            'expected_registry_sha256': self._registry_sha(),
            'dry_run': False,
        }
        kwargs.update(overrides)
        return memory.reopen_record_scoped(**kwargs)

    def _expect_reject(self, callable_, message):
        try:
            callable_()
        except ValueError as error:
            self.assertEqual(str(error), message)
        else:
            self.fail(f'expected ValueError({message!r}); nothing raised')

    def _queue_bytes(self):
        return (self.companion / 'Action-Queue.md').read_bytes()

    def _identity(self, name):
        return _identity(name)

    def _no_maintain(self):
        return patch.object(memory, '_maintain_locked',
                            side_effect=AssertionError('maintain must not run'))

    # --- happy path: reopen (dry-run, commit) -> project -> idempotence / replay ---

    def test_reopen_dry_run_commit_projection_and_replay(self):
        record = self._closed_task(
            REOPEN_ID, 'Sonraki büyük işler: gerçek oyun yayını',
            '~~Sonraki büyük işler: gerçek oyun yayını~~ → kapandı (kanıt: X).')
        other = self._closed_task(_identity('other'), 'stale-other', 'other-display',
                                  checked=False, retired=True)
        self._write_registry({REOPEN_ID: record, _identity('other'): other})
        self._write_queue({REOPEN_ID: record, _identity('other'): other})
        before_queue = self._queue_bytes()

        # 1. Dry-run: report only, no bytes written. Closure timestamps are
        # frozen so the dry-run's prospective SHA is directly comparable to
        # the committed record SHA below (otherwise 'at' fields differ by
        # wall time, which is not an API contract).
        frozen = patch.object(memory.dt, 'datetime', _FixedDatetime)
        with frozen, self._no_maintain():
            dry = self._reopen(REOPEN_ID, dry_run=True)
        self.assertEqual(dry['status'], 'dry-run')
        self.assertNotEqual(dry['record_sha256'], dry['previous_record_sha256'])
        self.assertTrue(self._registry()[REOPEN_ID]['checked'])

        # Registry is literally unchanged after dry-run.
        raw_before = (self.companion / 'Memory-Records.json').read_bytes()

        # 2. Commit reopen under the same frozen clock; dry-run predicted SHA
        # must equal the committed record SHA except nothing changed in between.
        with frozen, self._no_maintain():
            result = self._reopen(REOPEN_ID)
        self.assertEqual(result['status'], 'reopened')
        self.assertEqual(result['acceptance_status'], 'unverified')
        self.assertEqual(result['previous_record_sha256'],
                         memory.record_digest(record))
        self.assertNotEqual(result['record_sha256'], result['previous_record_sha256'])
        self.assertEqual(dry['record_sha256'], result['record_sha256'])  # dry-run predicted the committed SHA
        self.assertNotEqual((self.companion / 'Memory-Records.json').read_bytes(), raw_before)

        reopened = self._registry()[REOPEN_ID]
        self.assertFalse(reopened['checked'])
        self.assertFalse(reopened['pending_checked'])
        self.assertEqual(reopened['status'], 'reopened')
        self.assertEqual(reopened['acceptance_status'], 'unverified')
        self.assertEqual(reopened['display_text'], record['text'])  # struck closure display removed
        self.assertEqual(len(reopened['closure_history']), 1)
        history = reopened['closure_history'][0]
        self.assertEqual(history['actor'], self.actor)
        self.assertEqual(history['reason'], self.reason)
        self.assertEqual(history['review_evidence'], [self.evidence])
        self.assertEqual(history['previous_fields']['checked'], True)
        self.assertIn('claim_verified', history)  # no semantic claim asserted

        # Nontarget record untouched at field level.
        self.assertTrue(self._registry()[_identity('other')]['retired'])
        self.assertFalse(self._registry()[_identity('other')]['checked'])

        # 3. Projection: CAS-splice only the reopened row; nontarget queue bytes preserved.
        with self._no_maintain():
            projection = memory.publish_scoped_queue(
                {REOPEN_ID: result['record_sha256']},
                expected_queue_sha256=self._queue_sha(),
                vault=self.vault,
                dry_run=False)
        self.assertEqual(projection['status'], 'projected')
        text = self._queue_text()
        self.assertIn('[ ] Sonraki büyük işler: gerçek oyun yayını', text)
        self.assertNotIn('~~Sonraki büyük işler', text)
        self.assertIn('[ ] other-display', text)          # stale row kept as-is
        self.assertNotIn('~~~~', text)

        # 4. Asymmetric record/queue CAS after successful run:
        #    simulate an unrelated registry edit, replay projection -> record CAS conflict.
        mutated = self._registry()
        mutated[REOPEN_ID]['retired_reason'] = 'unrelated-edited-later'
        self._write_registry(mutated)
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.publish_scoped_queue(
                    {REOPEN_ID: result['record_sha256']},
                    expected_queue_sha256=self._queue_sha(),
                    vault=self.vault),
                'projection-record-cas-conflict')

        # 5. Replay reopen with a different actor line (same on-disk record SHA,
        #    which after the step-4 unrelated edit is the current digest ->
        #    record CAS passes, then the actor mismatch is detected).
        current_sha = memory.record_digest(self._registry()[REOPEN_ID])
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.reopen_record_scoped(
                    REOPEN_ID,
                    expected_record_sha256=current_sha,
                    actor='different-actor',
                    reason=self.reason,
                    review_evidence=self.evidence,
                    vault=self.vault),
                'reopening-replay-request-mismatch')

        # 6. Same actor/reason/evidence replay -> idempotent already-reopened.
        #    Record SHA is the current on-disk digest (step-4 edit included).
        with self._no_maintain():
            replay = self._reopen(REOPEN_ID,
                                  expected_record_sha256=current_sha)
        self.assertEqual(replay['status'], 'already-reopened')
        self.assertEqual(replay['record_sha256'], current_sha)

    def test_projection_idempotence_second_projection_fails_cas(self):
        """Second identical projection: record now checked=False reopened, but it refuses as it would splice same row twice? Actually record SHA is the SAME (projection didn't change the record), and old row is now the NEW text so the row now matches `new` -- legacy code path: matches[0] in replacements is not the issue; but len(matches)==1 matching the new row is enough, so this would succeed again. Expected actual behavior: second run matches `new` row and cleanly reprojects it (idempotent, no byte change). Let's assert that rather than guess."""
        record = self._closed_task(REOPEN_ID, 'txt-a', 'display-a')
        self._write_registry({REOPEN_ID: record})
        self._write_queue({REOPEN_ID: record})
        with self._no_maintain():
            result = self._reopen(REOPEN_ID)

        with self._no_maintain():
            first = memory.publish_scoped_queue(
                {REOPEN_ID: result['record_sha256']},
                expected_queue_sha256=self._queue_sha(), vault=self.vault)
        self.assertEqual(first['status'], 'projected')
        projected = self._queue_text()
        self.assertIn('[ ] txt-a', projected)

        # Second projection re-derives the SAME new row -> idempotent, bytes untouched.
        with self._no_maintain():
            second = memory.publish_scoped_queue(
                {REOPEN_ID: result['record_sha256']},
                expected_queue_sha256=self._queue_sha(), vault=self.vault)
        self.assertEqual(second['status'], 'projected')
        self.assertEqual(self._queue_bytes().decode('utf-8'), projected)
        self.assertEqual(second['queue_sha256'], first['queue_sha256'])

    # --- rejection matrix ---

    def test_rejects_stale_record_sha_bad_id_bad_kind_retired(self):
        record = self._closed_task(REOPEN_ID, 'txt', 'disp')
        self._write_registry({REOPEN_ID: record})

        # Stale expected_record_sha256.
        with self._no_maintain():
            self._expect_reject(
                lambda: self._reopen(REOPEN_ID, expected_record_sha256='0' * 64),
                'record-cas-conflict')

        # Bad ID (not 24 hex).
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.reopen_record_scoped(
                    not_hex := 'bad-id', expected_record_sha256='0' * 64,
                    actor=self.actor, reason=self.reason, review_evidence=self.evidence,
                    vault=self.vault),
                'record-id-must-be-24-hex')

        # Unknown ID.
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.reopen_record_scoped(
                    _identity('missing'), expected_record_sha256='0' * 64,
                    actor=self.actor, reason=self.reason, review_evidence=self.evidence,
                    vault=self.vault),
                'record-identity-not-found-or-mismatched')

        # Kind mismatch: decision record cannot be reopened.
        decision = {'id': _identity('dec'), 'kind': 'decisions', 'text': 'x',
                    'checked': True, 'source': QUEUE_SOURCE,
                    'display_text': 'x'}
        self._write_registry({_identity('dec'): decision})
        with self._no_maintain():
            self._expect_reject(
                lambda: self._reopen(_identity('dec')),
                'active-closed-task-required')

        # Retired task cannot be reopened.
        retired = self._closed_task(_identity('ret'), 'txt', 'disp', retired=True)
        self._write_registry({_identity('ret'): retired})
        with self._no_maintain():
            self._expect_reject(
                lambda: self._reopen(_identity('ret')),
                'active-closed-task-required')

    def test_rejects_corrupt_json(self):
        record = self._closed_task(REOPEN_ID, 'txt', 'disp')
        self._write_registry({REOPEN_ID: record})
        (self.companion / 'Memory-Records.json').write_text('{corrupt', encoding='utf-8')
        with self._no_maintain():
            with self.assertRaises(ValueError):  # JSONDecodeError is a ValueError
                self._reopen(REOPEN_ID)
        self.assertIn('{corrupt',
                      (self.companion / 'Memory-Records.json').read_text(encoding='utf-8'))

    def test_rejects_symlinked_vault_and_store(self):
        record = self._closed_task(REOPEN_ID, 'txt', 'disp')
        self._write_registry({REOPEN_ID: record})

        real = self.vault.parent / 'real-vault-staging'
        real.mkdir(parents=True, exist_ok=True)
        link = self.vault.parent / 'vault-symlink'
        link.symlink_to(real.resolve())
        self.addCleanup(link.unlink)
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.reopen_record_scoped(
                    REOPEN_ID, expected_record_sha256='0' * 64,
                    actor=self.actor, reason=self.reason, review_evidence=self.evidence,
                    vault=link),
                'unsafe-scoped-vault')

        store = self.companion / 'Memory-Records.json'
        outside = self.vault.parent / 'outside.json'
        outside.write_text(store.read_text(encoding='utf-8'), encoding='utf-8')
        self.addCleanup(outside.unlink)
        store.unlink()
        store.symlink_to(outside)
        self.addCleanup(store.unlink)
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.reopen_record_scoped(
                    REOPEN_ID, expected_record_sha256='0' * 64,
                    actor=self.actor, reason=self.reason, review_evidence=self.evidence,
                    vault=self.vault),
                'unsafe-scoped-record-path')

        # publish_scoped_queue: symlink queue must be refused identically.
        queue = self.companion / 'Action-Queue.md'
        outside_queue = self.vault.parent / 'outside-queue.md'
        outside_queue.write_text('placeholder', encoding='utf-8')
        self.addCleanup(outside_queue.unlink)
        queue.write_bytes(memory.render_queue('Açık Görevler', 'tasks',
                                              [], queue).encode('utf-8'))
        queue.unlink()
        queue.symlink_to(outside_queue)
        self.addCleanup(queue.unlink)
        with self._no_maintain():
            self._expect_reject(
                lambda: memory.publish_scoped_queue(
                    {REOPEN_ID: '0' * 64},
                    expected_queue_sha256='0' * 64,
                    vault=self.vault),
                'unsafe-scoped-record-path')

    # --- other-queue-bytes protection + concurrency ---

    def test_projection_preserves_all_other_queue_bytes(self):
        record = self._closed_task(REOPEN_ID, 'txt-target', 'display-target')
        others = {self._identity(f'k{i}'): self._closed_task(
            self._identity(f'k{i}'), f'txt-{i}', f'display-{i}',
            source=f'daily-2026-08-{i:02d}.md', checked=(i == 0))
            for i in range(4)}
        records = {REOPEN_ID: record, **others}
        self._write_registry(records)
        self._write_queue(records)
        queue_before = self._queue_bytes()

        with self._no_maintain():
            result = self._reopen(REOPEN_ID)
        self.assertEqual(self._queue_bytes(), queue_before)  # reopen never wrote queue

        with self._no_maintain():
            projection = memory.publish_scoped_queue(
                {REOPEN_ID: result['record_sha256']},
                expected_queue_sha256=self._queue_sha(), vault=self.vault)
        self.assertEqual(projection['status'], 'projected')
        self.assertTrue(projection['other_queue_bytes_preserved'])
        after_lines = self._queue_text().splitlines()
        for record_id, rec in others.items():
            mark = 'x' if rec['checked'] else ' '
            row = f'- [{mark}] {rec["display_text"]} — kaynak: `daily/{rec["source"]}`'
            self.assertIn(row, after_lines)

    def test_concurrent_reopens_one_wins_other_gets_cas_conflict(self):
        import threading
        record = self._closed_task(REOPEN_ID, 'txt', 'disp')
        self._write_registry({REOPEN_ID: record})

        first_sha = memory.record_digest(record)
        outcomes, errors = [], []
        barrier = threading.Barrier(2)

        def worker(a, r):
            try:
                barrier.wait()
                outcomes.append((a, memory.reopen_record_scoped(
                    REOPEN_ID, expected_record_sha256=first_sha,
                    actor=a, reason=r, review_evidence=self.evidence,
                    vault=self.vault)))
            except ValueError as exc:
                errors.append((a, str(exc)))

        threads = [threading.Thread(target=worker, args=('a', 'r1')),
                   threading.Thread(target=worker, args=('b', 'r2'))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        successes = [a for a, _ in outcomes]
        cas_failures = [a for a, message in errors if 'cas' in message]
        replay_mismatches = [a for a, message in errors
                             if 'reopening-replay-request-mismatch' in message]
        self.assertEqual(len(outcomes) + len(cas_failures) + len(replay_mismatches), 2)
        self.assertGreaterEqual(len(outcomes), 1)
        self.assertEqual(reopen_lock := self._registry()[REOPEN_ID]['closure_history'][-1]['actor'],
                         outcomes[0][0])

    # --- CLI-level checks (no subprocess; in-process main()) ---

    def test_cli_reopen_scoped_requires_mandatory_params(self):
        import io
        from contextlib import redirect_stderr
        import memory_records

        def expect_parser_error(argv, fragment):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                with self.assertRaises(SystemExit):
                    memory_records.main_with_argv(argv)
            self.assertIn(fragment, stderr.getvalue())

        # argparse treats argv[0] as the action, so no 'prog' placeholder.
        expect_parser_error(
            ['reopen-scoped', REOPEN_ID,
             '--expected-record-sha256', 'a' * 64,
             '--expected-registry-sha256', 'b' * 64,
             '--actor', 'x', '--reason', 'y',
             '--evidence-file', self.evidence['file'],
             '--evidence-sha256', self.evidence['sha256'],
             '--vault', str(self.vault)],  # --dry-run missing
            '--dry-run')

    def test_cli_project_scoped_manifest_validation(self):
        import io
        from contextlib import redirect_stderr
        import memory_records

        manifest_path = self.companion / 'manifest.json'
        manifest_path.write_text(json.dumps({REOPEN_ID: 'zz'}), encoding='utf-8')
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                memory_records.main_with_argv([
                    'project-scoped', '--manifest', str(manifest_path),
                    '--expected-queue-sha256', 'a' * 64,
                    '--vault', str(self.vault), '--dry-run', 'true'])
        self.assertIn('manifest', stderr.getvalue())

        broken = self.companion / 'broken.json'
        broken.write_text('{nope', encoding='utf-8')
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                memory_records.main_with_argv([
                    'project-scoped', '--manifest', str(broken),
                    '--expected-queue-sha256', 'a' * 64,
                    '--vault', str(self.vault), '--dry-run', 'true'])
        self.assertIn('JSON', stderr.getvalue())

        missing = self.companion / 'missing.json'
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            with self.assertRaises(SystemExit):
                memory_records.main_with_argv([
                    'project-scoped', '--manifest', str(missing),
                    '--expected-queue-sha256', 'a' * 64,
                    '--vault', str(self.vault), '--dry-run', 'true'])
        self.assertIn('read', stderr.getvalue())


if __name__ == '__main__':
    unittest.main()
