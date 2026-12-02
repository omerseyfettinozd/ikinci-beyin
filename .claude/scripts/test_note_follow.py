import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import note_follow as nf
import note_read as nr
import memory_mcp as mm
import project_registry as pr


class NoteFollowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name)/'vault';self.root=Path(tmp.name)/'code'
        self.root.mkdir();(self.vault/'.claude/config').mkdir(parents=True);(self.vault/'notes').mkdir()
        (self.vault/'.claude/config/hybrid-projects.json').write_text(json.dumps({'version':1,'projects':{'probe':{'aliases':[],'note_paths':['notes/*']}}}))
        pr.register('probe',self.root,vault=self.vault)
        self.parent=self.vault/'notes/parent.md';self.target=self.vault/'notes/章.md'
        self.parent.write_text('---\nproject: probe\n---\nParent [[notes/章#Evidence|Details]]')
        self.target.write_text('---\nproject: probe\n---\nTarget result and acceptance limits.')

    def follow(self,link='notes/章#Evidence|Details',**kw):
        return nf.read('probe','notes/parent.md',hashlib.sha256(self.parent.read_bytes()).hexdigest(),link,vault=self.vault,**kw)

    def test_literal_alias_anchor_unicode_and_target_sha_provenance(self):
        r=self.follow();self.assertEqual(r['path'],'notes/章.md');self.assertEqual(r['text'],self.target.read_text());self.assertFalse(r['claim_verified']);self.assertEqual(r['via_parent']['literal_link'],'notes/章#Evidence|Details')
        self.assertEqual(r['sha256'],hashlib.sha256(self.target.read_bytes()).hexdigest())

    def test_source_window_lists_bounded_literal_refs_without_reading_targets(self):
        text=' '.join('[[notes/n'+str(i)+']]' for i in range(40));self.parent.write_text('---\nproject: probe\n---\n'+text)
        with patch.object(nf,'read',side_effect=AssertionError('target read')):
            r=nr.read('probe','notes/parent.md',hashlib.sha256(self.parent.read_bytes()).hexdigest(),vault=self.vault)
        self.assertEqual(len(r['wiki_links']),32);self.assertTrue(r['wiki_links_truncated'])

    def test_fabricated_link_and_stale_parent_refused(self):
        with self.assertRaisesRegex(ValueError,'not-present'):self.follow('notes/secret')
        old=hashlib.sha256(self.parent.read_bytes()).hexdigest();self.parent.write_text('---\nproject: probe\n---\nNo link')
        with self.assertRaisesRegex(ValueError,'stale-note'):
            nf.read('probe','notes/parent.md',old,'notes/章#Evidence|Details',vault=self.vault)

    def test_foreign_target_and_target_symlink_refused(self):
        self.target.write_text('---\nproject: foreign\n---\nsecret')
        with self.assertRaisesRegex(ValueError,'outside-active-project'):self.follow()
        self.target.unlink();self.target.symlink_to(self.parent)
        with self.assertRaises((ValueError,OSError)):self.follow()

    def test_external_traversal_non_markdown_and_ambiguous_targets_refused(self):
        for target in ['https://example.test/doc','../secret','/secret','C:/secret','notes/image.png']:
            self.parent.write_text('---\nproject: probe\n---\n[['+target+']]')
            with self.subTest(target=target),self.assertRaises(ValueError):self.follow(target)
        self.parent.write_text('---\nproject: probe\n---\n[[章]]');(self.vault/'章.md').write_text(self.target.read_text())
        with self.assertRaisesRegex(ValueError,'ambiguous'):self.follow('章')

    def test_parent_drift_during_target_read_is_not_published(self):
        original=nr._bytes
        def reading(vault,path):
            data=original(vault,path)
            if path=='notes/章.md':self.parent.write_text('---\nproject: probe\n---\nchanged')
            return data
        with patch.object(nr,'_bytes',side_effect=reading):
            with self.assertRaisesRegex(ValueError,'parent-changed'):self.follow()

    def test_mcp_reuses_explicit_follow_core_and_default_tool_count(self):
        args={'project':'probe','query':'open linked evidence','note_path':'notes/parent.md','note_sha256':hashlib.sha256(self.parent.read_bytes()).hexdigest(),'follow_link':'notes/章#Evidence|Details'}
        r=mm.call('context',args,self.vault);self.assertEqual(r['note'],self.follow());self.assertEqual(len(mm.READ_TOOLS),5)
