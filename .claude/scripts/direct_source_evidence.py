"""Bounded lexical live-source witnesses when a graph cannot supply context.

No indexing, inferred edges, symbol resolution, or semantic claim verification.
Only caller input selects candidates; every returned SHA covers the full bytes read.
"""
from __future__ import annotations

import hashlib
import ast
import os
import stat
import time
from pathlib import Path

import code_graph as cg
import memory_search as ms

BUDGETS = {'max_files': 400, 'max_entries': 10000, 'max_bytes': 16_000_000,
           'max_file_bytes': 1_000_000, 'max_seconds': 0.4,
           'max_windows': 3, 'max_lines': 80, 'max_chars': 12000}


def _literal_definitions(data: bytes, relative: str, window: dict, deadline: float) -> tuple[list[dict], str]:
    """Same-file spelling associations only, never a Python binding/call graph."""
    if Path(relative).suffix.lower() != '.py' and cg.shebang_extension(data) != '.py':
        return [], 'not-python'
    if time.monotonic() >= deadline:
        return [], 'time-budget-exhausted'
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return [], 'unparseable-python'
    definitions = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            definitions.setdefault(node.name, []).append(node.lineno)
    calls = []
    visible_lines = window['text'].splitlines()
    for node in ast.walk(tree):
        if time.monotonic() >= deadline:
            return [], 'time-budget-exhausted'
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and window['start_line'] <= node.lineno <= window['end_line']):
            visible = visible_lines[node.lineno-window['start_line']].encode('utf-8')
            # AST offsets use the parser's UTF-8 source, whereas the displayed
            # bytes may contain replacement characters or normalized names.
            # Authorize only the exact spelling actually visible at this span.
            if visible[node.func.col_offset:node.func.end_col_offset] != node.func.id.encode('utf-8'):
                continue
            calls.append((abs(node.lineno-window['matched_line']), node.lineno,
                          node.col_offset, node.func.id))
    candidates = []; seen = set()
    for _, call_line, _, name in sorted(calls):
        for definition_line in definitions.get(name, []):
            if window['start_line'] <= definition_line <= window['end_line'] or (name, definition_line) in seen:
                continue
            seen.add((name, definition_line))
            candidates.append({'literal_name': name, 'source_call_line': call_line,
                               'definition_line': definition_line, 'binding_verified': False,
                               'association_type': 'same-file-literal-definition-candidate'})
    return candidates, 'parsed-current-bytes'


def _read(root: Path, relative: str, maximum: int) -> bytes:
    """Open each component without following links, including directory links."""
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(p in {'..', '.', ''} for p in parts):
        raise ValueError('unsafe-source-path')
    # No fallback to a weaker symlink policy on platforms without openat.
    if os.open not in os.supports_dir_fd or not hasattr(os, 'O_NOFOLLOW'):
        raise OSError('safe-source-open-unavailable')
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = following
        source_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source_fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('source-not-regular-file')
            if info.st_size > maximum:
                raise ValueError('source-file-budget-exceeded')
            data = handle.read(maximum + 1)
            if len(data) > maximum:
                raise ValueError('source-file-budget-exceeded')
            return data
    finally:
        os.close(fd)


def retrieve(root: Path | None, query: str, symbol: str, file: str | None = None,
             *, budgets: dict | None = None) -> dict:
    limits = dict(BUDGETS); limits.update(budgets or {})
    output = {'status': 'unavailable', 'windows': [], 'budgets': limits,
              'files_read': 0, 'files_attempted': 0, 'entries_seen': 0, 'bytes_read': 0,
              'time_budget_policy': 'cooperative checks between files and AST nodes; one bounded file/parse may overrun',
              'budget_exhausted': [], 'selection_policy': 'caller-input-lexical-v1',
              'claim_verified': False, 'relationships_inferred': False,
              'notice': 'Literal current source witnesses only; lexical absence is not proof of absence. '
                        'No semantic correctness, call edge, or whole-function completeness claim.'}
    if root is None:
        output['reason'] = 'selected-root-required'; return output
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        output['reason'] = 'unsafe-or-missing-root'; return output
    root = root.resolve(strict=True)
    terms = ms.query_terms(query, sentence=True)
    literal = symbol.strip()
    started = time.monotonic(); candidates = []

    def exhausted():
        for key, used in [('max_files', output['files_attempted']), ('max_entries', output['entries_seen']),
                          ('max_bytes', output['bytes_read']), ('max_seconds', time.monotonic()-started)]:
            if used >= limits[key]:
                if key not in output['budget_exhausted']: output['budget_exhausted'].append(key)
        return bool(output['budget_exhausted'])

    def paths():
        if file:
            yield file; return
        for directory, dirs, files in os.walk(root, followlinks=False):
            # Bound directory traversal too; skipped entries still consume budget.
            output['entries_seen'] += len(dirs)+len(files)
            if exhausted(): return
            dirs[:] = sorted(d for d in dirs if d not in cg.GRAPH_SKIP_DIRS
                             and not d.startswith(('.', 'build-', 'build_'))
                             and not (Path(directory)/d).is_symlink())
            for name in sorted(files):
                if exhausted(): return
                path = Path(directory)/name
                if name.startswith('.') or (path.suffix and path.suffix.lower() not in cg.SUPPORTED_EXTENSIONS): continue
                yield path.relative_to(root).as_posix()

    for relative in paths():
        if exhausted(): break
        # Explicit file is still a source file, never a private state/config read.
        parts = Path(relative).parts
        hidden = [part for part in parts[:-1] if part.startswith('.')]
        authored_scripts = len(parts) >= 3 and parts[:2] == ('.claude','scripts') and hidden == ['.claude']
        if ('.state' in parts or '.git' in parts or (hidden and not authored_scripts)
                or Path(relative).name.startswith('.')
                or (Path(relative).suffix and Path(relative).suffix.lower() not in cg.SUPPORTED_EXTENSIONS)):
            output['reason'] = 'unsupported-source-path'; continue
        try:
            maximum = min(limits['max_file_bytes'], limits['max_bytes']-output['bytes_read'])
            output['files_attempted'] += 1
            data = _read(root, relative, maximum)
        except (OSError, ValueError) as exc:
            if file: output['reason'] = str(exc)
            continue
        output['files_read'] += 1; output['bytes_read'] += len(data)
        if b'\x00' in data or (not Path(relative).suffix and not cg.shebang_extension(data)): continue
        body = data.decode('utf-8', errors='replace'); lines = body.splitlines()
        normalized = [ms.normalize(line) for line in lines]
        ranked = []
        for index, (line, norm) in enumerate(zip(lines, normalized)):
            exact = bool(literal and literal in line)
            overlap = sum(term in norm for term in terms)
            if exact or overlap: ranked.append((exact, overlap, -index, index))
        if not ranked: continue
        best = max(ranked)
        candidates.append((best[:3], relative, data, lines, best[3]))
    remaining = limits['max_chars']
    ordered = sorted(candidates, key=lambda item: (tuple(-int(v) for v in item[0]), item[1]))

    def append_window(candidate, match, association=None):
        nonlocal remaining
        _, relative, data, lines, _ = candidate
        start = max(0, match-10); selected = lines[start:start+limits['max_lines']]
        text = '\n'.join(selected)[:remaining]
        if not text or len(output['windows']) >= limits['max_windows']: return False
        window = {'source': str(root/relative), 'source_file': relative,
            'start_line': start+1, 'end_line': start+len(text.splitlines()),
            'matched_line': match+1, 'text': text, 'sha256': hashlib.sha256(data).hexdigest(),
            'evidence_type': 'current-source-window', 'claim_verified': False,
            'truncated': start > 0 or start+len(text.splitlines()) < len(lines),
            'notice': output['notice']}
        if association:
            window['literal_association'] = association
            window['notice'] += ' Same-file matching definition is a literal association candidate; '
            window['notice'] += 'shadowing, reassignment and dynamic dispatch leave the runtime target unknown.'
            window['notice'] += ' Only exact visible identifier spellings are expanded; '
            window['notice'] += 'decoding or Unicode normalization mismatches remain unresolved.'
        output['windows'].append(window)
        remaining -= len(text)
        return True

    if ordered and append_window(ordered[0], ordered[0][4]):
        primary = ordered[0]
        associations, ast_status = _literal_definitions(primary[2], primary[1], output['windows'][0],
                                                       started+limits['max_seconds'])
        output['definition_expansion'] = {'status': ast_status, 'candidate_count': len(associations),
                                          'policy': 'primary-window-call-name-to-top-level-same-file-definition',
                                          'binding_verified': False, 'additional_files_read': 0}
        output['definition_expansion']['windows_added'] = 0
        if ast_status == 'time-budget-exhausted' and 'max_seconds' not in output['budget_exhausted']:
            output['budget_exhausted'].append('max_seconds')
        for association in associations:
            definition_line = association['definition_line']
            if any(w['source_file'] == primary[1] and w['start_line'] <= definition_line <= w['end_line']
                   for w in output['windows']):
                continue
            if not append_window(primary, definition_line-1, association): break
            output['definition_expansion']['windows_added'] += 1
        for candidate in ordered[1:]:
            if not append_window(candidate, candidate[4]): break
    output['elapsed_seconds'] = time.monotonic()-started
    output['candidate_count'] = len(candidates)
    output['status'] = 'limited' if output['windows'] else 'no-lexical-match'
    return output
