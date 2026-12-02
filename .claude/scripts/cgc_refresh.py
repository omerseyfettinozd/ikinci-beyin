"""Explicit bounded CGC candidate refresh; the default Graphify index is untouched."""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

import _process_budget as budget
import code_graph as cg
import graph_backend_contract as gb
import project_registry as pr
from _portalock import exclusive


def preserve_corrupt(path: Path, data: bytes) -> Path:
    backup = path.with_name(path.stem+'.'+hashlib.sha256(data).hexdigest()[:12]+'.corrupt.json')
    if backup.exists():
        if backup.is_symlink() or backup.read_bytes() != data:
            raise ValueError('corrupt-evidence-path-conflict')
        return backup
    fd, temporary = tempfile.mkstemp(prefix='.'+backup.name, dir=backup.parent)
    try:
        with os.fdopen(fd, 'wb') as saved:
            saved.write(data)
            saved.flush()
            os.fsync(saved.fileno())
        os.replace(temporary, backup)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return backup


def refresh(project: str, root: Path, python: Path, vault: Path = pr.VAULT, *,
            max_files: int = 1000, max_bytes: int = 20*1024**2, timeout: float = 120,
            max_rss_bytes: int = 1024**3, max_export_bytes: int = 32*1024**2,
            cooldown: int = 30, retry: bool = False, force: bool = False) -> dict:
    if (not 1 <= max_files <= 10000 or not 1 <= max_bytes <= 100*1024**2
            or not 0 < timeout <= 300 or not 0 < max_rss_bytes <= 4*1024**3
            or not 1 <= max_export_bytes <= 128*1024**2 or not 0 <= cooldown <= 300):
        raise ValueError('invalid-cgc-refresh-budget')
    root = root.resolve(strict=True)
    # Resolving a venv's python symlink loses pyvenv.cfg and its CGC packages.
    python = python.expanduser().absolute()
    if not root.is_dir() or not python.is_file():
        raise ValueError('invalid-cgc-runtime-or-root')
    project = cg.project_key(project)
    destination = gb.candidate_path(project, root, vault)
    destination.parent.mkdir(parents=True, exist_ok=True)
    attempt = destination.with_suffix('.refresh.json')
    base = {'project': project, 'root': str(root), 'backend': 'codegraphcontext',
            'default_changed': False}
    with destination.with_suffix('.refresh.lock').open('a+') as handle, exclusive(handle, blocking=False) as held:
        if not held:
            return dict(base, status='busy')
        if destination.is_symlink() or attempt.is_symlink():
            raise ValueError('unsafe-cgc-state-symlink')
        before = destination.read_bytes() if destination.exists() else None
        invalid = False
        try:
            current = gb.load(project, root, 'codegraphcontext', vault)
            if not force and cg.freshness(current)['fresh']:
                return dict(base, status='fresh', backend_run=False)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            invalid = True
        try:
            previous = json.loads(attempt.read_text())
            if (not isinstance(previous, dict) or type(previous.get('attempt_at')) not in (float, int)
                    or previous.get('status') not in {'running', 'updated', 'failed'}):
                raise ValueError('invalid-cgc-refresh-journal; preserved; repair explicitly')
            saved_identity = previous.get('process_identity')
            if saved_identity is not None and (not isinstance(saved_identity, dict)
                    or type(saved_identity.get('pid')) is not int or saved_identity['pid'] <= 0
                    or not isinstance(saved_identity.get('start_ticks'), str)
                    or not saved_identity['start_ticks'].isdecimal()):
                raise ValueError('invalid-cgc-process-identity')
        except FileNotFoundError:
            previous = {}
        except (ValueError, TypeError, KeyError) as exc:
            preserve_corrupt(attempt, attempt.read_bytes())
            raise ValueError('invalid-cgc-refresh-journal; preserved; repair explicitly') from exc
        # A running journal alone is not evidence that its subprocess stopped.
        # Recover only when the saved process identity is no longer live.
        identity = previous.get('process_identity') if previous.get('status') == 'running' else None
        if previous.get('status') == 'running' and not identity:
            return dict(base, status='attention', notice='Running journal has no verifiable process identity; inspect and repair explicitly before retrying.')
        if identity:
            try:
                fields = (Path('/proc')/str(identity['pid'])/'stat').read_text().rsplit(')', 1)[1].split()
                if fields[0] != 'Z' and fields[19] == identity['start_ticks']:
                    return dict(base, status='busy', notice='Previous owned backend identity is still live.')
            except FileNotFoundError:
                pass
            if budget.group_rss_bytes(identity['pid']) > 0:
                return dict(base, status='busy', notice='Previous backend process group still has live workers.')
        files = cg.inventory(root)
        if not files or len(files) > max_files:
            raise ValueError('cgc-source-file-budget-exceeded-or-empty')
        fingerprint = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        if (not retry and previous.get('status') == 'failed' and previous.get('fingerprint') == fingerprint
                and time.time()-previous['attempt_at'] < cooldown):
            return dict(base, status='cooldown', backend_run=False)
        if invalid and before is not None:
            preserve_corrupt(destination, before)
        record = {'attempt_at': time.time(), 'fingerprint': fingerprint, 'status': 'running',
                  'recovered_terminal_attempt': previous.get('status') == 'running'}
        cg.atomic_json(attempt, record)
        execution = None
        try:
            # Only our own terminal attempt's disposable directory is removed.
            prior_work = previous.get('work_directory')
            prefix = 'cgc-'+destination.stem+'-'
            if prior_work and Path(prior_work).name == prior_work and prior_work.startswith(prefix):
                abandoned = destination.parent/prior_work
                if abandoned.is_dir() and not abandoned.is_symlink():
                    shutil.rmtree(abandoned)
            with tempfile.TemporaryDirectory(dir=destination.parent, prefix=prefix) as temp:
                work = Path(temp)
                snapshot = work/'snapshot'
                snapshot.mkdir()
                state = work/'runtime'
                state.mkdir()
                record['work_directory'] = work.name
                cg.atomic_json(attempt, record)
                total = 0
                for relative, digest in files.items():
                    source = root/relative
                    if source.is_symlink() or not source.resolve().is_relative_to(root):
                        raise ValueError('source-changed-during-cgc-snapshot')
                    with source.open('rb') as source_handle:
                        data = source_handle.read(cg.MAX_FILE_SIZE+1)
                    total += len(data)
                    if total > max_bytes:
                        raise ValueError('cgc-source-byte-budget-exceeded')
                    if hashlib.sha256(data).hexdigest() != digest:
                        raise ValueError('source-changed-during-cgc-snapshot')
                    copied = snapshot/relative
                    copied.parent.mkdir(parents=True, exist_ok=True)
                    copied.write_bytes(data)
                export = work/'export.json'
                def started(process):
                    fields = (Path('/proc')/str(process.pid)/'stat').read_text().rsplit(')', 1)[1].split()
                    record['process_identity'] = {'pid': process.pid, 'start_ticks': fields[19]}
                    cg.atomic_json(attempt, record)
                execution = budget.run([str(python), str(Path(__file__).with_name('cgc_worker.py')),
                    '--snapshot', str(snapshot), '--state', str(state), '--output', str(export)],
                    cwd=work, timeout=timeout, max_rss_bytes=max_rss_bytes, on_start=started)
                if execution['status'] != 'passed':
                    raise ValueError('cgc-backend-'+execution['status']+': '+execution.get('stderr', '')[-1500:])
                if export.is_symlink() or not export.is_file() or export.stat().st_size > max_export_bytes:
                    raise ValueError('cgc-export-missing-or-budget-exceeded')
                with export.open('rb') as exported:
                    raw = exported.read(max_export_bytes+1)
                if len(raw) > max_export_bytes:
                    raise ValueError('cgc-export-budget-exceeded')
                payload = json.loads(raw)
                if cg.inventory(snapshot) != files or cg.inventory(root) != files:
                    raise ValueError('source-changed-during-cgc-build')
                graph = cg.validate_graph(payload['graph'], files)
                metadata = {'contract': 1, 'schema': 1, 'project': project, 'root': str(root),
                    'backend': 'codegraphcontext', 'engine': 'tree-sitter', 'files': files,
                    'backend_version': payload['backend_version'], 'backend_revision': payload['backend_revision'],
                    'built_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                    'relationship_claim_verified': False, 'node_count': len(graph['nodes']),
                    'edge_count': len(graph['edges']), 'skipped': payload['skipped'],
                    'coverage_scope': 'CGC File/Function/Class and CALLS/HEURISTIC_CALLS only; unsupported inputs may be omitted; no semantic completeness',
                    'resource_controls': {'workers': 2, 'query_threads': 2, 'buffer_pool_mb': 512,
                        'max_rss_bytes': max_rss_bytes, 'timeout_seconds': timeout},
                    'execution': {k: v for k, v in execution.items() if k not in {'stdout', 'stderr'}}}
                gb.publish({'metadata': metadata, 'graph': graph}, project, root, vault)
                record['status'] = 'updated'
                result = dict(base, status='updated', source_files=len(files),
                              nodes=metadata['node_count'], edges=metadata['edge_count'])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            record.update(status='failed', error=str(exc))
            result = dict(base, status='failed', error=str(exc),
                prior_index_unchanged=(destination.read_bytes() if destination.exists() else None) == before)
        if execution:
            result['execution'] = {k: v for k, v in execution.items() if k not in {'stdout', 'stderr'}}
        cg.atomic_json(attempt, record)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--python', type=Path, required=True, help='Existing CGC runtime; no automatic installation')
    parser.add_argument('--vault', type=Path, default=pr.VAULT)
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--retry', action='store_true')
    args = parser.parse_args()
    try:
        route = pr.resolve(args.project, args.root, vault=args.vault)
        if route['status'] != 'ready':
            result = {'status': route['status'], 'routing': route}
        else:
            result = refresh(route['project'], Path(route['source_root']), args.python,
                             args.vault, force=args.force, retry=args.retry)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['status'] in {'updated', 'fresh'} else 2
    except (OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
