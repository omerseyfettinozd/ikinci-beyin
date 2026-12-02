"""Source-bound test receipts; a test filename is not execution evidence."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import tempfile
from _portalock import exclusive, lock_path_for


def source_digest(vault: Path) -> str:
    files = sorted([*(vault/'.claude/scripts').glob('*.py'),
                    *(vault/'.claude/hooks').glob('*.sh'),
                    *(vault/'.claude/hooks').glob('*.ps1'),
                    *(vault/'.claude/config').glob('*.json')])
    if not files:
        raise ValueError('no-verification-sources')
    digest = hashlib.sha256()
    for path in files:
        if path.is_symlink():
            raise ValueError('verification-source-symlink')
        digest.update(path.relative_to(vault).as_posix().encode()+b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path_for(path).open('a+') as handle, exclusive(handle):
        if path.is_symlink():
            raise ValueError('unsafe-verification-output')
        fd, temporary = tempfile.mkstemp(prefix='.'+path.name, dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as target:
                json.dump(data, target, ensure_ascii=False, allow_nan=False)
                target.write('\n'); target.flush(); os.fsync(target.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def acceptance(vault: Path, now: dt.datetime | None = None) -> dict:
    try:
        data = json.loads((vault/'.claude/scripts/.state/test-acceptance.json').read_text())
        if data.get('schema') != 1 or data.get('vault') != str(vault.resolve()):
            raise ValueError('receipt-root-mismatch')
        stamp = dt.datetime.fromisoformat(data['generated'])
        if stamp.tzinfo is None:
            raise ValueError('receipt-timezone-missing')
        age = ((now or dt.datetime.now(dt.timezone.utc))-stamp).total_seconds()
        if age < -300 or age > 7*86400 or data['source_digest'] != source_digest(vault):
            return {'status':'stale', 'notice':'test receipt does not prove current sources'}
        for key in ('tests', 'skipped', 'failures', 'errors'):
            if type(data[key]) is not int or data[key] < 0:
                raise ValueError('invalid-test-count')
        if type(data.get('exit_code')) is not int:
            raise ValueError('invalid-exit-code')
        if data['skipped'] > data['tests'] or (data['tests'] == 0 and data['exit_code'] == 0):
            raise ValueError('empty-or-invalid-test-run')
        failed = data['exit_code'] != 0 or data['failures'] or data['errors']
        status = 'failed' if failed else ('partial' if data['skipped'] else 'passed')
        return {**data, 'status':status}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {'status':'unknown', 'notice':'no valid current test receipt'}
