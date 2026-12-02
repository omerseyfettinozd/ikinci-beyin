"""Cross-platform advisory file locking for the machine-memory layer.

Upstream avenox v2 uses ``fcntl.flock`` directly. ``fcntl`` does not exist on
Windows, so importing the engine there fails at module load and the whole
daily-log / knowledge pipeline is dead before it runs. This module provides the
two primitives the engine actually needs, with a POSIX path that behaves exactly
as before and a Windows path built on ``msvcrt.locking``.

Locking a single byte at offset 0 is enough: these are advisory locks between
our own processes, not a general file-range API.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
from typing import IO, Any, Iterator

# Windows LK_LOCK gives up after ~10s. A blocking waiter retries until this
# ceiling so a wedged peer cannot hang a hook forever. TimeoutError subclasses
# OSError, so the engine's existing handlers already catch it.
BLOCKING_TIMEOUT_SECONDS = 600.0
_RETRY_SECONDS = 0.5

if sys.platform == "win32":  # pragma: no cover - platform branch
    import msvcrt

    def _try_acquire(handle: IO[Any], blocking: bool) -> bool:
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), mode, 1)
            return True
        except OSError:
            return False

    def _release(handle: IO[Any]) -> None:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass

    def detached_kwargs() -> dict[str, Any]:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        return {"creationflags": flags}

else:
    import fcntl

    def _try_acquire(handle: IO[Any], blocking: bool) -> bool:
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(handle.fileno(), flags)
            return True
        except OSError:
            return False

    def _release(handle: IO[Any]) -> None:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass

    def detached_kwargs() -> dict[str, Any]:
        return {"start_new_session": True}


def acquire(handle: IO[Any], blocking: bool = True) -> bool:
    """Take an exclusive advisory lock. Returns False only when non-blocking."""
    if _try_acquire(handle, blocking):
        return True
    if not blocking:
        return False
    deadline = time.monotonic() + BLOCKING_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(_RETRY_SECONDS)
        if _try_acquire(handle, blocking):
            return True
    raise TimeoutError("lock-wait-timeout")


@contextlib.contextmanager
def exclusive(handle: IO[Any], blocking: bool = True) -> Iterator[bool]:
    """Context manager wrapper around :func:`acquire`."""
    held = acquire(handle, blocking)
    try:
        yield held
    finally:
        if held:
            _release(handle)


def _open_lock_nofollow(path: Path, mode: str) -> IO[Any]:
    encoding = None if "b" in mode else "utf-8"
    if sys.platform == "win32":  # pragma: no cover - platform branch
        return open(path, mode, encoding=encoding)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    return open(
        path,
        mode,
        encoding=encoding,
        opener=lambda file, flags: os.open(file, flags | nofollow, 0o600),
    )


@contextlib.contextmanager
def open_exclusive(
    lock_path: str | os.PathLike[str],
    *,
    mode: str = "a+b",
    blocking: bool = True,
) -> Iterator[IO[Any] | None]:
    """Kilit dosyasini acar, ozel kilit alir ve open-flock yarisini dogrular.

    Eszamanli bir supurucu ``open`` ile ``flock`` arasinda dosyayi unlink
    ettiyse veya yol baska bir inode'a gectiyse dosyayi kapatip en fazla 5
    deneme ile yeniden acar. Cikis sirasinda kilidi birakip dosyayi kapatir.
    """
    path = Path(lock_path)
    max_attempts = 5
    handle: IO[Any] | None = None
    held = False
    try:
        for attempt in range(max_attempts):
            current = _open_lock_nofollow(path, mode)
            try:
                if not acquire(current, blocking=blocking):
                    current.close()
                    break
                fd_st = os.fstat(current.fileno())
                path_st = os.lstat(path)
            except FileNotFoundError:
                _release(current)
                current.close()
                if attempt + 1 >= max_attempts:
                    raise
                continue
            except BaseException:
                _release(current)
                current.close()
                raise
            if (path_st.st_ino, path_st.st_dev) == (fd_st.st_ino, fd_st.st_dev):
                handle = current
                held = True
                break
            _release(current)
            current.close()
        else:
            raise TimeoutError("lock-inode-mismatch")

        yield handle
    finally:
        if handle is not None:
            try:
                if held:
                    _release(handle)
            finally:
                handle.close()


def lock_path_for(path: str | os.PathLike[str]) -> Path:
    """Hedef dosya icin standart kilit yolunu (``<dosya>.lock``) dondurur."""
    target = Path(path)
    return target.with_name(f"{target.name}.lock")


def _try_sweep_lock(candidate: Path, cutoff: float, dry_run: bool) -> bool:
    if sys.platform == "win32":  # pragma: no cover - platform branch
        try:
            handle = candidate.open("r+b")
        except OSError:
            return False
    else:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(candidate, flags)
        except OSError:
            return False
        try:
            handle = os.fdopen(fd, "rb")
        except Exception:
            os.close(fd)
            return False

    with handle:
        if not _try_acquire(handle, blocking=False):
            return False
        try:
            st = os.fstat(handle.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size != 0 or st.st_mtime > cutoff:
                return False
            # Yol hala ayni dosyayi mi gosteriyor? Degistiyse (baska surecin
            # yeni kilidi) silmek canli kilidi yok eder.
            path_st = os.lstat(candidate)
            if (path_st.st_ino, path_st.st_dev) != (st.st_ino, st.st_dev):
                return False
            if not dry_run:
                candidate.unlink()
            return True
        except OSError:
            return False
        finally:
            _release(handle)


def _maybe_sweep_candidate(candidate: Path, cutoff: float, dry_run: bool) -> bool:
    try:
        st = candidate.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    if st.st_size != 0 or st.st_mtime > cutoff:
        return False
    return _try_sweep_lock(candidate, cutoff, dry_run)


def sweep_dir_locks(
    directory: str | os.PathLike[str],
    older_than_seconds: float = 3600.0,
    pattern: str = "*.lock",
    dry_run: bool = False,
) -> list[Path]:
    """Tek bir dizindeki sahipsiz 0 baytlik kilit dosyalarini temizler.

    Symlink ve dizinleri atlar; non-blocking flock, O_NOFOLLOW, S_ISREG,
    st_size == 0, st_mtime <= cutoff ve (lstat.st_ino, lstat.st_dev) ==
    (fstat.st_ino, fstat.st_dev) kontrollerini uygular.
    """
    if older_than_seconds < 0:
        raise ValueError("older_than_seconds must be non-negative")
    dir_path = Path(directory)
    if dir_path.is_symlink() or not dir_path.is_dir():
        return []
    cutoff = time.time() - older_than_seconds
    removed: list[Path] = []
    for candidate in sorted(dir_path.glob(pattern)):
        if _maybe_sweep_candidate(candidate, cutoff, dry_run):
            removed.append(candidate)
    return removed


def sweep_stale_locks(
    root: str | os.PathLike[str],
    older_than_seconds: float = 3600.0,
    dry_run: bool = False,
) -> list[Path]:
    """Kasa genelindeki sahipsiz 0 baytlik ``.lock`` dosyalarini temizler.

    Yalnizca ``.git`` ve ``.claude/worktrees`` disindaki, adi ``.lock`` ile
    biten, boyutu 0 bayt olan, mtime degeri esikten eski ve aninda ozel kilit
    alinabilen duzenli dosyalari siler; kilitli olanlari ve dizinleri atlar.
    """
    if older_than_seconds < 0:
        raise ValueError("older_than_seconds must be non-negative")
    root_path = Path(root)
    if not root_path.is_dir():
        return []

    cutoff = time.time() - older_than_seconds
    removed: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False):
        current = Path(dirpath)
        # .git ve .claude/worktrees alt agaclarini tarama disi birak
        dirnames[:] = sorted(
            d for d in dirnames
            if d != ".git" and not (d == "worktrees" and current.name == ".claude")
        )
        for name in sorted(filenames):
            if not name.endswith(".lock"):
                continue
            candidate = current / name
            if _maybe_sweep_candidate(candidate, cutoff, dry_run):
                removed.append(candidate)
    return removed
