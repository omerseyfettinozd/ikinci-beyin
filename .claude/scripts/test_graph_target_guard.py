import tempfile
import unittest
from pathlib import Path
import code_graph as cg
from graph_target_guard import guarded_graph


class TargetGuardTests(unittest.TestCase):
    def bundle(self, text, extension='.py', target_line=1, target_file=None, same=False, relation='calls', site=2):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        root = Path(temp.name); file = 'probe'+extension
        (root/file).write_text(text)
        target_file = target_file or file
        if target_file != file:
            (root/target_file).write_text('def run():\n    pass\n')
        nodes=[{'id':'owner','label':'run()','source_file':file,'source_location':'L1'}]
        if not same:
            nodes.append({'id':'target','label':'run()','source_file':target_file,'source_location':f'L{target_line}'})
        return {'metadata':{'project':'probe','root':str(root),'files':cg.inventory(root)},
                'graph':{'nodes':nodes,'edges':[{'source':'owner','target':'owner' if same else 'target',
                                               'source_file':file,'source_location':f'L{site}','relation':relation}]}}

    def test_module_alias_wrong_target_preserves_raw_candidate(self):
        b=self.bundle('import remote_api as api\ndef run():\n    api.run()\n',site=3)
        raw=b['graph']['edges'][0].copy()
        edge=guarded_graph(b)['edges'][0]
        self.assertEqual(edge['target_guard'],'module-receiver-target-mismatch')
        self.assertEqual(edge['candidate_target']['id'],'target')
        self.assertEqual(b['graph']['edges'][0],raw)
        self.assertIsNone(cg.query(b,'run',direction='out')['edges'][0]['target_definition'])
        self.assertEqual(cg.query(b,'run',direction='in')['edge_count'],0)

    def test_correct_alias_target_retained(self):
        b=self.bundle('import remote_api as api\ndef run():\n    api.run()\n',site=3,target_file='remote_api.py')
        self.assertNotIn('target_guard',guarded_graph(b)['edges'][0])

    def test_nested_injected_receiver_not_enclosing_method(self):
        b=self.bundle('class Probe:\n    def run(self):\n        return self.service.run()\n',site=3,target_line=2)
        self.assertEqual(guarded_graph(b)['edges'][0]['target_guard'],'nested-receiver-type-unproven')

    def test_direct_self_recursion_retained(self):
        b=self.bundle('class Probe:\n    def run(self):\n        return self.run()\n',site=3,target_line=2)
        self.assertNotIn('target_guard',guarded_graph(b)['edges'][0])

    def test_super_self_target_rejected(self):
        b=self.bundle('fun run() {\n super.run()\n}',extension='.kt',same=True)
        self.assertEqual(guarded_graph(b)['edges'][0]['target_guard'],'super-call-self-target')

    def test_self_interface_rejected(self):
        b=self.bundle('object: Callback {}',extension='.kt',same=True,relation='implements',site=1)
        self.assertEqual(guarded_graph(b)['edges'][0]['target_guard'],'self-inheritance-target')

    def test_guard_before_limit(self):
        b=self.bundle('import remote_api as api\ndef run():\n    api.run()\n',site=3)
        b['graph']['edges'].append({'source':'target','target':'owner','source_file':'probe.py','source_location':'L2','relation':'calls'})
        result=cg.query(b,'run',direction='in',limit=1,calls_only=True)
        self.assertEqual(result['edges'][0]['source'],'target')
        self.assertEqual(result['edge_count'],1)

    def test_stale_source_never_guarded_as_current(self):
        b=self.bundle('import remote_api as api\ndef run():\n    api.run()\n',site=3)
        (Path(b['metadata']['root'])/'probe.py').write_text('changed')
        with self.assertRaisesRegex(ValueError,'stale-index'):cg.query(b,'run')

    def test_compiler_relation_preserved(self):
        b=self.bundle('import remote_api as api\ndef run():\n    api.run()\n',site=3)
        b['metadata']['backend']='libclang'
        self.assertNotIn('target_guard',guarded_graph(b)['edges'][0])

    def test_shadowed_import_does_not_prove_module_receiver(self):
        b=self.bundle('import remote_api as api\ndef run(api):\n    api.run()\n',site=3)
        self.assertNotIn('target_guard',guarded_graph(b)['edges'][0])
