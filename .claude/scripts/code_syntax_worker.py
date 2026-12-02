"""Source-only lexical call/owner ledger, run explicitly in existing grammar runtime."""
from __future__ import annotations
import argparse,ast,hashlib,importlib,json,sys
from importlib.metadata import version,PackageNotFoundError
from pathlib import Path
SCOPES={'function_declaration','function_definition','method_declaration','constructor_declaration','class_declaration','lambda_literal','lambda_expression','object_literal','anonymous_method_expression','local_function_statement'}
ANONYMOUS={'lambda_literal','lambda_expression','object_literal','anonymous_method_expression','Lambda'}

def collect(raw:bytes,extension:str):
    declarations=[];expressions=[]
    if extension=='.py':
        tree=ast.parse(raw); shadowed={n.id for n in ast.walk(tree) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
        shadowed.update(n.arg for n in ast.walk(tree) if isinstance(n,ast.arg))
        parents={c:n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        def scope(node):
            start=node.lineno;head=min([start]+[d.lineno for d in getattr(node,'decorator_list',[])])
            return {'type':type(node).__name__,'name':getattr(node,'name','<lambda>'),'start_line':head,'declaration_line':start,'column':node.col_offset,'end_line':node.end_lineno,'anonymous':isinstance(node,ast.Lambda),'class':isinstance(node,ast.ClassDef)}
        for n in ast.walk(tree):
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):declarations.append(scope(n))
            if not isinstance(n,ast.Call):continue
            fn=n.func
            if isinstance(fn,ast.Name):name=fn.id;bare=True
            elif isinstance(fn,ast.Attribute):name=fn.attr;bare=False
            else:continue
            owner=n
            while owner in parents:
                owner=parents[owner]
                if isinstance(owner,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):break
            if not isinstance(owner,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            expressions.append({'name':name,'line':n.lineno,'column':n.col_offset,'kind':'call','bare':bare and name not in shadowed,'owner':scope(owner)})
        return {'declarations':declarations,'expressions':expressions,'parser_has_errors':False}
    from tree_sitter import Language,Parser
    lang={'.kt':'kotlin','.cpp':'cpp','.cs':'c_sharp'}[extension]
    parser=Parser(Language(importlib.import_module('tree_sitter_'+lang).language()))
    tree=parser.parse(raw)
    def text(n):return raw[n.start_byte:n.end_byte].decode()
    def scope(n):
        name=n.child_by_field_name('name')
        if name is None:
            name=next((c for c in n.named_children if c.type=='identifier'),None)
        return {'type':n.type,'name':text(name) if name else '<anonymous>','start_line':n.start_point.row+1,'declaration_line':n.start_point.row+1,'column':n.start_point.column,'end_line':n.end_point.row+1,'anonymous':n.type in ANONYMOUS,'class':n.type=='class_declaration'}
    stack=[tree.root_node]
    while stack:
        n=stack.pop();stack.extend(reversed(n.named_children))
        if n.type in SCOPES and not n.has_error:declarations.append(scope(n))
        if n.type not in {'call_expression','callable_reference','invocation_expression','object_creation_expression'} or n.has_error:continue
        callee=n.child_by_field_name('function') or n.child_by_field_name('expression') or n.child_by_field_name('type')
        if callee is None and n.named_children:callee=n.named_children[0]
        if callee is None:continue
        if n.type=='callable_reference':callee=next((c for c in reversed(n.named_children) if c.type=='identifier'),None)
        if callee is None:continue
        # Use syntax identifiers only; no string/comment regex matching.
        identifiers=[];todo=[callee]
        while todo:
            c=todo.pop()
            if c.type in {'identifier','field_identifier','type_identifier'}:identifiers.append(c)
            else:todo.extend(reversed(c.named_children))
        if not identifiers:continue
        name=text(identifiers[-1]);owner=n.parent
        while owner is not None and owner.type not in SCOPES:owner=owner.parent
        if owner is None or owner.has_error:continue
        expressions.append({'name':name,'line':n.start_point.row+1,'column':n.start_point.column,'kind':'reference' if n.type=='callable_reference' else 'constructs' if n.type=='object_creation_expression' else 'call','bare':callee.type in {'identifier','type_identifier'},'owner':scope(owner)})
    return {'declarations':declarations,'expressions':expressions,'parser_has_errors':tree.root_node.has_error}

def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 files=json.loads(a.manifest.read_text());result={}
 for file,sha in files.items():
  path=a.root/file;extension=path.suffix
  if not extension:
   from code_graph import shebang_extension
   extension=shebang_extension(path.read_bytes()[:256])
  if extension not in {'.py','.kt','.cpp','.cs'}:continue
  if path.is_symlink() or not path.resolve().is_relative_to(a.root.resolve()):raise ValueError('unsafe-syntax-source')
  raw=path.read_bytes()
  if len(raw)>1024**2 or hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('syntax-source-changed')
  try:result[file]={'sha256':sha,**collect(raw,extension)}
  except (SyntaxError,UnicodeError):result[file]={'sha256':sha,'declarations':[],'expressions':[],'parse_failed':True}
 versions={'python':sys.version}
 for package in ['tree-sitter','tree-sitter-kotlin','tree-sitter-cpp','tree-sitter-c-sharp']:
  try:versions[package]=version(package)
  except PackageNotFoundError:versions[package]='unavailable'
 a.output.write_text(json.dumps({'parser_versions':versions,'schema':1,'root':str(a.root.resolve()),'files':files,'sources':result,'producer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'runtime_dispatch_verified':False},ensure_ascii=False)+'\n')
if __name__=='__main__':main()
