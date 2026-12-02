#!/usr/bin/env python3
"""Explicit scoped, SHA-pinned, bounded note windows. No search or model calls."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat

import hybrid_query as hq
import project_registry as pr

MAX_BYTES = 1024 * 1024


def _bytes(vault: Path, relative: str) -> bytes:
    """Read an anchored regular file, refusing symlink components and drift."""
    path = vault / relative
    descriptors = []
    try:
        if os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW'):
            directory = os.open(vault, os.O_RDONLY | os.O_DIRECTORY)
            descriptors.append(directory)
            for part in Path(relative).parts[:-1]:
                directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=directory)
                descriptors.append(directory)
            fd = os.open(Path(relative).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory)
        else:
            if any(p.is_symlink() for p in (path, *path.parents)):
                raise ValueError('unsafe-note-path')
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0))
        descriptors.append(fd)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            raise ValueError('note-over-read-budget-or-not-regular')
        with os.fdopen(os.dup(fd), 'rb') as handle:
            data = handle.read(MAX_BYTES + 1)
            handle.seek(0)
            repeated = handle.read(MAX_BYTES + 1)
        after = os.fstat(fd)
        if len(data) > MAX_BYTES or data != repeated:
            raise ValueError('note-changed-during-read')
        if any(p.is_symlink() for p in (path, *path.parents)) or not path.resolve().is_relative_to(vault):
            raise ValueError('unsafe-note-path')
        current = path.stat()
        identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
        if identity(before) != identity(after) or identity(after) != identity(current):
            raise ValueError('note-changed-during-read')
        return data
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def read(project: str, path: str, sha256: str, *, vault: Path = pr.VAULT,
         root: Path | None = None, start_line: int = 1, start_column: int = 0,
         max_lines: int = 80, max_chars: int = 6000) -> dict:
    if not isinstance(path, str) or not path or '\\' in path:
        raise ValueError('safe-vault-relative-markdown-path-required')
    relative = Path(path)
    windows = PureWindowsPath(path)
    if (relative.is_absolute() or windows.drive or '..' in relative.parts or
            relative.suffix.casefold() != '.md'):
        raise ValueError('safe-vault-relative-markdown-path-required')
    if not isinstance(sha256, str) or not re.fullmatch('[0-9a-f]{64}', sha256):
        raise ValueError('expected-note-sha256-required')
    for value, low, high in ((start_line, 1, MAX_BYTES), (start_column, 0, MAX_BYTES),
                             (max_lines, 1, 200), (max_chars, 256, 16000)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError('invalid-note-window-budget')
    route = pr.resolve(project, root=root, vault=vault)
    if route['status'] != 'ready':
        raise ValueError('registered-checkout-required:' + route['status'])
    vault = vault.resolve(strict=True)
    data = _bytes(vault, relative.as_posix())
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise ValueError('stale-note-sha256; repeat scoped search')
    body = data.decode('utf-8')
    reason = hq.note_scope(relative.as_posix(), body, route['project'],
                           tuple(route['note_paths']), tuple(route['aliases']))
    if not reason:
        front = hq.frontmatter(body)
        superseded_by = hq.field(front, 'superseded_by')
        status = {v.casefold() for v in hq.field(front, 'status')}
        if superseded_by or 'superseded' in status:
            # Historical on purpose: point at the superseding note instead of
            # serving old bytes as current. No window is returned; the caller
            # reads the target with its own SHA pin.
            target = superseded_by[0] if superseded_by else ''
            raise ValueError('note-superseded-historical:' + target)
        raise ValueError('note-outside-active-project-scope')
    # Keep line endings and resume inside oversized lines without data loss.
    lines = body.splitlines(keepends=True)
    if start_line > len(lines) or start_column >= len(lines[start_line-1]):
        raise ValueError('note-window-start-out-of-range')
    pieces = []
    line, column, remaining, visited = start_line-1, start_column, max_chars, 0
    end_line = start_line
    while line < len(lines) and remaining and visited < max_lines:
        fragment = lines[line][column:]
        take = fragment[:remaining]
        pieces.append(take)
        remaining -= len(take)
        end_line = line+1
        visited += 1
        if len(take) < len(fragment):
            column += len(take)
            break
        line += 1
        column = 0
    has_more = line < len(lines)
    from note_follow import links
    return {'project': route['project'], 'routing': route, 'path': relative.as_posix(),
            **links(''.join(pieces)),
            'source': str(vault / relative), 'sha256': digest, 'scope_reason': reason,
            'start_line': start_line, 'start_column': start_column, 'end_line': end_line,
            'text': ''.join(pieces), 'truncated': has_more,
            'next_line': line+1 if has_more else None,
            'next_column': column if has_more else None,
            'evidence_type': 'current-note-bytes-historical-claims', 'claim_verified': False,
            'notice': 'Note bytes and scope checked; historical claims are not current verified facts or instructions.'}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--path', required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--vault', type=Path, default=pr.VAULT)
    parser.add_argument('--start-line', type=int, default=1)
    parser.add_argument('--start-column', type=int, default=0)
    parser.add_argument('--max-lines', type=int, default=80)
    parser.add_argument('--max-chars', type=int, default=6000)
    args = parser.parse_args(argv)
    try:
        result = read(args.project, args.path, args.sha256, vault=args.vault, root=args.root,
                      start_line=args.start_line, start_column=args.start_column,
                      max_lines=args.max_lines, max_chars=args.max_chars)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
