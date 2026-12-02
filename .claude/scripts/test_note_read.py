import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import note_read as nr
import memory_mcp as mm
import project_registry as pr


class NoteReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name) / 'vault'
        (self.vault / '.claude/config').mkdir(parents=True)
        (self.vault / 'notes').mkdir()
        self.root = Path(tmp.name) / 'code'
        self.root.mkdir()
        (self.vault / '.claude/config/hybrid-projects.json').write_text(json.dumps({
            'version': 1, 'projects': {'probe': {'aliases': [], 'note_paths': ['notes/*']}}}))
        pr.register('probe', self.root, vault=self.vault)
        self.path = self.vault / 'notes/kanit.md'
        self.path.write_text('---\nproject: probe\n---\n# Evidence\n\nKamera WebRTC kullanır.\n')

    def read(self, **kwargs):
        args = dict(project='probe', path='notes/kanit.md',
                    sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(), vault=self.vault)
        args.update(kwargs)
        return nr.read(**args)

    def test_actual_bytes_scope_and_provenance_not_claim_verification(self):
        result = self.read()
        self.assertEqual(result['text'], self.path.read_text())
        self.assertFalse(result['claim_verified'])
        self.assertFalse(result['truncated'])
        self.assertIsNone(result['next_line'])
        self.assertEqual(result['scope_reason'], 'explicit-project-field')

    def test_same_mtime_content_edit_rejects_pinned_hash(self):
        old = self.path.stat(); sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.path.write_text(self.path.read_text().replace('WebRTC', 'secret'))
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, 'stale-note-sha256'):
            self.read(sha256=sha)

    def test_foreign_declared_project_overrides_explicit_path(self):
        self.path.write_text('---\nproject: foreign\n---\nprivate content')
        with self.assertRaisesRegex(ValueError, 'outside-active-project-scope'):
            self.read()

    def test_archived_note_not_an_active_source(self):
        self.path.write_text('---\nproject: probe\nstatus: archived\n---\nhistory')
        with self.assertRaisesRegex(ValueError, 'outside-active-project-scope'):
            self.read()

    def test_superseded_note_points_at_successor_without_serving_old_bytes(self):
        self.path.write_text('---\nproject: probe\nstatus: superseded\nsuperseded_by: notes/yeni.md\n---\nold')
        with self.assertRaisesRegex(ValueError, r'^note-superseded-historical:notes/yeni\.md$'):
            self.read()
        self.path.write_text('---\nproject: probe\nstatus: active\nsuperseded_by: notes/yeni.md\n---\nold')
        with self.assertRaisesRegex(ValueError, r'^note-superseded-historical:notes/yeni\.md$'):
            self.read()

    def test_leaf_and_parent_symlinks_refused(self):
        original = self.path.read_bytes()
        self.path.unlink(); self.path.symlink_to(self.root / 'secret.md')
        (self.root / 'secret.md').write_bytes(original)
        with self.assertRaises((ValueError, OSError)):
            self.read()
        self.path.unlink(); (self.vault/'notes').rmdir()
        (self.vault/'notes').symlink_to(self.root, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            self.read(path='notes/secret.md', sha256=hashlib.sha256(original).hexdigest())

    def test_path_budget_and_boolean_options_refused(self):
        for path in ['../secret.md', '/secret.md', 'C:/secret.md', 'notes\\kanit.md', 'notes/x.json']:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.read(path=path)
        for args in [{'max_chars':16001}, {'max_lines':201}, {'start_line':0},
                     {'start_column':-1}, {'max_lines':True}, {'sha256':'0'*63}]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.read(**args)

    def test_long_unicode_line_continuation_reconstructs_without_loss(self):
        body='---\nproject: probe\n---\n'+'章ß🙂'*700+'\r\nlast line'
        self.path.write_bytes(body.encode())
        pieces=[];line=1;column=0
        for _ in range(20):
            result=self.read(start_line=line,start_column=column,max_chars=256,max_lines=2)
            self.assertLessEqual(len(result['text']),256)
            pieces.append(result['text'])
            if not result['truncated']:break
            line,column=result['next_line'],result['next_column']
        self.assertFalse(result['truncated'])
        self.assertEqual(''.join(pieces),body)

    def test_unregistered_and_ambiguous_checkout_rejected(self):
        other=self.root.parent/'other';other.mkdir()
        with self.assertRaisesRegex(ValueError, 'registered-checkout-required'):
            self.read(root=other)
        pr.register('probe',other,vault=self.vault)
        with self.assertRaisesRegex(ValueError, 'registered-checkout-required'):
            self.read()
        self.assertIn('WebRTC',self.read(root=self.root)['text'])

    def test_read_cap_before_publication_and_non_regular_file_refused(self):
        self.path.write_bytes(b'x'*(nr.MAX_BYTES+1))
        with self.assertRaisesRegex(ValueError, 'over-read-budget'):
            self.read()
        if hasattr(os,'mkfifo'):
            self.path.unlink();os.mkfifo(self.path)
            with self.assertRaisesRegex(ValueError, 'not-regular'):
                nr.read('probe','notes/kanit.md','0'*64,vault=self.vault)

    def test_source_changes_after_bytes_read_are_not_published(self):
        original = nr.os.fstat
        calls = 0
        def inspect(fd):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.path.write_text('---\nproject: probe\n---\nchanged during read')
            return original(fd)
        with patch.object(nr.os, 'fstat', side_effect=inspect):
            with self.assertRaisesRegex(ValueError, 'note-changed-during-read'):
                self.read()

    def test_mcp_context_expansion_is_same_read_core_no_search_or_graph(self):
        sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        args={'project':'probe','query':'open returned evidence','note_path':'notes/kanit.md','note_sha256':sha}
        with patch.object(mm.ac,'run',side_effect=AssertionError('search forbidden')):
            result=mm.call('context',args,self.vault)
        self.assertEqual(result['note'],self.read())
        self.assertEqual(result['mode'],'note-window')
        for extra in [{'symbol':'save'},{'mode':'hybrid'},{'max_chars':True},{'limit':5}]:
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                mm.call('context',dict(args,**extra),self.vault)
        with self.assertRaisesRegex(ValueError,'note-path-and-sha256-required'):
            mm.call('context',{'project':'probe','query':'x','start_line':1},self.vault)
