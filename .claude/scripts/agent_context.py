#!/usr/bin/env python3
"""Scoped agent retrieval: registered project/CWD, notes by default, graph on symbol."""
from __future__ import annotations
import argparse
import json
import hashlib
import sqlite3
from pathlib import Path

import hybrid_query as hq
import index_maintenance as im
import project_registry as pr
import graph_backend_contract as gb


def run(query: str, project: str | None = None, root: Path | None = None,
        cwd: Path | None = None, symbol: str | None = None, mode: str = 'auto',
        vault: Path = pr.VAULT, limit: int = 5, file: str | None = None,
        direction: str = 'both', refresh: bool = False, graph_limit: int = 20,
        source_context: bool = True, backend: str = 'graphify', calls_only: bool = False) -> dict:
    if refresh and backend != 'graphify':
        raise ValueError('candidate-refresh-requires-explicit-backend-export')
    if refresh and (not symbol or mode == 'notes'):
        raise ValueError('refresh-requires-explicit-symbol-graph')
    route = pr.resolve(project, root, cwd, vault)
    source = Path(route['source_root']) if route['source_root'] else None
    maintenance = None
    if refresh and source:
        try:
            maintenance = im.refresh(route['project'], source, vault)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            maintenance = {'status': 'failed', 'error': str(exc), 'notice': 'Refresh state preserved; no automatic retry.'}
    result = hq.run(query, route['project'], source, symbol, mode, vault, limit,
                    tuple(route['note_paths']), file, direction, tuple(route['aliases']), graph_limit, source_context, backend, calls_only=calls_only)
    result['routing'] = route
    result['verification_policy'] = {'source_supported':'Current literal source/SHA witness; semantic correctness separate',
                                     'limited_inference':'Static relationship or historical note candidate',
                                     'unknown':'Missing, stale, ambiguous, or omitted mandatory context'}
    for note in result.get('notes', {}).get('results', []):
        note['checkout'] = route.get('checkout')
        note['source_root'] = route.get('source_root')
        note['claim_verified'] = False
    attach_source_links(result, source, pr.manifest(vault)[route['project']].get('note_sources', {}))
    if maintenance is not None:
        result['maintenance'] = maintenance
        if maintenance['status'] not in {'fresh', 'updated'}:
            result['status'] = 'degraded'
    if result['mode'] in {'hybrid', 'code'} and route['status'] != 'ready':
        result['code_graph'] = {'status': route['status'], 'notice': 'Register/select the exact checkout; no graph loaded.'}
        result['status'] = 'degraded'
    return result


def attach_source_links(result: dict, root: Path | None, links: dict) -> None:
    """Reviewed associations, never verification of the note's factual claims."""
    for note in result['notes']['results']:
        note['source_links'] = []
        for relative in links.get(note['path'], []):
            link = {'path': relative, 'status': 'root-unresolved', 'claim_verified': False}
            if root is not None:
                path = root/relative
                link['source'] = str(path)
                try:
                    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
                        link['status'] = 'unsafe-path'
                    elif not path.is_file():
                        link['status'] = 'missing'
                    elif path.stat().st_size > 1024*1024:
                        link['status'] = 'over-read-budget'
                    else:
                        with path.open('rb') as handle:
                            data = handle.read(1024*1024+1)
                        if len(data) > 1024*1024:
                            link['status'] = 'over-read-budget'
                        else:
                            link.update(status='present', sha256=hashlib.sha256(data).hexdigest())
                except OSError as exc:
                    link.update(status='unreadable', error=str(exc))
            note['source_links'].append(link)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query')
    parser.add_argument('--project')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--cwd', type=Path)
    parser.add_argument('--symbol')
    parser.add_argument('--backend', choices=sorted(gb.BACKENDS), default='graphify')
    parser.add_argument('--mode', choices=('auto', 'notes', 'hybrid', 'code'), default='auto')
    parser.add_argument('--file')
    parser.add_argument('--refresh', action='store_true', help='One bounded refresh of the selected source root if needed')
    parser.add_argument('--direction', choices=('in', 'out', 'both'), default='both')
    parser.add_argument('--limit', type=int, default=5)
    parser.add_argument('--graph-limit', type=int, default=20)
    parser.add_argument('--no-source-context', action='store_true')
    parser.add_argument('--calls-only', action='store_true', help='Exclude non-call relations before graph limit')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = run(args.query, args.project, args.root, args.cwd, args.symbol, args.mode,
                     limit=args.limit, file=args.file, direction=args.direction, refresh=args.refresh, graph_limit=args.graph_limit,
                     source_context=not args.no_source_context, backend=args.backend, calls_only=args.calls_only)
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else
              hq.render(result)+'\n\nRouting: '+json.dumps(result['routing'], ensure_ascii=False)
              + ('\nMaintenance: '+json.dumps(result['maintenance'], ensure_ascii=False) if 'maintenance' in result else ''))
        return 2 if result['status'] == 'degraded' else 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
