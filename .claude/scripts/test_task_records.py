import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import concurrent.futures
import task_records as tr
import project_registry as pr
import memory_mcp as mm
import hybrid_query as hq

class TaskRecordTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.base=Path(folder.name);self.vault=self.base/'vault';self.root=self.base/'code'
        (self.vault/'.claude/config').mkdir(parents=True);self.root.mkdir()
        (self.vault/'.claude/config/hybrid-projects.json').write_text(json.dumps({'version':1,'projects':{'probe':{'aliases':[],'note_paths':[]}}}))
        pr.register('probe',self.root,vault=self.vault)
        self.source=self.root/'code.py';self.source.write_text('def save(): return 1\n')
        self.args={'project':'probe','root':str(self.root),'task_id':'repair-1','actor':'Codex','summary':'Saved result with source evidence.',
                   'source_files':[{'file':'code.py','sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}]}
    def result(self):return tr.record('record_result',self.args,self.vault)
    def handoff(self):return tr.record('handoff',dict(self.args,task_id='handoff-1',result_id='repair-1',next_action='Inspect saved source.'),self.vault)

    def test_result_and_handoff_are_scoped_searchable_data_without_task_closure(self):
        result=self.result();handoff=self.handoff()
        self.assertEqual(result['checkout'],str(self.root));self.assertFalse(result['task_auto_closed'])
        data=json.loads((self.vault/handoff['record_path']).read_text());self.assertEqual(data['result_id'],'repair-1')
        self.assertEqual(data['vault_python_verification']['status'],'unknown');self.assertFalse(data['claim_verified'])
        notes=hq.retrieve_notes('Saved result','probe',self.vault,20)
        self.assertIn(result['note_path'],[n['path'] for n in notes['results']])
        self.assertFalse(any(n['claim_verified'] for n in notes['results']))
        self.assertFalse((self.vault/'🔮 850-Companion/Session-Handoff.md').exists())

    def test_replay_preserves_bytes_conflict_preserves_original_and_recovers_derived_md(self):
        first=self.result();path=self.vault/first['record_path'];original=path.read_bytes()
        second=self.result();self.assertTrue(second['idempotent_replay']);self.assertEqual(path.read_bytes(),original)
        with self.assertRaises(ValueError):tr.record('record_result',dict(self.args,summary='conflict'),self.vault)
        self.assertEqual(path.read_bytes(),original)
        (self.vault/first['note_path']).unlink();self.result();self.assertTrue((self.vault/first['note_path']).is_file())

    def test_same_mtime_stale_result_cannot_be_handed_off(self):
        self.result();stamp=self.source.stat();self.source.write_text('def save(): return 2\n')
        import os;os.utime(self.source,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
        with self.assertRaises(ValueError):self.handoff()
        with self.assertRaises(ValueError):self.result()

    def test_cross_checkout_cannot_reference_another_checkout_result(self):
        self.result();other=self.base/'other';other.mkdir();(other/'code.py').write_bytes(self.source.read_bytes())
        pr.register('probe',other,vault=self.vault)
        with self.assertRaises(ValueError):tr.record('handoff',dict(self.args,root=str(other),task_id='handoff-1',result_id='repair-1',next_action='Continue'),self.vault)

    def test_writes_require_explicit_capability_and_match_cli_core(self):
        with self.assertRaises(ValueError):mm.call('record_result',self.args,self.vault)
        first=mm.call('record_result',self.args,self.vault,enable_writes=True)
        second=self.result();self.assertEqual(first['record_path'],second['record_path']);self.assertTrue(second['idempotent_replay'])

    def test_escape_symlink_and_ambiguous_root_rejected_before_records(self):
        for changes in ({'root':str(self.base)}, {'task_id':'../escape'}, {'source_files':[{'file':'../secret','sha256':'0'*64}]}, {'source_files':'not-array'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):tr.record('record_result',dict(self.args,**changes),self.vault)
        self.source.unlink();self.source.symlink_to(self.base/'outside')
        with self.assertRaises(ValueError):self.result()
        self.assertFalse((self.vault/'300-Projects/Agent-Tasks').exists())

    def test_publication_rechecks_source_and_output_symlink_is_rejected(self):
        original=tr.safe_directory
        def change(vault,route):
            path=original(vault,route);self.source.write_text('changed');return path
        with patch.object(tr,'safe_directory',change),self.assertRaises(ValueError):self.result()
        self.source.write_text('def save(): return 1\n')
        directory=original(self.vault,pr.resolve('probe',root=self.root,vault=self.vault))
        outside=self.base/'outside';outside.write_text('untouched')
        (directory/'repair-1.result.json').symlink_to(outside)
        with self.assertRaises(ValueError):self.result()
        self.assertEqual(outside.read_text(),'untouched')

    def test_concurrent_replay_has_one_authoritative_record(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            rows=list(pool.map(lambda _:self.result(),range(4)))
        self.assertEqual(sum(not r['idempotent_replay'] for r in rows),1)
        self.assertTrue(tr.valid_record(json.loads((self.vault/rows[0]['record_path']).read_text())))

    def test_modified_record_is_preserved_and_cannot_be_replayed_or_handed_off(self):
        result=self.result();p=self.vault/result['record_path'];data=json.loads(p.read_text());data['summary']='tampered';p.write_text(json.dumps(data));original=p.read_bytes()
        with self.assertRaises(ValueError):self.result()
        with self.assertRaises(ValueError):self.handoff()
        self.assertEqual(p.read_bytes(),original)

    def test_corrupt_json_keeps_original_and_creates_private_corrupt_backup(self):
        result=self.result();path=self.vault/result['record_path'];raw=b'{bad json'
        path.write_bytes(raw)
        with self.assertRaises(ValueError):self.result()
        self.assertEqual(path.read_bytes(),raw)
        self.assertEqual(path.with_suffix('.corrupt.json').read_bytes(),raw)
        path.write_bytes(b'{different bad json')
        with self.assertRaises(ValueError):self.result()
        self.assertEqual(path.with_suffix('.corrupt.json').read_bytes(),raw)
        backups=list(path.parent.glob('*.corrupt.json'));self.assertEqual(len(backups),2)
        self.assertTrue(any(x.read_bytes()==b'{different bad json' for x in backups))

    def test_read_only_rejects_corruption_without_writing_backup(self):
        result=self.result();path=self.vault/result['record_path']
        data=json.loads(path.read_text());data['summary']='tampered'
        for raw in (b'{bad json',json.dumps(data).encode()):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                before={p.name:p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
                with self.assertRaisesRegex(ValueError,'^corrupt-record-rejected$'):
                    tr.read_record(path,preserve_corrupt=False)
                after={p.name:p.read_bytes() for p in path.parent.iterdir() if p.is_file()}
                self.assertEqual(before,after)
                self.assertEqual(path.read_bytes(),raw)

    def test_valid_record_rejects_bad_inputs(self):
        base = {'task_id': 't-1', 'actor': 'A', 'summary': 'S', 'kind': 'result',
                'project': 'probe', 'checkout': '/tmp/code', 'source_files': []}
        keys = ['task_id', 'actor', 'summary', 'kind', 'project', 'checkout', 'source_files']
        digest = hashlib.sha256(json.dumps({k: base[k] for k in keys}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        good = {**base, 'schema': 1, 'input_sha256': digest, 'claim_verified': False, 'task_auto_closed': False}
        self.assertTrue(tr.valid_record(good))
        self.assertFalse(tr.valid_record({**good, 'schema': 2}))
        self.assertFalse(tr.valid_record({**good, 'kind': 'bogus'}))
        self.assertFalse(tr.valid_record({**good, 'claim_verified': True}))
        self.assertFalse(tr.valid_record({**good, 'task_auto_closed': True}))
        self.assertFalse(tr.valid_record({**good, 'input_sha256': '0' * 64}))
        missing = dict(good); del missing['summary']
        self.assertFalse(tr.valid_record(missing))
        self.assertFalse(tr.valid_record('not-a-dict'))
        handoff_keys = keys + ['next_action', 'result_id']
        hdigest = hashlib.sha256(json.dumps({k: ({**base, 'kind': 'handoff', 'next_action': 'N', 'result_id': 't-1'}[k]) for k in handoff_keys}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        handoff = {**base, 'kind': 'handoff', 'next_action': 'N', 'result_id': 't-1',
                   'schema': 1, 'input_sha256': hdigest, 'claim_verified': False, 'task_auto_closed': False}
        self.assertTrue(tr.valid_record(handoff))
        noresult = dict(handoff); del noresult['result_id']
        self.assertFalse(tr.valid_record(noresult))

    def test_render_minimal_and_next_action(self):
        data = {'kind': 'result', 'task_id': 't-1', 'project': 'probe', 'generated': '2026-10-11T00:00:00+00:00',
                'actor': 'A', 'checkout': '/tmp/code', 'summary': 'Ozet.', 'source_files': [{'file': 'a.py', 'sha256': '0' * 64}]}
        out = tr.render(data)
        self.assertIn('# result t-1', out)
        self.assertIn('Claim verified: false', out)
        self.assertIn('- a.py ' + '0' * 64, out)
        self.assertIn('Next action:\n', out)
        out2 = tr.render({**data, 'next_action': 'Devam et.'})
        self.assertIn('Next action: Devam et.', out2)

    def test_source_evidence_rejects_invalid_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / 'a.py'; real.write_bytes(b'x = 1\n')
            real_sha = hashlib.sha256(b'x = 1\n').hexdigest()
            cases = ([], [{'file': 'a.py', 'sha256': 'xyz'}],
                     [{'file': 'a.py', 'sha256': real_sha}, {'file': 'a.py', 'sha256': real_sha}],
                     [{'file': '/abs.py', 'sha256': '0' * 64}], [{'file': 'a\\b.py', 'sha256': '0' * 64}],
                     [{'file': '../x.py', 'sha256': '0' * 64}], [{'file': 'a.py'}],
                     'not-a-list', [{'file': f'f{i}.py', 'sha256': '0' * 64} for i in range(17)])
            for entries in cases:
                with self.subTest(entries=str(entries)[:40]), self.assertRaises(ValueError):
                    tr.source_evidence(root, entries)
            with self.assertRaises(ValueError):
                tr.source_evidence(root, [{'file': 'a.py', 'sha256': '0' * 64}])

    def test_record_rejects_invalid_kind_fields_and_ids(self):
        dummy = Path('/tmp/nonexistent-vault')
        with self.assertRaises(ValueError):
            tr.record('bogus', {}, dummy)
        with self.assertRaises(ValueError):
            tr.record('record_result', 'not-a-dict', dummy)
        with self.assertRaises(ValueError):
            tr.record('record_result', {'project': 'probe'}, dummy)
        bad_id = dict(self.args, task_id='../escape')
        with self.assertRaises(ValueError):
            tr.record('record_result', bad_id, dummy)
        bad_root = dict(self.args, root='relative/path')
        with self.assertRaises(ValueError):
            tr.record('record_result', bad_root, dummy)
        bad_handoff = dict(self.args, task_id='h-1')
        with self.assertRaises(ValueError):
            tr.record('handoff', bad_handoff, dummy)

    def test_write_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'target.txt'; target.write_text('orig')
            link = root / 'link.txt'; link.symlink_to(target)
            with self.assertRaises(ValueError):
                tr.write(link, 'new')
            self.assertEqual(target.read_text(), 'orig')

    def test_read_record_rejects_oversize(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'big.result.json'
            path.write_bytes(b'x' * (tr.MAX_BYTES + 1))
            with self.assertRaises(ValueError):
                tr.read_record(path)

if __name__=='__main__':unittest.main()
