#!/usr/bin/env python3
"""Private local vault snapshots, with hash verification and new-directory restore."""
import argparse
import datetime as dt
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

from _verification import atomic_json

VAULT = Path(__file__).resolve().parents[2]
# .state bilerek disarida: oturum-sayaclari ve olcum ciktisi gibi uretken
# gurultu; commit de edilmez, uzak-esitleme satiri itme-kanitini izler.
SKIP = {'.git', '.state', '__pycache__', '.cache', 'node_modules', 'bin', 'obj', 'build'}
ARCHIVE_RE = re.compile(r"^brain-(\d{8})-(\d{6})-[a-zA-Z0-9_.-]+\.zip$")


def safe_name(name):
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and '..' not in path.parts and '\\' not in name and str(path) == name


def sources(vault):
    for folder, dirs, names in os.walk(vault, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP and not (Path(folder) / d).is_symlink()]
        for name in sorted(names):
            path = Path(folder) / name
            if path.is_symlink() or not path.is_file():
                continue
            if name.startswith('.env') or name.startswith('settings.local.json') or name.endswith(('.pyc', '.bak', '.orig', '.yedek')):
                continue
            if '.obsidian' in path.parts and name.startswith('workspace'):
                continue
            yield path


def links(vault):
    result = {}
    vault = vault.resolve()
    for folder, dirs, names in os.walk(vault, followlinks=False):
        candidates = [Path(folder) / name for name in dirs + names]
        dirs[:] = [name for name in dirs if name not in SKIP and not (Path(folder) / name).is_symlink()]
        for path in candidates:
            if not path.is_symlink():
                continue
            target = os.readlink(path)
            if os.path.isabs(target):
                continue
            resolved = (path.parent / target).resolve(strict=False)
            if resolved != vault and vault not in resolved.parents:
                continue
            result[path.relative_to(vault).as_posix()] = target
    return result


def verify(archive):
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        if len(names) != len(set(names)):
            raise ValueError('duplicate-entry')
        manifest = json.loads(z.read('manifest.json'))
        if manifest.get('version') not in {1, 2, 3} or set(names) != {'manifest.json'} | {'files/' + p for p in manifest['files']}:
            raise ValueError('invalid-manifest')
        for name, digest in manifest['files'].items():
            if not safe_name(name):
                raise ValueError('unsafe-entry')
            if hashlib.sha256(z.read('files/' + name)).hexdigest() != digest:
                raise ValueError('hash-mismatch:' + name)
        for name, target in manifest.get('links', {}).items():
            if not safe_name(name) or not isinstance(target, str) or os.path.isabs(target) or '\\' in target:
                raise ValueError('unsafe-link')
            resolved = posixpath.normpath(str(PurePosixPath(name).parent.joinpath(target)))
            if resolved == '..' or resolved.startswith('../') or resolved.startswith('/'):
                raise ValueError('unsafe-link-target')
            if name in manifest['files']:
                raise ValueError('link-file-collision')
        modes = manifest.get('modes', {})
        if not isinstance(modes, dict) or any(name not in manifest['files'] or not isinstance(mode, int) or mode & ~0o777 for name, mode in modes.items()):
            raise ValueError('unsafe-mode')
        return manifest


def parse_archive_date(filename):
    match = ARCHIVE_RE.match(filename)
    if not match:
        return None
    try:
        return dt.datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def disk_guard(destination, min_free_mb=500):
    destination = Path(destination)
    if destination.exists():
        usage = shutil.disk_usage(destination)
        free_mb = usage.free / (1024 * 1024)
        total_mb = usage.total / (1024 * 1024)
        return {"free_mb": free_mb, "total_mb": total_mb, "low_space": free_mb < min_free_mb}
    return {"free_mb": 0.0, "total_mb": 0.0, "low_space": False}


def prune(destination, keep_daily=7, keep_weekly=4, keep_monthly=6, dry_run=False, now=None):
    destination = Path(destination).resolve()
    if not destination.is_dir():
        return {"kept": [], "pruned": [], "reclaimed_bytes": 0, "free_mb": 0.0}

    now = now or dt.datetime.now()
    archives = []
    for path in destination.glob("brain-*.zip"):
        if path.is_file() and not path.is_symlink():
            d = parse_archive_date(path.name)
            if d:
                archives.append((d, path))

    archives.sort(key=lambda x: x[0], reverse=True)
    if not archives:
        return {"kept": [], "pruned": [], "reclaimed_bytes": 0, "free_mb": disk_guard(destination)["free_mb"]}

    kept_paths = set()
    # Always keep the absolute newest backup
    kept_paths.add(archives[0][1])

    # 1. Daily: for each day within keep_daily, keep the newest of that day
    daily_buckets = {}
    for d, path in archives:
        day_diff = (now.date() - d.date()).days
        if 0 <= day_diff < keep_daily:
            day_key = d.date().isoformat()
            if day_key not in daily_buckets:
                daily_buckets[day_key] = path
    kept_paths.update(daily_buckets.values())

    # 2. Weekly: for each calendar week within keep_weekly, keep 1 backup
    weekly_buckets = {}
    for d, path in archives:
        week_diff = (now.date() - d.date()).days // 7
        if 0 <= week_diff < keep_weekly:
            iso_year, iso_week, _ = d.isocalendar()
            week_key = (iso_year, iso_week)
            if week_key not in weekly_buckets:
                weekly_buckets[week_key] = path
    kept_paths.update(weekly_buckets.values())

    # 3. Monthly: for each month within keep_monthly, keep 1 backup
    monthly_buckets = {}
    for d, path in archives:
        month_diff = (now.year - d.year) * 12 + (now.month - d.month)
        if 0 <= month_diff < keep_monthly:
            month_key = (d.year, d.month)
            if month_key not in monthly_buckets:
                monthly_buckets[month_key] = path
    kept_paths.update(monthly_buckets.values())

    pruned = []
    reclaimed_bytes = 0
    for d, path in archives:
        if path not in kept_paths:
            size = path.stat().st_size
            pruned.append(path)
            reclaimed_bytes += size
            if not dry_run:
                path.unlink()

    kept_list = [p for _, p in archives if p in kept_paths]
    return {
        "kept": kept_list,
        "pruned": pruned,
        "reclaimed_bytes": reclaimed_bytes,
        "free_mb": disk_guard(destination)["free_mb"]
    }


def source_state(vault):
    """Observe portable bytes, permissions and links; this is not an OS snapshot."""
    hashes, modes = {}, {}
    for path in sources(vault):
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('non-regular-source')
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        name = path.relative_to(vault).as_posix()
        hashes[name] = digest.hexdigest()
        modes[name] = stat.S_IMODE(info.st_mode) & 0o777
    return {'files': hashes, 'modes': modes, 'links': links(vault)}


def snapshot(vault, destination, prune_after=False, attempts=3):
    """Retry only source changes; every attempt must pass the full snapshot guard."""
    if not isinstance(attempts, int) or isinstance(attempts, bool) or not 1 <= attempts <= 3:
        raise ValueError('snapshot-attempts-must-be-1-to-3')
    for attempt in range(attempts):
        try:
            target = _snapshot_once(vault, destination)
        except ValueError as error:
            if str(error) != 'source-changed-during-snapshot' or attempt + 1 == attempts:
                raise
            time.sleep(0.1)
        else:
            if prune_after:
                prune(destination.resolve())
            return target


def _snapshot_once(vault, destination):
    vault = vault.resolve()
    destination = destination.resolve()
    if destination == vault or vault in destination.parents:
        raise ValueError('backup-must-be-outside-vault')
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix='.snapshot-', dir=destination)
    os.close(fd)
    try:
        before = source_state(vault)
        hashes, modes = {}, {}
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for path in sources(vault):
                # Avoid following a symlink substituted after discovery.
                source_fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
                with os.fdopen(source_fd, 'rb') as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError('non-regular-source')
                    mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
                    data = stream.read()
                name = path.relative_to(vault).as_posix()
                hashes[name] = hashlib.sha256(data).hexdigest()
                modes[name] = mode & 0o777
                z.writestr('files/' + name, data)
            captured = {'files': hashes, 'modes': modes, 'links': links(vault)}
            z.writestr('manifest.json', json.dumps({'version': 3, **captured}, ensure_ascii=False))
        verify(temporary)
        if before != captured or captured != source_state(vault):
            raise ValueError('source-changed-during-snapshot')
        target = destination / ('brain-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S-') + Path(temporary).name[10:] + '.zip')
        os.replace(temporary, target)
        return target
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def restore(archive, destination):
    manifest = verify(archive)
    # Never overwrite a live vault or an existing directory.
    destination.mkdir(mode=0o700, parents=False, exist_ok=False)
    with zipfile.ZipFile(archive) as z:
        for name, digest in manifest['files'].items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with target.open('xb') as stream:
                stream.write(z.read('files/' + name))
            target.chmod(manifest.get('modes', {}).get(name, 0o600))
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError('restore-verification-failed')
    for name, link_target in manifest.get('links', {}).items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        target.symlink_to(link_target)
        if not target.exists():
            raise ValueError('restored-link-is-broken:' + name)
    return len(manifest['files'])


def dry_run_restore(backup_dir=None, state_dir=None):
    """En yeni arsivi tempdir'e restore edip verify ile karsilastirir, kaniti yazar."""
    backup_dir = Path(backup_dir) if backup_dir else VAULT.parent / 'second-brain-backups'
    state_dir = Path(state_dir) if state_dir else VAULT / '.claude' / 'scripts' / '.state'
    now = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    archives = sorted(backup_dir.glob('brain-*.zip'), key=lambda p: p.stat().st_mtime) if backup_dir.is_dir() else []
    if not archives:
        result = {'ts': now, 'archive': None, 'archive_sha256': None, 'files': 0, 'ok': False, 'error': 'arsiv yok'}
    else:
        newest = archives[-1]
        archive_sha256 = None
        try:
            archive_sha256 = hashlib.sha256(newest.read_bytes()).hexdigest()
            with tempfile.TemporaryDirectory(prefix='beyin-restore-test-') as tmp:
                count = restore(newest, Path(tmp) / 'restored')
                expected = len(verify(newest)['files'])
                unchanged = archive_sha256 == hashlib.sha256(newest.read_bytes()).hexdigest()
                ok = count == expected and unchanged
                result = {'ts': now, 'archive': newest.name, 'archive_sha256': archive_sha256,
                          'files': count, 'ok': ok,
                          'error': None if ok else ('archive-changed-during-restore' if not unchanged else 'dosya sayisi uyusmadi')}
        except (OSError, ValueError, zipfile.BadZipFile, KeyError, FileExistsError) as error:
            result = {'ts': now, 'archive': newest.name, 'archive_sha256': archive_sha256, 'files': 0, 'ok': False,
                      'error': type(error).__name__}
    state_dir.mkdir(parents=True, exist_ok=True)
    atomic_json(state_dir / 'restore-test.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['create', 'verify', 'restore', 'prune', 'dry-run-restore'])
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--keep-daily', type=int, default=7)
    parser.add_argument('--keep-weekly', type=int, default=4)
    parser.add_argument('--keep-monthly', type=int, default=6)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--prune', action='store_true', help='Prune old backups after creating snapshot')
    args = parser.parse_args()
    dest = args.destination or VAULT.parent / 'second-brain-backups'
    if args.action == 'create':
        print(snapshot(VAULT, dest, prune_after=args.prune))
    elif args.action == 'verify' and args.archive:
        print('verified files:', len(verify(args.archive)['files']))
    elif args.action == 'restore' and args.archive and args.destination:
        print('restored and verified files:', restore(args.archive, args.destination))
    elif args.action == 'dry-run-restore':
        result = dry_run_restore()
        status = 'tamam' if result['ok'] else 'basarisiz'
        print(f"kuru-restore {result['archive']}; {result['files']} dosya; {status}")
    elif args.action == 'prune':
        result = prune(dest, keep_daily=args.keep_daily, keep_weekly=args.keep_weekly,
                       keep_monthly=args.keep_monthly, dry_run=args.dry_run)
        print(f"kept: {len(result['kept'])}, pruned: {len(result['pruned'])}, reclaimed: {result['reclaimed_bytes']} bytes, free: {result['free_mb']:.1f} MB")
    else:
        parser.error('verify needs --archive; restore needs --archive and --destination')


if __name__ == '__main__':
    main()
