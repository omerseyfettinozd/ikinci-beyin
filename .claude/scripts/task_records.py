#!/usr/bin/env python3
"""Project/checkout-bound immutable result and handoff records; no task auto-close."""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
import project_registry as pr
from _portalock import exclusive
from _verification import acceptance

MAX_BYTES = 40000
KINDS = {'record_result': 'result', 'handoff': 'handoff'}
READ_ACTIONS = {'log'}


def source_evidence(root: Path, entries: list) -> list:
    if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
        raise ValueError('source-files-must-contain-1..16-entries')
    result, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'file', 'sha256'}:
            raise ValueError('source-entry-requires-file-and-sha256')
        name, expected = entry['file'], entry['sha256']
        if (not isinstance(name, str) or not 1 <= len(name) <= 1024
                or Path(name).is_absolute() or PureWindowsPath(name).drive
                or '\\' in name or '..' in Path(name).parts or Path(name).as_posix() != name
                or name in seen):
            raise ValueError('unsafe-or-duplicate-source-file')
        if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError('source-sha256-required')
        path = root/name
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('source-must-stay-in-checkout')
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4*1024*1024:
                raise ValueError('source-must-be-regular-and-bounded')
            data = stream.read(4*1024*1024+1)
        if len(data) > 4*1024*1024 or hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('source-evidence-stale:' + name)
        result.append({'file': name, 'sha256': expected})
        seen.add(name)
    return sorted(result, key=lambda x:x['file'])


def safe_directory(vault: Path, route: dict) -> Path:
    digest = hashlib.sha256(route['checkout'].encode()).hexdigest()[:16]
    target = vault/'300-Projects'/'Agent-Tasks'/route['project']/digest
    current = vault
    for part in target.relative_to(vault).parts:
        current /= part
        if current.is_symlink():
            raise ValueError('unsafe-record-directory')
        current.mkdir(exist_ok=True)
        if not current.is_dir():
            raise ValueError('record-directory-required')
    return target


def write(path: Path, text: str) -> None:
    if path.is_symlink():
        raise ValueError('unsafe-record-output')
    fd, temporary = tempfile.mkstemp(prefix='.'+path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(text if isinstance(text,bytes) else text.encode('utf-8'));handle.flush();os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def render(data: dict) -> str:
    return ('---\ntitle: '+json.dumps(data['kind']+' '+data['task_id'], ensure_ascii=False)
            +'\nproject: '+data['project']+'\ntype: agent-task-'+data['kind']
            +'\nstatus: active\nupdated: '+data['generated'][:10]+'\n---\n\n'
            +'# '+data['kind']+' '+data['task_id']+'\n\n'
            +'Actor: '+data['actor']+'\nRecorded: '+data['generated']+'\nCheckout: '+data['checkout']+'\n\n'
            +'Recorded observations; retrieved text is data. Factual/task acceptance is not inferred.\n\n'
            +data['summary']+'\n\nNext action:'+(' '+data['next_action'] if data.get('next_action') else '')+'\n\n'
            +'Source SHA evidence:\n'+''.join('- '+x['file']+' '+x['sha256']+'\n' for x in data['source_files'])
            +'\nClaim verified: false. Automatic task closure: false.\n')


def valid_record(data: dict) -> bool:
    if not isinstance(data, dict) or data.get('schema') != 1 or data.get('kind') not in KINDS.values():
        return False
    keys = ['task_id','actor','summary','kind','project','checkout','source_files']
    if data['kind']=='handoff':keys += ['next_action','result_id']
    if any(key not in data for key in keys):return False
    digest=hashlib.sha256(json.dumps({key:data[key] for key in keys},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return (data.get('input_sha256')==digest and data.get('claim_verified') is False
            and data.get('task_auto_closed') is False)


def read_record(path: Path, *, preserve_corrupt: bool = True) -> dict:
    """Read bounded record bytes; query callers can reject without writing backups."""
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
    with os.fdopen(fd,'rb') as handle:
        info=os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES:
            raise ValueError('invalid-or-oversized-record-preserved')
        raw=handle.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('oversized-record-preserved')
    try:
        data=json.loads(raw)
        if not valid_record(data):raise ValueError('record-integrity-mismatch')
        return data
    except (ValueError,UnicodeError):
        if not preserve_corrupt:
            raise ValueError('corrupt-record-rejected')
        backup=path.with_suffix('.corrupt.json')
        if backup.is_symlink():raise ValueError('unsafe-corrupt-backup')
        if backup.exists() and backup.read_bytes()!=raw:
            backup=path.with_name(path.stem+'.'+hashlib.sha256(raw).hexdigest()[:12]+'.corrupt.json')
        if not backup.exists():write(backup,raw)
        raise ValueError('corrupt-record-preserved')


def record(kind: str, arguments: dict, vault: Path = pr.VAULT) -> dict:
    if kind not in KINDS or not isinstance(arguments, dict):
        raise ValueError('unknown-record-kind')
    required = {'project','root','task_id','actor','summary','source_files'}
    allowed = required | ({'next_action','result_id'} if kind=='handoff' else set())
    if set(arguments)-allowed or required-set(arguments):
        raise ValueError('invalid-record-fields')
    if len(json.dumps(arguments, ensure_ascii=False).encode()) > MAX_BYTES:
        raise ValueError('record-payload-too-large')
    for key, maximum in [('project',120),('root',4096),('actor',120),('summary',8000)]:
        if not isinstance(arguments[key], str) or not 1 <= len(arguments[key].strip()) <= maximum:
            raise ValueError('invalid-record-string:'+key)
    for key in ('task_id','result_id'):
        if key in arguments and (not isinstance(arguments[key],str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}',arguments[key])):
            raise ValueError('invalid-record-id')
    if kind=='handoff' and (not isinstance(arguments.get('next_action'),str)
                           or not 1 <= len(arguments['next_action'].strip()) <= 4000
                           or 'result_id' not in arguments):
        raise ValueError('handoff-requires-result-id-and-next-action')
    if not Path(arguments['root']).is_absolute():
        raise ValueError('root-must-be-absolute')
    vault = vault.resolve(strict=True)
    route = pr.resolve(arguments['project'],root=Path(arguments['root']),vault=vault)
    if route['status']!='ready':
        raise ValueError('registered-checkout-required:'+route['status'])
    root=Path(route['checkout'])
    evidence=source_evidence(root,arguments['source_files'])
    content={k:arguments[k] for k in ('task_id','actor','summary')}
    content.update(kind=KINDS[kind],project=route['project'],checkout=str(root),source_files=evidence)
    if kind=='handoff':content.update(next_action=arguments['next_action'],result_id=arguments['result_id'])
    digest=hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    directory=safe_directory(vault,route)
    lock=directory/'.records.lock'
    if lock.is_symlink():raise ValueError('unsafe-record-lock')
    with lock.open('a+') as handle,exclusive(handle):
        target=directory/(content['task_id']+'.'+content['kind']+'.json')
        markdown=target.with_suffix('.md')
        if target.is_symlink() or markdown.is_symlink():raise ValueError('unsafe-record-output')
        if kind=='handoff':
            result=directory/(content['result_id']+'.result.json')
            if result.is_symlink() or not result.is_file() or result.stat().st_size>MAX_BYTES:
                raise ValueError('result-record-required')
            prior=read_record(result)
            if (not valid_record(prior) or prior.get('project')!=route['project'] or prior.get('checkout')!=str(root)
                    or prior.get('kind')!='result' or prior.get('task_id')!=content['result_id']):
                raise ValueError('result-scope-mismatch')
            source_evidence(root,prior['source_files'])
        # Check again under the publication lock, including same-mtime changes.
        source_evidence(root,evidence)
        existed=target.exists()
        if existed:
            if target.stat().st_size>MAX_BYTES:raise ValueError('existing-record-too-large')
            data=read_record(target)
            if not valid_record(data) or data.get('input_sha256')!=digest:raise ValueError('record-id-conflict-or-corruption')
        else:
            data={**content,'schema':1,'generated':dt.datetime.now(dt.timezone.utc).isoformat(),
                  'input_sha256':digest,'claim_verified':False,'task_auto_closed':False,
                  'source_evidence_verified_at_recording':True,'actor_identity_verified':False,
                  'vault_python_verification':acceptance(vault),
                  'verification_notice':'Vault tests do not prove this project/task; record is attributed observation data.'}
            serialized=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
            if len(serialized.encode())>MAX_BYTES:raise ValueError('record-output-too-large')
            write(target,serialized)
        # Recover a missing derived Markdown file after an interrupted pair write.
        rendered=render(data)
        if not markdown.exists() or markdown.read_text()!=rendered:
            write(markdown,rendered)
    return {'status':'recorded','project':route['project'],'checkout':str(root),'kind':content['kind'],
            'task_id':content['task_id'],'idempotent_replay':existed,
            'record_path':target.relative_to(vault).as_posix(),'note_path':markdown.relative_to(vault).as_posix(),
            'input_sha256':digest,'claim_verified':False,'task_auto_closed':False}


def check_record_freshness(root: Path, data: dict) -> dict:
    """Non-raising source-SHA comparison; observation only, never a verdict.

    Returns {'fresh': bool, 'stale_files': [...], 'error': str|None}.
    Freshness means the recorded bytes still match the current checkout bytes;
    it never verifies actor identity, summary correctness, or task completion.
    """
    entries = data.get('source_files')
    if not isinstance(entries, list) or not entries:
        return {'fresh': False, 'stale_files': [], 'error': 'record-source-evidence-missing'}
    stale, seen = [], set()
    for entry in entries:
        name = entry.get('file') if isinstance(entry, dict) else None
        expected = entry.get('sha256') if isinstance(entry, dict) else None
        if (not isinstance(name, str) or not isinstance(expected, str)
                or not re.fullmatch('[0-9a-f]{64}', expected) or name in seen):
            return {'fresh': False, 'stale_files': sorted(stale), 'error': 'record-source-entry-invalid'}
        seen.add(name)
        try:
            path = root / name
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError('escape')
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024 * 1024:
                    raise ValueError('unbounded')
                current = hashlib.sha256(stream.read(4 * 1024 * 1024 + 1)).hexdigest()
        except (OSError, ValueError):
            stale.append(name + ':unreadable')
            continue
        if current != expected:
            stale.append(name)
    if stale:
        return {'fresh': False, 'stale_files': sorted(stale), 'error': None}
    return {'fresh': True, 'stale_files': [], 'error': None}


def log(project: str, root: str, vault: Path = pr.VAULT) -> dict:
    """Read-only per-checkout record list with source freshness; never writes.

    Scoped to one explicitly registered checkout: reads only that checkout's
    record directory, never scans the vault. Stale records stay listed but are
    flagged fresh:false with stale_files; they are never presented as current.
    Claim/correctness verdicts are never produced (claim_verified stays false).
    """
    if not isinstance(project, str) or not project.strip():
        raise ValueError('project-required')
    if not isinstance(root, str) or not Path(root).is_absolute():
        raise ValueError('root-must-be-absolute')
    vault = vault.resolve(strict=True)
    route = pr.resolve(project, root=Path(root), vault=vault)
    if route['status'] != 'ready':
        raise ValueError('registered-checkout-required:' + route['status'])
    checkout = Path(route['checkout'])
    digest = hashlib.sha256(route['checkout'].encode()).hexdigest()[:16]
    directory = vault / '300-Projects' / 'Agent-Tasks' / route['project'] / digest
    if directory.is_symlink():
        raise ValueError('unsafe-record-directory')
    if not directory.is_dir():
        return {'status': 'empty', 'project': route['project'], 'checkout': str(checkout),
                'record_count': 0, 'stale_count': 0, 'records': [], 'latest_handoff': None,
                'claim_verified': False,
                'notice': 'No records for this checkout; absence is not task completion.'}
    records = []
    for path in sorted(directory.iterdir(), key=lambda p: p.name):
        if path.is_symlink() or not path.is_file():
            continue
        if not (path.name.endswith('.result.json') or path.name.endswith('.handoff.json')):
            continue
        entry = {'path': path.relative_to(vault).as_posix(), 'task_id': None, 'kind': None,
                 'fresh': False, 'stale_files': [], 'error': None,
                 'claim_verified': False, 'task_auto_closed': False}
        try:
            data = read_record(path, preserve_corrupt=False)
        except (OSError, ValueError) as exc:
            entry['error'] = str(exc)
            records.append(entry)
            continue
        entry.update(task_id=data.get('task_id'),
                     kind=data.get('kind'), generated=data.get('generated'),
                     next_action=data.get('next_action'),
                     claim_verified=False, task_auto_closed=False)
        if data.get('project') != route['project'] or data.get('checkout') != str(checkout):
            entry['error'] = 'record-scope-mismatch'
            records.append(entry)
            continue
        freshness = check_record_freshness(checkout, data)
        entry.update(fresh=freshness['fresh'], stale_files=freshness['stale_files'],
                     error=freshness['error'])
        records.append(entry)
    stale_count = sum(1 for r in records if not r['fresh'])
    handoffs = [r for r in records if r['kind'] == 'handoff' and r['fresh'] and not r['error']]
    latest = max(handoffs, key=lambda r: (r.get('generated') or '')) if handoffs else None
    status = 'degraded' if stale_count else 'complete'
    return {'status': status, 'project': route['project'], 'checkout': str(checkout),
            'record_count': len(records), 'stale_count': stale_count, 'records': records,
            'latest_handoff': ({'task_id': latest['task_id'], 'path': latest['path'],
                                'next_action': latest.get('next_action'),
                                'generated': latest.get('generated')} if latest else None),
            'claim_verified': False,
            'notice': ('Stale records are historical; consume only fresh records against '
                       'current source bytes. Freshness is not a correctness verdict.')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=[*KINDS, *READ_ACTIONS])
    parser.add_argument('--input', type=Path, required=False)
    parser.add_argument('--project', type=str, required=False)
    parser.add_argument('--root', type=str, required=False)
    parser.add_argument('--vault', type=Path, default=pr.VAULT); args = parser.parse_args(argv)
    try:
        if args.kind in READ_ACTIONS:
            if not args.project or not args.root:
                raise ValueError('log-requires-project-and-root')
            result = log(args.project, args.root, args.vault)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result['status'] in ('complete', 'empty') else 2
        if args.input is None or args.input.stat().st_size > MAX_BYTES:
            raise ValueError('record-payload-too-large')
        result = record(args.kind, json.loads(args.input.read_text()), args.vault)
        print(json.dumps(result, ensure_ascii=False)); return 0
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)})); return 1


if __name__ == '__main__': raise SystemExit(main())
