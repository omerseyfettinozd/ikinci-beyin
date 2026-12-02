"""Select the latest project/checkout handoff; preserve old records as history."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import project_registry as pr
import task_records as tr


def safe_record_path(path: Path, vault: Path) -> None:
    """Reject every linked component, including the checkout record directory."""
    relative = path.relative_to(vault)
    current = vault
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError('unsafe-record-path')
    if not path.resolve().is_relative_to(vault):
        raise ValueError('record-path-outside-vault')


def record_time(data: dict) -> dt.datetime:
    stamp = dt.datetime.fromisoformat(data['generated'])
    if stamp.tzinfo is None or stamp > dt.datetime.now(dt.timezone.utc):
        raise ValueError('invalid-record-time')
    return stamp


def record_identity(data: dict, kind: str, task_id: str, project: str, root: Path) -> None:
    if (not isinstance(task_id, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', task_id)
            or data.get('kind') != kind or data.get('task_id') != task_id
            or data.get('checkout') != str(root) or data.get('project') != project):
        raise ValueError('record-identity-mismatch')


def select(project: str, vault: Path, checkout: Path | None = None) -> dict:
    try:
        vault = vault.resolve(strict=True)
        route = pr.resolve(project, root=checkout, vault=vault)
    except (OSError, ValueError):
        return {'status':'unknown', 'notice':'No registered project/checkout handoff context.'}
    if route['status'] != 'ready':
        return {'status':route['status'], 'notice':'Select an explicit registered checkout; no handoff borrowed.'}
    rows, rejected, historical = [], [], []
    root = Path(route['checkout'])
    directory = vault/'300-Projects/Agent-Tasks'/route['project']
    expected_directory = directory/hashlib.sha256(str(root).encode()).hexdigest()[:16]
    for path in sorted(directory.glob('*/*.handoff.json')):
        try:
            if path.parent != expected_directory:
                raise ValueError('record-directory-mismatch')
            safe_record_path(path, vault)
            data = tr.read_record(path, preserve_corrupt=False)
            record_identity(data, 'handoff', path.name[:-len('.handoff.json')], route['project'], root)
            stamp = record_time(data)
            result_id = data['result_id']
            if not isinstance(result_id, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', result_id):
                raise ValueError('invalid-result-id')
            result_path = path.parent/(data['result_id']+'.result.json')
            safe_record_path(result_path, vault)
            result = tr.read_record(result_path, preserve_corrupt=False)
            record_identity(result, 'result', result_id, route['project'], root)
            if record_time(result) > stamp:
                raise ValueError('result-newer-than-handoff')
            try:
                tr.source_evidence(root, data['source_files'])
                tr.source_evidence(root, result['source_files'])
            except (OSError, ValueError):
                historical.append((stamp, path.as_posix(), data)); continue
            rows.append((stamp, path.as_posix(), data))
        except (OSError, ValueError, KeyError, TypeError):
            rejected.append(path.name)
    if rows:
        _, path, data = max(rows, key=lambda item:(item[0],item[1]))
        return {'status':'source-bound-record', 'project':route['project'], 'checkout':str(root),
                'path':path, 'record':data, 'rejected':rejected, 'claim_verified':False}
    if historical:
        _, path, data = max(historical, key=lambda item:(item[0],item[1]))
        return {'status':'historical-source-mismatch', 'project':route['project'], 'checkout':str(root),
                'path':path, 'record':data, 'rejected':rejected, 'claim_verified':False,
                'notice':'Recorded source changed; revalidate before resuming the historical next action.'}
    # Legacy bridge records are observations, without source-bound acceptance.
    history = vault/'.claude/scripts/.state/handoffs'
    legacy = list(history.glob('*.json'))
    current = vault/'.claude/scripts/.state/session-handoff.json'
    if current.is_file(): legacy.append(current)
    for path in legacy:
        try:
            safe_record_path(path, vault)
            if path.is_symlink() or path.stat().st_size > tr.MAX_BYTES: continue
            data=json.loads(path.read_text())
            if pr.canonical(data['project'],pr.manifest(vault)) != route['project'] or data.get('project_path') != str(root):continue
            stamp=dt.datetime.fromisoformat(data['timestamp'])
            if stamp.tzinfo is None or stamp>dt.datetime.now(dt.timezone.utc):continue
            rows.append((stamp,path.as_posix(),data))
        except (OSError,ValueError,KeyError,TypeError):continue
    if rows:
        _,path,data=max(rows,key=lambda item:(item[0],item[1]))
        return {'status':'legacy-unverified', 'project':route['project'],'checkout':str(root),
                'path':path,'record':data,'claim_verified':False,'rejected':rejected}
    return {'status':'unknown','notice':'No current source-bound handoff for selected checkout.', 'rejected':rejected}


def summary(project: str, vault: Path, max_lines: int = 25, checkout: Path | None = None) -> str:
    selected=select(project,vault,checkout)
    record=selected.get('record')
    if not record:return selected['notice'] if 'notice' in selected else selected['status']
    text=(f"Project: {selected['project']}\nCheckout: {selected['checkout']}\n"
          f"Handoff status: {selected['status']}; claims remain unverified\n"
          f"Recorded: {record.get('generated',record.get('timestamp'))}\n"
          +'Recorded observations (decisions, actions and acceptance limits are attributed claims):\n'
          +record['summary']+'\nNext: '+record.get('next_action','unknown')
          +'\n'+selected.get('notice',''))
    return '\n'.join(text.splitlines()[:max_lines])
