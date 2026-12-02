"""Explicit bounded syntax sidecar; read-only overlays preserve raw graph candidates."""
from __future__ import annotations
import argparse,hashlib,json,re,tempfile
from pathlib import Path
import code_graph as cg
from _portalock import exclusive, lock_path_for


def path_for(project,root,vault):
    return cg.state_dir(vault)/'source-syntax'/cg.index_path(project,root,vault).name

def attach(bundle,project,root,vault):
    try:data=json.loads(path_for(project,root,vault).read_text())
    except FileNotFoundError:return bundle
    except (OSError,ValueError):return {**bundle,'source_syntax_notice':'invalid-syntax-sidecar; raw candidates retained'}
    # Stale/foreign/parser-version witnesses never normalize current evidence.
    if (data.get('schema')!=1 or data.get('root')!=str(root.resolve()) or data.get('files')!=bundle['metadata']['files']
        or data.get('producer_sha256')!=hashlib.sha256(Path(__file__).with_name('code_syntax_worker.py').read_bytes()).hexdigest()):return {**bundle,'source_syntax_notice':'stale-or-foreign-syntax-sidecar; raw candidates retained'}
    return {**bundle,'source_syntax':data}

def line(item):
    m=re.match(r'^L(\d+)',str(item.get('source_location','')));return int(m[1]) if m else None

def name(item):return re.split(r'::|\.',item.get('label','').split('(',1)[0])[-1].strip()

def overlay(bundle,graph):
    data=bundle.get('source_syntax')
    if not data or bundle['metadata'].get('backend') in {'libclang','roslyn'}:return graph
    if data.get('files')!=bundle['metadata']['files'] or data.get('root')!=bundle['metadata']['root']:return graph
    nodes={n['id']:n for n in graph['nodes']};added={};edges=[];checked={};expression_index={};class_index={}
    root=Path(bundle['metadata']['root'])
    def source(file):
        if file not in checked:
            s=data.get('sources',{}).get(file)
            try:
                p=root/file
                valid=s and not p.is_symlink() and p.resolve().is_relative_to(root.resolve()) and hashlib.sha256(p.read_bytes()).hexdigest()==s['sha256']==data['files'].get(file)
            except OSError:valid=False
            checked[file]=s if valid else None
            if valid:
                expression_index[file]={}
                for expression in s['expressions']:
                    expression_index[file].setdefault((expression['line'],expression['name']),[]).append(expression)
                class_index[file]=[d for d in s['declarations'] if d['class']]
        return checked[file]
    for original in graph['edges']:
        e=dict(original);target=nodes.get(e['target']);s=source(e.get('source_file',''))
        if s and e.get('syntax_witness',{}).get('sha256') == s['sha256']:
            edges.append(e)
            continue
        if s and target and e.get('relation') in {'calls','invokes','constructs','references','callback-reference'}:
            matches=expression_index[e['source_file']].get((line(e),name(target)),[])
            if len(matches)==1:
                x=matches[0];relation=e['relation'];owner=x['owner'];reason=[]
                if x['kind']=='reference':relation='callback-reference';reason.append('syntax-function-reference')
                elif x['kind']=='constructs':relation='constructs';reason.append('syntax-object-creation')
                elif x['bare']:
                    t=source(target.get('source_file',''))
                    if t and line(target) is not None and any(d['name']==name(target) and d['start_line']<=line(target)<=d['declaration_line'] for d in class_index[target['source_file']]):
                        relation='constructs';reason.append('call-to-class-declaration-candidate')
                if owner['anonymous']:
                    identity=e['source_file']+'\0'+s['sha256']+'\0'+str(owner['start_line'])+'\0'+str(owner['column'])+'\0'+owner['type']
                    nid='syntax-owner:'+hashlib.sha256(identity.encode()).hexdigest()
                    added[nid]={'id':nid,'label':nodes.get(e['source'],{}).get('label','')+'::<'+owner['type']+'>','source_file':e['source_file'],'source_location':'L'+str(owner['start_line']),'type':'lexical-scope','claim_verified':False,'enclosing_candidate_owner':e['source']}
                    e['candidate_source']=e['source'];e['source']=nid;reason.append('exact-anonymous-lexical-scope')
                if reason:
                    e['candidate_relation']=e['relation'];e['relation']=relation
                    e['syntax_witness']={'file':e['source_file'],'sha256':s['sha256'],'line':x['line'],'column':x['column'],'owner':owner,'reasons':reason,'runtime_dispatch_verified':False}
        edges.append(e)
    return {'nodes':list(nodes.values())+list(added.values()),'edges':edges}

def enrich(project,root,vault,runtime,timeout=30):
    from _process_budget import run
    files=cg.inventory(root)
    if not files or len(files)>2000 or sum((root/f).stat().st_size for f in files)>20*1024**2:raise ValueError('syntax-source-budget-exceeded')
    destination=path_for(project,root,vault);destination.parent.mkdir(parents=True,exist_ok=True)
    with lock_path_for(destination).open('a+b') as lock,exclusive(lock):
        with tempfile.TemporaryDirectory(dir=destination.parent,prefix='syntax-') as tmp:
            tmp=Path(tmp);cg.atomic_json(tmp/'manifest.json',files)
            receipt=run([str(runtime),str(Path(__file__).with_name('code_syntax_worker.py')),'--root',str(root),'--manifest',str(tmp/'manifest.json'),'--output',str(tmp/'syntax.json')],cwd=tmp,timeout=timeout,max_rss_bytes=256*1024**2,max_output_bytes=65536)
            if receipt['status']!='passed':raise ValueError('syntax-worker-'+receipt['status'])
            output=tmp/'syntax.json'
            if output.stat().st_size>32*1024**2:raise ValueError('syntax-output-budget-exceeded')
            data=json.loads(output.read_text())
            if cg.inventory(root)!=files:raise ValueError('syntax-source-changed-during-build')
            cg.atomic_json(destination,data)
    return {'status':'published','raw_graph_changed':False,'source_count':len(data['sources']),'expression_count':sum(len(s['expressions']) for s in data['sources'].values()),'path':str(destination),'sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),'execution':receipt}

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',required=True);p.add_argument('--root',type=Path,required=True);p.add_argument('--vault',type=Path,default=cg.VAULT);p.add_argument('--runtime',type=Path,required=True);p.add_argument('--output',type=Path);a=p.parse_args()
 result=enrich(a.project,a.root.resolve(strict=True),a.vault,a.runtime.absolute())
 if a.output:cg.atomic_json(a.output,result)
 print(json.dumps(result))
if __name__=='__main__':main()
