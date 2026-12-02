import copy,hashlib,json,tempfile,unittest
from pathlib import Path
import code_graph as cg
import code_syntax as cs
from code_syntax_worker import collect

class SyntaxTests(unittest.TestCase):
 def bundle(self,text):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name);(root/'p.py').write_text(text)
  files=cg.inventory(root)
  nodes=[{'id':'caller','label':'run()','source_file':'p.py','source_location':'L3'}, {'id':'class','label':'Probe','source_file':'p.py','source_location':'L1'}]
  graph={'nodes':nodes,'edges':[{'source':'caller','target':'class','source_file':'p.py','source_location':'L4','relation':'calls'}]}
  ledger={'schema':1,'root':str(root),'files':files,'sources':{'p.py':{'sha256':files['p.py'],**collect(text.encode(),'.py')}}}
  return {'metadata':{'project':'p','root':str(root),'files':files},'graph':graph,'source_syntax':ledger}
 def test_constructor_candidate_preserves_raw(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');before=copy.deepcopy(b)
  graph=cs.overlay(b,b['graph']);self.assertEqual(graph['edges'][0]['relation'],'constructs');self.assertEqual(b,before)
  self.assertFalse(graph['edges'][0]['syntax_witness']['runtime_dispatch_verified'])
 def test_overlay_is_idempotent_with_anonymous_owner(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return lambda: Probe()\n');g=cs.overlay(b,b['graph'])
  self.assertEqual(cs.overlay(b,g),g)
 def test_shadowed_class_parameter_not_constructor(self):
  b=self.bundle('class Probe: pass\n\ndef run(Probe):\n return Probe()\n')
  self.assertEqual(cs.overlay(b,b['graph'])['edges'][0]['relation'],'calls')
 def test_function_factory_not_constructor(self):
  b=self.bundle('def Probe(): pass\n\ndef run():\n return Probe()\n')
  self.assertEqual(cs.overlay(b,b['graph'])['edges'][0]['relation'],'calls')
 def test_duplicate_same_name_call_at_site_not_normalized(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe(), Probe()\n')
  self.assertEqual(cs.overlay(b,b['graph'])['edges'][0]['relation'],'calls')
 def test_comments_and_strings_are_not_calls(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return "Probe()" # Probe()\n')
  self.assertEqual(cs.overlay(b,b['graph'])['edges'][0]['relation'],'calls')
 def test_stale_file_no_overlay(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');(Path(b['metadata']['root'])/'p.py').write_text('changed')
  self.assertEqual(cs.overlay(b,b['graph']),b['graph'])
 def test_foreign_root_or_inventory_no_overlay(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');b['source_syntax']['root']='/foreign'
  self.assertEqual(cs.overlay(b,b['graph']),b['graph'])
 def test_compiler_edges_unchanged(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');b['metadata']['backend']='libclang'
  self.assertEqual(cs.overlay(b,b['graph']),b['graph'])
 def test_lambda_scope_query_keeps_enclosing_method_access(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return lambda: Probe()\n');g=cs.overlay(b,b['graph']);e=g['edges'][0]
  self.assertNotEqual(e['source'],'caller');self.assertEqual(e['candidate_source'],'caller')
  self.assertEqual(cg.query(b,'run',direction='out')['edge_count'],1)
  self.assertEqual(cg.query(b,'Probe',direction='in',calls_only=True)['edge_count'],1)
 def test_reference_filtered_before_call_limit(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');x=b['source_syntax']['sources']['p.py']['expressions'][0];x['kind']='reference'
  self.assertEqual(cs.overlay(b,b['graph'])['edges'][0]['relation'],'callback-reference')
  self.assertEqual(cg.query(b,'Probe',direction='in',calls_only=True)['edge_count'],0)
 def test_old_producer_not_attached(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');root=Path(b['metadata']['root']);v=root/'vault';path=cs.path_for('p',root,v);path.parent.mkdir(parents=True)
  path.write_text(json.dumps(b['source_syntax']));raw={k:x for k,x in b.items() if k!='source_syntax'}
  self.assertNotIn('source_syntax',cs.attach(raw,'p',root,v))
 def test_corrupt_optional_sidecar_preserves_base_query(self):
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');root=Path(b['metadata']['root']);v=root/'vault';p=cs.path_for('p',root,v);p.parent.mkdir(parents=True);p.write_text('{')
  raw={k:x for k,x in b.items() if k!='source_syntax'};attached=cs.attach(raw,'p',root,v)
  self.assertEqual(attached['graph'],raw['graph']);self.assertIn('source_syntax_notice',cg.query(attached,'run'))
 def test_failed_worker_preserves_previous_witness(self):
  import sys
  if not sys.platform.startswith('linux'):return
  b=self.bundle('class Probe: pass\n\ndef run():\n return Probe()\n');root=Path(b['metadata']['root']);v=root/'vault';p=cs.path_for('p',root,v);p.parent.mkdir(parents=True);p.write_bytes(b'previous')
  with self.assertRaisesRegex(ValueError,'syntax-worker-nonzero-exit'):cs.enrich('p',root,v,Path('/bin/false'))
  self.assertEqual(p.read_bytes(),b'previous')
if __name__=='__main__' :unittest.main()
