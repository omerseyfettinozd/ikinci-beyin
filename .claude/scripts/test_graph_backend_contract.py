import copy
from pathlib import Path
import tempfile
import unittest
import code_graph as cg
import graph_backend_contract as gb
import hybrid_query as hq
import agent_context as ac


class BackendContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name)/'vault'
        self.vault.mkdir()
        self.root = Path(self.temp.name)/'code'
        self.root.mkdir()
        (self.root/'probe.py').write_text('def caller():\n    target()\ndef target():\n    pass\n')
        self.bundle = {'metadata': {'contract':1, 'project':'probe', 'root':str(self.root),
            'backend':'codegraphcontext', 'engine':'tree-sitter', 'backend_version':'pilot-version',
            'backend_revision':'source-revision', 'relationship_claim_verified':False, 'files':cg.inventory(self.root)},
            'graph': {'nodes':[{'id':'caller','label':'caller()','source_file':'probe.py','source_location':'L1'},
                               {'id':'target','label':'target()','source_file':'probe.py','source_location':'L3'}],
                      'edges':[{'source':'caller','target':'target','source_file':'probe.py','source_location':'L2','relation':'calls'}]}}

    def test_candidate_query_uses_common_live_source_and_callsite_contract(self):
        gb.publish(self.bundle,'probe',self.root,self.vault)
        result=hq.run('target','probe',self.root,'target',mode='code',vault=self.vault,backend='codegraphcontext')
        self.assertEqual(result['status'],'complete')
        graph=result['code_graph']
        self.assertEqual(graph['backend'],'codegraphcontext')
        self.assertEqual(graph['result']['edges'][0]['evidence']['line'],2)
        self.assertEqual(graph['result']['edges'][0]['source_label'],'caller()')
        self.assertIn('def target()',graph['result']['source_context']['windows'][0]['text'])

    def test_candidate_publication_never_replaces_default_graphify(self):
        default=cg.index_path('probe',self.root,self.vault)
        cg.atomic_json(default,self.bundle)
        before=default.read_bytes()
        gb.publish(self.bundle,'probe',self.root,self.vault)
        self.assertEqual(default.read_bytes(),before)
        self.assertNotEqual(default,gb.candidate_path('probe',self.root,self.vault))

    def test_changed_source_rejected_and_last_candidate_preserved(self):
        gb.publish(self.bundle,'probe',self.root,self.vault)
        path=gb.candidate_path('probe',self.root,self.vault)
        before=path.read_bytes()
        (self.root/'probe.py').write_text('def replacement(): pass\n')
        with self.assertRaisesRegex(ValueError,'stale-backend-export'):
            gb.publish(self.bundle,'probe',self.root,self.vault)
        self.assertEqual(path.read_bytes(),before)
        result=hq.run('target','probe',self.root,'target',mode='code',vault=self.vault,backend='codegraphcontext')
        self.assertEqual(result['code_graph']['status'],'stale')
        self.assertIsNone(result['code_graph']['rebuild_argv'])
        self.assertNotIn('result',result['code_graph'])

    def test_wrong_checkout_and_verified_static_claim_rejected(self):
        with self.assertRaisesRegex(ValueError,'backend-scope-mismatch'):
            gb.publish(self.bundle,'probe',self.root/'other',self.vault)
        self.bundle['metadata']['relationship_claim_verified']=True
        with self.assertRaisesRegex(ValueError,'static-relationships'):
            gb.publish(self.bundle,'probe',self.root,self.vault)

    def test_unknown_backend_and_implicit_candidate_refresh_rejected(self):
        with self.assertRaisesRegex(ValueError,'unknown-backend'):
            hq.run('target','probe',vault=self.vault,backend='surprise')
        with self.assertRaisesRegex(ValueError,'candidate-refresh'):
            ac.run('target','probe',symbol='target',refresh=True,backend='codegraphcontext')

    def test_outside_source_and_unknown_engine_rejected_before_publication(self):
        invalid=copy.deepcopy(self.bundle)
        invalid['graph']['nodes'][0]['source_file']='../private.py'
        with self.assertRaisesRegex(ValueError,'outside-snapshot'):
            gb.publish(invalid,'probe',self.root,self.vault)
        self.bundle['metadata']['engine']='unrecorded'
        with self.assertRaisesRegex(ValueError,'engine-required'):
            gb.publish(self.bundle,'probe',self.root,self.vault)
