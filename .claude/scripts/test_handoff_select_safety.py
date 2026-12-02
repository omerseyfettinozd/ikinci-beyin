"""Adversarial handoff selection uses only an isolated vault and real records."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import handoff_select as hs
import project_registry as pr
import task_records as tr


class HandoffSafetyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.vault = self.base / 'vault'
        self.root = self.base / 'checkout'
        (self.vault / '.claude/config').mkdir(parents=True)
        self.root.mkdir()
        (self.vault / '.claude/config/hybrid-projects.json').write_text(json.dumps({
            'version': 1, 'projects': {'probe': {'aliases': [], 'note_paths': []}}}))
        pr.register('probe', self.root, vault=self.vault)
        self.source = self.root / 'source.py'
        self.source.write_text('def save(): return 1\n')
        arguments = dict(project='probe', root=str(self.root), task_id='result-1',
                         actor='test', summary='attributed observation',
                         source_files=[dict(file='source.py', sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())])
        result = tr.record('record_result', arguments, self.vault)
        handoff = tr.record('handoff', dict(arguments, task_id='handoff-1', result_id='result-1', next_action='inspect'), self.vault)
        self.result = self.vault / result['record_path']
        self.handoff = self.vault / handoff['record_path']

    def change(self, path, **changes):
        data = json.loads(path.read_text())
        data.update(changes)
        fields = ['task_id', 'actor', 'summary', 'kind', 'project', 'checkout', 'source_files']
        if data['kind'] == 'handoff':
            fields += ['next_action', 'result_id']
        data['input_sha256'] = hashlib.sha256(json.dumps(
            {key: data[key] for key in fields}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path.write_text(json.dumps(data))
        self.assertTrue(tr.valid_record(data), 'fixture must pass the generic record-integrity check')

    def assert_rejected_without_writes(self):
        before = {path.relative_to(self.vault): path.read_bytes()
                  for path in self.vault.rglob('*') if path.is_file() and not path.is_symlink()}
        selected = hs.select('probe', self.vault, self.root)
        self.assertNotIn('record', selected)
        self.assertIn(self.handoff.name, selected['rejected'])
        after = {path.relative_to(self.vault): path.read_bytes()
                 for path in self.vault.rglob('*') if path.is_file() and not path.is_symlink()}
        self.assertEqual(before, after, 'selection must not preserve corrupt copies or rewrite originals')

    def test_valid_record_remains_attributed_and_changed_source_is_historical(self):
        selected = hs.select('probe', self.vault, self.root)
        self.assertEqual(selected['status'], 'source-bound-record')
        self.assertFalse(selected['claim_verified'])
        self.assertFalse(selected['record']['task_auto_closed'])
        self.source.write_text('def save(): return 2\n')
        selected = hs.select('probe', self.vault, self.root)
        self.assertEqual(selected['status'], 'historical-source-mismatch')
        self.assertFalse(selected['claim_verified'])

    def test_integrity_valid_wrong_main_kind_and_filename_identity_are_rejected(self):
        original = self.handoff.read_bytes()
        for changes in (dict(kind='result'), dict(task_id='another-task'), dict(result_id='../outside')):
            with self.subTest(changes=changes):
                self.handoff.write_bytes(original)
                self.change(self.handoff, **changes)
                self.assert_rejected_without_writes()

    def test_reference_kind_id_project_and_checkout_are_checked(self):
        original = self.result.read_bytes()
        for changes in (dict(kind='handoff', next_action='inspect', result_id='result-1'),
                        dict(task_id='wrong-result'), dict(project='foreign'), dict(checkout=str(self.base))):
            with self.subTest(changes=changes):
                self.result.write_bytes(original)
                self.change(self.result, **changes)
                self.assert_rejected_without_writes()

    def test_main_and_reference_malformed_oversized_and_symlink_records_are_rejected(self):
        for path in (self.handoff, self.result):
            original = path.read_bytes()
            for content in (b'{broken json', b' ' * (tr.MAX_BYTES + 1)):
                with self.subTest(path=path.name, content=len(content)):
                    path.write_bytes(content)
                    self.assert_rejected_without_writes()
            path.write_bytes(original)
            outside = self.base / ('outside-' + path.name)
            outside.write_bytes(original)
            path.unlink()
            path.symlink_to(outside)
            self.assert_rejected_without_writes()
            self.assertEqual(outside.read_bytes(), original)
            path.unlink()
            path.write_bytes(original)

    def test_main_and_reference_date_bounds_are_checked(self):
        for path in (self.handoff, self.result):
            original = path.read_bytes()
            for stamp in (dt.datetime.now().isoformat(),
                          (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat()):
                with self.subTest(path=path.name, stamp=stamp):
                    path.write_bytes(original)
                    self.change(path, generated=stamp)
                    self.assert_rejected_without_writes()
            path.write_bytes(original)
        # Both stamps are in the past, but the result must precede its handoff.
        self.change(self.handoff, generated=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).isoformat())
        self.change(self.result, generated=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat())
        self.assert_rejected_without_writes()

    def test_wrong_checkout_directory_and_symlinked_parent_are_rejected(self):
        original_directory = self.handoff.parent
        wrong = original_directory.with_name('wrong-checkout')
        original_directory.rename(wrong)
        selected = hs.select('probe', self.vault, self.root)
        self.assertNotIn('record', selected)
        self.assertIn(self.handoff.name, selected['rejected'])
        wrong.rename(original_directory)
        outside = self.base / 'outside-records'
        original_directory.rename(outside)
        original_directory.symlink_to(outside, target_is_directory=True)
        self.assert_rejected_without_writes()


if __name__ == '__main__':
    unittest.main()
