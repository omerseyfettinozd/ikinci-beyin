#!/usr/bin/env python3
"""Explicit, source-checked code graph queries alongside the Markdown memory.

No LLM, embeddings, watchers or startup indexing. Graphify parses a bounded
snapshot; the published graph is scoped to both project and exact checkout.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path

from _portalock import exclusive, lock_path_for
from project_indexer import MAX_FILE_SIZE, SKIP_DIRS, SUPPORTED_EXTENSIONS

VAULT = Path(__file__).resolve().parents[2]
GRAPHIFY_REVISION = 'f765dcb3415d60fcfce390868da49e77894f2dc2'
# bin may contain authored CLI scripts; scratch work is not project source.
GRAPH_SKIP_DIRS = (SKIP_DIRS - {'bin'}) | {'work'}


def state_dir(vault: Path = VAULT) -> Path:
    return vault / '.claude/scripts/.state/code-graphs'


def runtime(vault: Path = VAULT) -> Path:
    name = 'Scripts/graphify.exe' if os.name == 'nt' else 'bin/graphify'
    return state_dir(vault) / 'runtime' / name


def project_key(project: str) -> str:
    key = project.strip().casefold()
    if not key:
        raise ValueError('project-required')
    return key


def index_path(project: str, root: Path, vault: Path = VAULT) -> Path:
    identity = project_key(project) + '\0' + str(root.resolve())
    key = hashlib.sha256(identity.encode()).hexdigest()
    return state_dir(vault) / 'indexes' / (key + '.json')


def shebang_extension(data: bytes) -> str | None:
    line = data.split(b'\n', 1)[0][:256].decode('ascii', errors='ignore').strip()
    if not line.startswith('#!'):
        return None
    # Exact interpreter tokens, not substring matches or execution of env.
    tokens = line[2:].split()
    if not tokens:
        return None
    interpreter = Path(tokens[0]).name
    if interpreter == 'env':
        tokens = tokens[1:]
        if tokens and tokens[0] == '-S':
            tokens = tokens[1:]
        if not tokens or tokens[0].startswith('-'):
            return None
        interpreter = tokens[0]
    if re.fullmatch(r'python(?:[23](?:\.\d+)?)?', interpreter):
        return '.py'
    if interpreter in {'sh', 'bash'}:
        return '.sh'
    return None


def inventory(root: Path) -> dict[str, str]:
    """Full digests, bounded files, and no hidden/build/dependency directories."""
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('root-not-directory')
    result = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in GRAPH_SKIP_DIRS
                         and not d.startswith(('.', 'build-', 'build_'))
                         and not (Path(directory) / d).is_symlink())
        for name in sorted(files):
            path = Path(directory) / name
            if path.is_symlink() or (path.suffix and path.suffix.lower() not in SUPPORTED_EXTENSIONS):
                continue
            if path.stat().st_size > MAX_FILE_SIZE:
                continue
            with path.open('rb') as handle:
                data = handle.read(MAX_FILE_SIZE+1)
            if len(data) > MAX_FILE_SIZE or (not path.suffix and not shebang_extension(data)):
                continue
            result[path.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
    return result


def atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError('unsafe-output-symlink')
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def snapshot_alias(relative: str, data: bytes | None = None) -> str:
    # Avalonia markup shares XML/XAML syntax. Rename only the disposable
    # snapshot, including code-behind, and restore original evidence paths.
    if relative.endswith('.axaml.cs'):
        return relative[:-9] + '.xaml.cs'
    if relative.endswith('.axaml'):
        return relative[:-6] + '.xaml'
    if not Path(relative).suffix and data is not None:
        return relative + (shebang_extension(data) or '')
    return relative


def restore_sources(graph: dict, aliases: dict[str, str]) -> dict:
    for item in graph.get('nodes', []) + graph.get('edges', []):
        aliased = item.get('source_file')
        if aliased in aliases:
            original = aliases[aliased]
            item['source_file'] = original
            if aliased != original:
                item['format_adapter'] = 'avalonia-xml-snapshot'
                if item.get('label') == Path(aliased).name:
                    item['label'] = Path(original).name
    return graph


def normalize_unresolved_imports(graph: dict, files: dict) -> dict:
    """Clear source_file on AST import placeholders for unindexed in-root assets."""
    for node in graph.get('nodes', []):
        if not isinstance(node, dict):
            continue
        source_file = node.get('source_file')
        if (isinstance(source_file, str) and source_file and source_file not in files
                and not node.get('source_location')):
            rel = Path(source_file)
            if not rel.is_absolute() and '..' not in rel.parts:
                node['source_file'] = ''
    return graph


def validate_graph(graph: dict, files: dict) -> dict:
    """Only accept source-bound nodes/edges; preserve inferred confidence."""
    nodes = graph.get('nodes')
    edges = graph.get('edges')
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError('invalid-graph-schema')
    ids = set()
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get('id'), str):
            raise ValueError('invalid-node')
        if node['id'] in ids:
            raise ValueError('duplicate-node-id')
        ids.add(node['id'])
        if not isinstance(node.get('label'), str):
            raise ValueError('invalid-node-label')
        # External types/imports are placeholders, never invented source files.
        if node.get('source_file') == '':
            node['source_unresolved'] = True
        elif node.get('source_file') not in files:
            raise ValueError('node-outside-snapshot')
    bound_ids = {n['id'] for n in nodes if n['source_file']}
    for edge in edges:
        if (not isinstance(edge, dict) or not isinstance(edge.get('source'), str)
                or not isinstance(edge.get('target'), str)
                or not ({edge['source'], edge['target']} & ids)):
            raise ValueError('unbound-edge')
        # Graphify leaves external imports/references as endpoint IDs. Keep
        # their evidence, but never treat an absent endpoint as a definition.
        edge['source_resolved'] = edge['source'] in bound_ids
        edge['target_resolved'] = edge['target'] in bound_ids
        if edge.get('source_file') not in files:
            raise ValueError('edge-outside-snapshot')
    return {'nodes': nodes, 'edges': edges}


def run_backend(args: list[str], *, timeout: int) -> subprocess.CompletedProcess:
    """Own a process group so timeouts cannot leave parser workers running."""
    options = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt'
               else {'start_new_session': True})
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, **options)
    previous_term = None
    if threading.current_thread() is threading.main_thread():
        previous_term = signal.getsignal(signal.SIGTERM)
        def interrupted(signum, frame):
            raise ValueError('backend-interrupted')
        signal.signal(signal.SIGTERM, interrupted)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except BaseException:
        if os.name == 'nt':
            try:
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                               capture_output=True, timeout=5, check=False)
            except (OSError, subprocess.SubprocessError):
                process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.communicate(timeout=5)
        raise
    finally:
        if previous_term is not None:
            signal.signal(signal.SIGTERM, previous_term)
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def build(project: str, root: Path, executable: Path | None = None,
          vault: Path = VAULT, timeout: int = 300, *, blocking: bool = True,
          max_files: int | None = None, max_bytes: int | None = None) -> dict:
    root = root.resolve(strict=True)
    executable = (executable or runtime(vault)).resolve()
    if not executable.is_file():
        raise ValueError('graphify-runtime-missing: see Code-Graph-Operations.md')
    destination = index_path(project, root, vault)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with lock_path_for(destination).open('a+') as lock, exclusive(lock, blocking=blocking) as held:
        if not held:
            raise ValueError('index-busy')
        # Under this checkout's lock, only its abandoned disposable snapshots
        # can be removed. Other checkout builds and symlinks remain untouched.
        prefix = 'build-' + destination.stem + '-'
        for abandoned in destination.parent.glob(prefix + '*'):
            if abandoned.is_dir() and not abandoned.is_symlink():
                shutil.rmtree(abandoned)
        files = inventory(root)
        if max_files is not None and len(files) > max_files:
            raise ValueError('refresh-file-budget-exceeded')
        if not files:
            raise ValueError('no-supported-files')
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=prefix) as tmp:
            work = Path(tmp)
            snapshot = work / 'snapshot'
            snapshot.mkdir()
            aliases = {}
            copied_bytes = 0
            for relative, digest in files.items():
                source = root / relative
                if source.is_symlink():
                    raise ValueError('source-changed-during-snapshot')
                with source.open('rb') as handle:
                    data = handle.read(MAX_FILE_SIZE+1)
                copied_bytes += len(data)
                if max_bytes is not None and copied_bytes > max_bytes:
                    raise ValueError('refresh-byte-budget-exceeded')
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError('source-changed-during-snapshot')
                alias = snapshot_alias(relative, data)
                if alias in aliases:
                    raise ValueError('snapshot-alias-collision')
                aliases[alias] = relative
                copied = snapshot / alias
                copied.parent.mkdir(parents=True, exist_ok=True)
                copied.write_bytes(data)
            proc = run_backend([str(executable), 'extract', str(snapshot), '--code-only',
                                   '--no-cluster', '--max-workers', '2', '--out', str(work / 'output')],
                                  timeout=timeout)
            if proc.returncode:
                raise ValueError('graphify-failed: ' + proc.stderr[-1500:])
            raw_graph = json.loads((work/'output/graphify-out/graph.json').read_text())
            graph = validate_graph(normalize_unresolved_imports(restore_sources(raw_graph, aliases), files), files)
            if inventory(root) != files:
                raise ValueError('source-changed-during-build')
            metadata = {
                'schema': 1, 'project': project_key(project), 'root': str(root),
                'built_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                'backend': 'graphify', 'executable': str(executable),
                'backend_version': run_backend([str(executable), '--version'], timeout=15).stdout.strip(),
                'files': files, 'node_count': len(graph['nodes']), 'edge_count': len(graph['edges']),
                'covered_files': sorted({n['source_file'] for n in graph['nodes'] if n['source_file']}),
                'coverage_scope': 'project_indexer extensions plus Python/sh/bash shebang scripts; <=1MB; hidden/build/dependency/scratch work excluded; bin included',
                'format_adapters': ([
                    'avalonia-xml-snapshot'] if any(v.endswith(('.axaml', '.axaml.cs')) for v in files) else [])
                    + (['shebang-script-snapshot'] if any(not Path(v).suffix for v in files) else []),
            }
            bundle = {'metadata': metadata, 'graph': graph}
            atomic_json(destination, bundle)
            atomic_json(destination.with_suffix('.meta.json'), metadata)
    return metadata


def load(project: str, root: Path, vault: Path = VAULT) -> dict:
    data = json.loads(index_path(project, root, vault).read_text())
    metadata = data['metadata']
    if metadata['project'] != project_key(project) or metadata['root'] != str(root.resolve()):
        raise ValueError('index-scope-mismatch')
    validate_graph(data['graph'], metadata['files'])
    from code_syntax import attach
    return attach(data, project, root, vault)


def freshness(bundle: dict) -> dict:
    saved = bundle['metadata']['files']
    current = inventory(Path(bundle['metadata']['root']))
    added = sorted(current.keys() - saved.keys())
    deleted = sorted(saved.keys() - current.keys())
    changed = sorted(k for k in saved.keys() & current.keys() if saved[k] != current[k])
    context_changed = []
    root = Path(bundle['metadata']['root']).resolve()
    for relative, expected in bundle['metadata'].get('build_context', {}).items():
        if not isinstance(relative, str):
            raise ValueError('unsafe-build-context')
        path = root/relative
        if (not isinstance(relative, str) or Path(relative).is_absolute() or
                any(p in {'', '.', '..'} for p in relative.split('/')) or
                path.is_symlink() or any(p.is_symlink() for p in path.parents if p != root) or
                not path.resolve().is_relative_to(root)):
            raise ValueError('unsafe-build-context')
        if path.is_file() and path.stat().st_size > MAX_FILE_SIZE:
            raise ValueError('build-context-budget-exceeded')
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        if digest != expected:
            context_changed.append(relative)
    result = {'fresh': not (added or deleted or changed or context_changed), 'added': added, 'deleted': deleted, 'changed': changed}
    if bundle['metadata'].get('build_context'):
        result['build_context_changed'] = sorted(context_changed)
    return result


def pointers(project: str, vault: Path = VAULT) -> list[dict]:
    """Small metadata only, exact project matching; freshness is unchecked here."""
    results = []
    for path in sorted((state_dir(vault)/'indexes').glob('*.meta.json')):
        try:
            metadata = json.loads(path.read_text())
            if metadata.get('project') == project_key(project):
                results.append({k: metadata[k] for k in ('root', 'built_at', 'node_count', 'edge_count')})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return results


def source_pointer(root: Path, item: dict) -> dict:
    location = str(item.get('source_location', ''))
    match = re.match(r'^L(\d+)', location)
    return {'file': str(root/item['source_file']) if item['source_file'] else None,
            'line': int(match[1]) if match and item['source_file'] else None,
            'source_location': location}


def query(bundle: dict, symbol: str, direction: str = 'both', limit: int = 20,
          file: str | None = None, allow_stale: bool = False, calls_only: bool = False) -> dict:
    if type(calls_only) is not bool:
        raise ValueError('calls-only-must-be-boolean')
    status = freshness(bundle)
    if not status['fresh'] and not allow_stale:
        raise ValueError('stale-index: rebuild before querying')
    from graph_target_guard import guarded_graph
    graph = guarded_graph(bundle)
    root = Path(bundle['metadata']['root'])
    nodes = {n['id']: n for n in graph['nodes']}
    wanted_sub = [n for n in graph['nodes'] if symbol.casefold() in n.get('label', '').casefold()
              and (file is None or n['source_file'] == file)]
    # Tam-sınır önceliği: ölçüm tarafındaki tam-sözcük regex ile eşleşenler
    # önce, kalan alt-string eşleşmeler sonra; geri düşme korunur.
    if symbol:
        _exact = re.compile(r'(?<!\w)' + re.escape(symbol) + r'(?!\w)', re.I)
        _exact_ids = {id(n) for n in wanted_sub if _exact.search(n.get('label', ''))}
        wanted = [n for n in wanted_sub if id(n) in _exact_ids] + \
                 [n for n in wanted_sub if id(n) not in _exact_ids]
    else:
        wanted = wanted_sub
    selected = wanted[:limit]
    ids = {n['id'] for n in selected}
    related = [e for e in graph['edges']
               if (not calls_only or e.get('relation') in {'calls', 'invokes', 'constructs', 'delegate-invocation'}) and
               ((direction in ('both', 'out') and (e['source'] in ids or e.get('candidate_source') in ids)) or
                (direction in ('both', 'in') and e['target'] in ids))]
    return {'project': bundle['metadata']['project'], 'root': str(root), 'freshness': status,
            'match_count': len(wanted), 'edge_count': len(related),
            **({'relation_filter': 'calls'} if calls_only else {}),
            **({'source_syntax_notice':bundle['source_syntax_notice']} if 'source_syntax_notice' in bundle else {}),
            'nodes': [dict(n, source=source_pointer(root, n)) for n in selected],
            'edges': [dict(e, source_label=nodes.get(e['source'], {}).get('label'),
                           target_label=nodes.get(e['target'], {}).get('label'),
                           target_definition=source_pointer(root, nodes[e['target']])
                           if e['target'] in nodes else None,
                           evidence=source_pointer(root, e)) for e in related[:limit]],
            'truncated': len(wanted) > limit or len(related) > limit,
            'notice': 'Static graph evidence; inferred/ambiguous relationships require source verification.'}


def source_windows(bundle: dict, nodes: list[dict], *, max_lines: int = 80,
                   max_chars: int = 12000, max_nodes: int = 3) -> dict:
    """Bounded live bytes at graph definition lines; no extra relationship inference."""
    root = Path(bundle['metadata']['root']).resolve()
    windows = []; remaining = max_chars; seen = set()
    for node in nodes[:max_nodes]:
        relative = node.get('source_file')
        pointer = node.get('source', {})
        start = pointer.get('line')
        if not relative or not start or (relative, start) in seen:
            continue
        seen.add((relative, start))
        path = root/relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('unsafe-source-window')
        with path.open('rb') as handle:
            data = handle.read(MAX_FILE_SIZE+1)
        if len(data) > MAX_FILE_SIZE:
            raise ValueError('source-window-file-budget-exceeded')
        digest = hashlib.sha256(data).hexdigest()
        if digest != bundle['metadata']['files'].get(relative):
            raise ValueError('source-changed-during-window')
        lines = data.decode('utf-8', errors='replace').splitlines()
        if not 1 <= start <= len(lines):
            raise ValueError('invalid-source-window-line')
        selected = lines[start-1:start-1+max_lines]
        text = '\n'.join(selected)
        clipped = len(text) > remaining
        text = text[:remaining]
        if not text:
            break
        windows.append({'source': str(path), 'start_line': start,
                        'end_line': start+len(text.splitlines())-1, 'text': text,
                        'sha256': digest, 'evidence_type':'current-source-window',
                        'truncated': clipped or start-1+max_lines < len(lines),
                        'notice':'Source window, not a parsed function boundary or inferred call edge.'})
        remaining -= len(text)
    return {'windows': windows, 'max_lines_per_window':max_lines, 'max_chars':max_chars,
            'max_nodes':max_nodes, 'nodes_omitted':max(0,len(nodes)-max_nodes)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('build', 'status', 'query'))
    parser.add_argument('--project', required=True)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--graphify', type=Path, help='Override the isolated backend executable')
    parser.add_argument('--symbol')
    parser.add_argument('--file', help='Exact source path relative to root')
    parser.add_argument('--direction', choices=('in', 'out', 'both'), default='both')
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--allow-stale', action='store_true')
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be 1..100')
    if args.command == 'query' and not args.symbol:
        parser.error('--symbol required for query')
    try:
        if args.command == 'build':
            result = build(args.project, args.root, args.graphify)
        else:
            bundle = load(args.project, args.root)
            result = (dict(metadata=bundle['metadata'], freshness=freshness(bundle))
                      if args.command == 'status' else query(bundle, args.symbol, args.direction,
                                                            args.limit, args.file, args.allow_stale))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if 'freshness' in result and not result['freshness']['fresh'] else 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
