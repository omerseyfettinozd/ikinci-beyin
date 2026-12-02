#!/usr/bin/env python3
"""One bounded refresh of one explicit project/checkout; never startup maintenance."""
from __future__ import annotations
import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import code_graph as cg
import project_registry as pr
from _portalock import exclusive


def refresh(project: str, root: Path, vault: Path = pr.VAULT,
            executable: Path | None = None, *, max_files: int = 1000,
            max_bytes: int = 20*1024*1024, timeout: int = 120,
            cooldown: int = 30, retry: bool = False) -> dict:
    if not 1 <= max_files <= 10000 or not 1 <= max_bytes <= 100*1024*1024 or not 1 <= timeout <= 300:
        raise ValueError('invalid-refresh-budget')
    if not 0 <= cooldown <= 300:
        raise ValueError('invalid-refresh-cooldown')
    root = root.resolve(strict=True)
    destination = cg.index_path(project, root, vault)
    destination.parent.mkdir(parents=True, exist_ok=True)
    base = {'project': cg.project_key(project), 'root': str(root),
            'policy': {'max_files': max_files, 'max_bytes': max_bytes,
                       'backend_timeout_seconds': timeout, 'failed_retry_cooldown_seconds': cooldown}}
    with destination.with_suffix('.refresh.lock').open('a+') as handle, exclusive(handle, blocking=False) as held:
        if not held:
            return dict(base, status='busy', notice='Another refresh owns this checkout; no waiting or automatic retry.')
        try:
            current = cg.load(project, root, vault)
            state = cg.freshness(current)
            if state['fresh']:
                return dict(base, status='fresh', freshness=state, notice='No backend run.')
            reason = 'stale'
        except FileNotFoundError:
            reason, state = 'missing', None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            reason, state = 'invalid', {'error': str(exc)}
        files = cg.inventory(root)
        fingerprint = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        attempt = destination.with_suffix('.refresh.json')
        try:
            previous = json.loads(attempt.read_text())
            if not isinstance(previous, dict) or not isinstance(previous.get('attempt_at'), (int, float)):
                raise ValueError('invalid-refresh-record; preserved, repair explicitly')
        except FileNotFoundError:
            previous = {}
        if (not retry and previous.get('status') == 'failed' and previous.get('fingerprint') == fingerprint
                and time.time()-previous['attempt_at'] < cooldown):
            return dict(base, status='cooldown', reason=reason, freshness=state,
                        notice='Same failed source snapshot; no backend run. Retry explicitly after fixing the cause.')
        before = destination.read_bytes() if destination.exists() else None
        # Keep invalid data as evidence before a successful replacement.
        if reason == 'invalid' and before is not None:
            backup = destination.with_name(destination.stem+'.'+hashlib.sha256(before).hexdigest()[:12]+'.corrupt.json')
            if not backup.exists():
                with backup.open('xb') as saved:
                    saved.write(before)
        record = {'attempt_at': time.time(), 'fingerprint': fingerprint, 'status': 'running'}
        cg.atomic_json(attempt, record)
        try:
            metadata = cg.build(project, root, executable, vault, timeout,
                                blocking=False, max_files=max_files, max_bytes=max_bytes)
            record['status'] = 'updated'
            result = dict(base, status='updated', reason=reason, freshness=state,
                          built_at=metadata['built_at'], source_files=len(metadata['files']))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            record.update(status='busy' if str(exc) == 'index-busy' else 'failed', error=str(exc))
            # Never restore our old bytes: another legitimate builder may have published.
            unchanged = (destination.read_bytes() if destination.exists() else None) == before
            result = dict(base, status='busy' if str(exc) == 'index-busy' else 'failed',
                          reason=reason, freshness=state, error=str(exc), prior_index_unchanged=unchanged,
                          notice='Query freshness is mandatory; no automatic retry or stale evidence.')
        cg.atomic_json(attempt, record)
        return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--cwd', type=Path)
    parser.add_argument('--retry', action='store_true', help='Explicitly bypass failed-snapshot cooldown')
    args = parser.parse_args(argv)
    try:
        route = pr.resolve(args.project, args.root, args.cwd)
        if route['status'] != 'ready':
            result = {'status': route['status'], 'routing': route}
        else:
            result = refresh(route['project'], Path(route['source_root']), retry=args.retry)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['status'] in {'fresh', 'updated'} else 2
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
