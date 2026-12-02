"""Exclude incompatible or unproven heuristic targets; retain original candidates.

This is a source exclusion policy, not a semantic resolver. Compiler relations
are left to their build-context contract. No project names or gold sites occur.
"""
from __future__ import annotations
import ast
import hashlib
import re
from pathlib import Path

CALLS = {'calls', 'invokes', 'constructs', 'references', 'callback-reference'}
BASES = {'inherits', 'extends', 'implements', 'subclass', 'derived_from'}


def _line(item):
    match = re.match(r'^L(\d+)', str(item.get('source_location', '')))
    return int(match[1]) if match else None


def _name(node):
    return re.split(r'::|\.', node.get('label', '').split('(', 1)[0])[-1].strip()


def _chain(expr):
    if isinstance(expr, ast.Name):
        return [expr.id]
    if isinstance(expr, ast.Attribute):
        head = _chain(expr.value)
        return head + [expr.attr] if head else []
    return []


def _python_index(tree):
    all_nodes = list(ast.walk(tree))
    calls = {}
    for node in all_nodes:
        if isinstance(node, ast.Call):
            calls.setdefault(node.lineno, []).append(node)
    imports = {a.asname or a.name.split('.')[0]: a.name if a.asname else a.name.split('.')[0]
               for n in tree.body if isinstance(n, ast.Import) for a in n.names}
    rebound = {n.id for n in all_nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    rebound.update(n.arg for n in all_nodes if isinstance(n, ast.arg))
    return calls, imports, rebound, [n for n in all_nodes if isinstance(n, ast.ClassDef)]


def _python_reason(index, edge, target):
    site = _line(edge)
    by_line, imports, rebound, classes = index
    calls = [n for n in by_line.get(site, []) if _chain(n.func) and _chain(n.func)[-1] == _name(target)]
    # No unique receiver witness: do not infer which call the backend meant.
    if len(calls) != 1:
        return None
    parts = _chain(calls[0].func)
    if len(parts) < 2:
        return None
    # Reassigned/parameter receivers do not prove a module import identity.
    module = None if parts[0] in rebound else imports.get(parts[0])
    if module and len(parts) == 2:
        candidate = Path(target.get('source_file', '')).with_suffix('').as_posix()
        suffix = module.replace('.', '/')
        if not (candidate == suffix or candidate.endswith('/'+suffix)
                or candidate == suffix+'/__init__' or candidate.endswith('/'+suffix+'/__init__')):
            return 'module-receiver-target-mismatch'
    if len(parts) > 2 and parts[0] in {'self', 'cls'}:
        # A nested object may alias self, but the AST edge provides no receiver
        # type proof. Do not present an enclosing method as a resolved target.
        for cls in classes:
            if not isinstance(cls, ast.ClassDef):
                continue
            owns_site = cls.lineno <= site <= cls.end_lineno
            owns_target = any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                              and n.lineno == _line(target) for n in cls.body)
            if owns_site and owns_target and target.get('source_file') == edge.get('source_file'):
                return 'nested-receiver-type-unproven'
    return None


def guarded_graph(bundle):
    """Return a copy; no stored/raw graph mutation or backend process."""
    graph = bundle['graph']
    root = Path(bundle['metadata']['root'])
    files = bundle['metadata']['files']
    nodes = {n['id']: n for n in graph['nodes']}
    cache = {}
    edges = []
    for original in graph['edges']:
        edge = dict(original)
        target = nodes.get(edge['target'])
        reason = None
        if target is not None and target.get('source_file'):
            relation = edge.get('relation')
            if relation in BASES and edge['source'] == edge['target']:
                reason = 'self-inheritance-target'
            elif relation in CALLS and bundle['metadata'].get('backend') not in {'roslyn', 'libclang'}:
                file = edge.get('source_file', '')
                if file not in cache:
                    try:
                        data = (root/file).read_bytes()
                        if hashlib.sha256(data).hexdigest() != files.get(file):
                            cache[file] = None
                        else:
                            text = data.decode('utf-8')
                            cache[file] = (text, _python_index(ast.parse(text)) if file.endswith('.py') else None)
                    except (OSError, UnicodeError, SyntaxError):
                        cache[file] = None
                witness = cache[file]
                if witness:
                    text, tree = witness
                    if tree is not None:
                        reason = _python_reason(tree, edge, target)
                    elif file.endswith(('.kt', '.java')) and edge['source'] == edge['target']:
                        site = _line(edge)
                        lines = text.splitlines()
                        if site and site <= len(lines) and re.search(
                            r'\bsuper(?:\s*<[^>]+>)?\s*\.\s*'+re.escape(_name(target))+r'\s*\(', lines[site-1]):
                            reason = 'super-call-self-target'
        if reason:
            edge['candidate_target'] = {'id': edge['target'], 'label': target['label'],
                                       'source_file': target['source_file'],
                                       'source_location': target.get('source_location', '')}
            edge['target'] = 'unresolved:guard:'+hashlib.sha256(
                (edge['source']+'\0'+edge['target']+'\0'+str(edge.get('source_location'))).encode()).hexdigest()
            edge['target_resolved'] = False
            edge['target_guard'] = reason
            edge['resolution'] = 'unresolved'
        edges.append(edge)
    from code_syntax import overlay
    return overlay(bundle, {'nodes': graph['nodes'], 'edges': edges})
