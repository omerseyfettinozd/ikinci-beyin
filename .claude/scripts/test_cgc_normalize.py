from pathlib import Path
import tempfile
import unittest
import cgc_normalize as cn
import code_graph as cg


class NormalizeTests(unittest.TestCase):
    def test_outside_definition_stays_unresolved_in_call_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'probe.py').write_text('def caller():\n    external()\n')
            caller={'_ID':{'table':1,'offset':0},'_LABEL':'Function','path':str(root/'probe.py'),'name':'caller','line_number':1}
            target={'_ID':{'table':1,'offset':1},'_LABEL':'Function','path':'/external/lib.py','name':'external','line_number':10}
            graph,skipped=cn.normalize([caller,target],[{'caller':caller,'target':target,'call':{'line_number':2,'_LABEL':'HEURISTIC_CALLS'}}],root,cg.inventory(root))
            cg.validate_graph(graph,cg.inventory(root))
            self.assertEqual(skipped['outside_nodes'],1)
            self.assertEqual(len(graph['nodes']),1)
            self.assertFalse(graph['edges'][0]['target_resolved'])
            self.assertEqual(graph['edges'][0]['evidence_type'],'heuristic-parser-call')
            self.assertFalse(graph['edges'][0]['claim_verified'])

    def test_unknown_function_line_is_not_invented(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'probe.py').write_text('def target(): pass\n')
            node={'_ID':{'table':1,'offset':0},'_LABEL':'Function','path':str(root/'probe.py'),'name':'target','line_number':None}
            graph,_=cn.normalize([node],[],root,cg.inventory(root))
            self.assertEqual(graph['nodes'][0]['source_location'],'')
            self.assertIsNone(cg.source_pointer(root,graph['nodes'][0])['line'])
