#!/usr/bin/env python3
"""Portable project identities and explicitly registered local checkout bindings.

No filesystem discovery, default project, or automatic indexing. Machine paths
live in ignored state; a clone must register its own checkouts.
"""
from __future__ import annotations
import argparse
import json
import os
import re
from pathlib import Path

from _portalock import exclusive, lock_path_for
from vault_healer import atomic_write

VAULT = Path(__file__).resolve().parents[2]


def manifest(vault: Path) -> dict:
    data = json.loads((vault/'.claude/config/hybrid-projects.json').read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('projects'), dict):
        raise ValueError('invalid-project-manifest')
    names = set()
    for key, item in data['projects'].items():
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', key) or not isinstance(item, dict):
            raise ValueError('invalid-project-id')
        aliases, paths = item.get('aliases'), item.get('note_paths')
        if not isinstance(aliases, list) or not isinstance(paths, list):
            raise ValueError('invalid-project-fields')
        for name in [key, *aliases]:
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ValueError('invalid-project-alias')
            normalized = name.casefold()
            if normalized in names:
                raise ValueError('duplicate-project-alias')
            names.add(normalized)
        for path in paths:
            if not isinstance(path, str) or not path or Path(path).is_absolute() or '..' in Path(path).parts:
                raise ValueError('unsafe-note-path')
        context_note = item.get('context_note')
        if context_note is not None and (not isinstance(context_note, str) or context_note not in paths
                or not context_note.endswith('.md') or '*' in context_note or '?' in context_note):
            raise ValueError('context-note-requires-explicit-note-path')
        finding_paths = item.get('finding_paths', [])
        if not isinstance(finding_paths, list) or any(not isinstance(path, str) or not path.endswith('.md') or Path(path).is_absolute() or '..' in Path(path).parts or '*' in path for path in finding_paths):
            raise ValueError('unsafe-finding-paths')
        links = item.get('note_sources', {})
        if not isinstance(links, dict):
            raise ValueError('invalid-note-sources')
        for note, sources in links.items():
            if note not in paths or not isinstance(sources, list) or not 1 <= len(sources) <= 4:
                raise ValueError('source-link-requires-explicit-note-path')
            for source in sources:
                if (not isinstance(source, str) or not source or Path(source).is_absolute()
                        or '..' in Path(source).parts or '*' in source or '?' in source):
                    raise ValueError('unsafe-note-source')
    return data['projects']


def canonical(project: str, projects: dict) -> str:
    for key, item in projects.items():
        if project.strip().casefold() in {s.casefold() for s in [key, *item['aliases']]}:
            return key
    raise ValueError('unknown-project:' + project)


def state_path(vault: Path) -> Path:
    return vault/'.claude/scripts/.state/project-routes.json'


def bindings(vault: Path, projects: dict) -> list[dict]:
    try:
        data = json.loads(state_path(vault).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('bindings'), list):
        raise ValueError('invalid-project-bindings; preserved, repair explicitly')
    seen = set()
    for item in data['bindings']:
        if not isinstance(item, dict) or set(item) != {'project', 'checkout', 'source_root'}:
            raise ValueError('invalid-project-binding')
        if not isinstance(item['project'], str) or item['project'] not in projects:
            raise ValueError('binding-project-not-in-manifest')
        for field in ('checkout', 'source_root'):
            if not isinstance(item[field], str) or not Path(item[field]).is_absolute():
                raise ValueError('binding-path-must-be-absolute')
        checkout, source = Path(item['checkout']), Path(item['source_root'])
        if (str(checkout) != item['checkout'] or str(source) != item['source_root']
                or '..' in checkout.parts or '..' in source.parts
                or not source.is_relative_to(checkout) or checkout in seen):
            raise ValueError('conflicting-project-binding')
        seen.add(checkout)
    return data['bindings']


def register(project: str, checkout: Path, source_root: Path | None = None,
             vault: Path = VAULT) -> dict:
    projects = manifest(vault)
    key = canonical(project, projects)
    checkout = checkout.expanduser().resolve(strict=True)
    source = (source_root or checkout).expanduser().resolve(strict=True)
    if not checkout.is_dir() or not source.is_dir() or not source.is_relative_to(checkout):
        raise ValueError('source-root-must-be-directory-within-checkout')
    path = state_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path_for(path).open('a+') as handle, exclusive(handle):
        items = bindings(vault, projects)
        entry = {'project': key, 'checkout': str(checkout), 'source_root': str(source)}
        existing = next((i for i in items if i['checkout'] == str(checkout)), None)
        if existing and existing != entry:
            raise ValueError('checkout-already-bound; remove explicitly before changing')
        if not existing:
            items.append(entry)
        atomic_write(path, json.dumps({'version': 1, 'bindings': items}, ensure_ascii=False, indent=2)+'\n')
    return entry


def unregister(checkout: Path, vault: Path = VAULT) -> dict:
    """Explicitly remove a registered checkout binding (including dead paths)."""
    projects = manifest(vault)
    target = os.path.abspath(str(checkout.expanduser()))
    path = state_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path_for(path).open('a+') as handle, exclusive(handle):
        items = bindings(vault, projects)
        kept = [i for i in items if i['checkout'] != target]
        removed = [i for i in items if i['checkout'] == target]
        if not removed:
            raise ValueError('checkout-not-registered:' + target)
        atomic_write(path, json.dumps({'version': 1, 'bindings': kept}, ensure_ascii=False, indent=2)+'\n')
    return {'status': 'ready', 'removed': removed[0]}


def resolve(project: str | None = None, root: Path | None = None, cwd: Path | None = None,
            vault: Path = VAULT) -> dict:
    projects = manifest(vault)
    items = bindings(vault, projects)
    location = (cwd or Path.cwd()).resolve()
    key = canonical(project, projects) if project else None
    selected = None
    if root is not None:
        absolute = str(root.expanduser().resolve())
        candidates = [i for i in items if absolute in (i['checkout'], i['source_root'])]
        if key:
            candidates = [i for i in candidates if i['project'] == key]
        if len(candidates) == 1:
            selected = candidates[0]
            key = selected['project']
        else:
            if key is None:
                raise ValueError('unregistered-or-ambiguous-root')
            return {'project': key, 'status': 'unregistered-root', 'source_root': None,
                    'note_paths': projects[key]['note_paths'], 'aliases': projects[key]['aliases'], 'candidates': []}
    else:
        contained = [i for i in items if location.is_relative_to(Path(i['checkout']))]
        if contained:
            nearest = max(contained, key=lambda i: len(Path(i['checkout']).parts))
            if key is None or key == nearest['project']:
                selected, key = nearest, nearest['project']
        if key is None:
            raise ValueError('project-required; cwd is not registered (kaydet: project_registry.py register --project <kimlik> --checkout <kök>; kimlikler: hybrid-projects.json)')
        candidates = [i for i in items if i['project'] == key]
        if selected is None and len(candidates) == 1:
            selected = candidates[0]
        if selected is None:
            return {'project': key, 'status': 'ambiguous-checkout' if candidates else 'unbound-project',
                    'source_root': None, 'note_paths': projects[key]['note_paths'], 'aliases': projects[key]['aliases'], 'candidates': candidates}
    source = Path(selected['source_root'])
    checkout = Path(selected['checkout'])
    valid = source.is_dir() and checkout.is_dir() and source.resolve() == source and checkout.resolve() == checkout
    return {'project': key, 'status': 'ready' if valid else 'missing-or-moved-checkout',
            'source_root': str(source) if valid else None, 'checkout': str(checkout),
            'note_paths': projects[key]['note_paths'], 'aliases': projects[key]['aliases'], 'candidates': [selected]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('register')
    add.add_argument('--project', required=True)
    add.add_argument('--checkout', type=Path, required=True)
    add.add_argument('--source-root', type=Path)
    remove = commands.add_parser('unregister')
    remove.add_argument('--checkout', type=Path, required=True)
    commands.add_parser('list')
    route = commands.add_parser('resolve')
    route.add_argument('--project')
    route.add_argument('--root', type=Path)
    route.add_argument('--cwd', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'register':
            result = register(args.project, args.checkout, args.source_root)
        elif args.command == 'unregister':
            result = unregister(args.checkout)
        elif args.command == 'list':
            projects = manifest(VAULT)
            result = {'projects': projects, 'bindings': bindings(VAULT, projects)}
        else:
            result = resolve(args.project, args.root, args.cwd)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result.get('status', 'ready') != 'ready' else 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
