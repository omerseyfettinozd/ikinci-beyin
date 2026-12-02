"""Explicit Linux backend execution with sampled process-group RSS and bounded output.

No shell, startup work, model loading or publication. RSS is conservative (shared
pages may be counted twice), sampled rather than a kernel hard memory limit.
Processes which deliberately leave the owned process group are outside this gate.
"""
from __future__ import annotations
import os
import selectors
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


def group_rss_bytes(group: int) -> int:
    total = 0
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            fields = (entry/'stat').read_text().rsplit(')', 1)[1].split()
            if int(fields[2]) == group:
                total += max(0, int(fields[21])) * os.sysconf('SC_PAGE_SIZE')
        except (FileNotFoundError, ProcessLookupError):
            # A process can exit during the snapshot.
            continue
    return total


def run(args: list[str], *, cwd: Path, env: dict | None = None,
        timeout: float = 120, max_rss_bytes: int = 1024**3,
        max_output_bytes: int = 1024**2, interval: float = .05, on_start=None) -> dict:
    if not sys.platform.startswith('linux') or not Path('/proc/self/stat').is_file():
        raise ValueError('linux-process-budget-unavailable')
    if (not args or not 0 < timeout <= 300 or not 0 < max_rss_bytes <= 4*1024**3
            or not 0 < max_output_bytes <= 16*1024**2 or not .01 <= interval <= .1):
        raise ValueError('invalid-process-budget')
    process = None
    previous = None
    trapped = threading.current_thread() is threading.main_thread()
    started = time.monotonic()
    peak = 0
    output = {'stdout': bytearray(), 'stderr': bytearray()}
    used = 0
    reason = None
    def interrupted(signum, frame):
        raise ValueError('backend-interrupted')
    with selectors.DefaultSelector() as selector:
        try:
            if trapped:
                previous = signal.signal(signal.SIGTERM, interrupted)
            process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       start_new_session=True)
            if on_start is not None:
                on_start(process)
            for name in output:
                stream = getattr(process, name)
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, name)
            while True:
                elapsed = time.monotonic()-started
                peak = max(peak, group_rss_bytes(process.pid))
                if peak > max_rss_bytes:
                    reason = 'rss-budget-exceeded'
                    break
                if elapsed >= timeout:
                    reason = 'timeout'
                    break
                for key, _ in selector.select(min(interval, timeout-elapsed)):
                    chunk = os.read(key.fd, min(65536, max_output_bytes-used+1))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    remaining = max_output_bytes-used
                    output[key.data].extend(chunk[:remaining])
                    used += min(len(chunk), remaining)
                    if len(chunk) > remaining:
                        reason = 'output-budget-exceeded'
                        break
                if reason:
                    break
                if process.poll() is not None:
                    # A worker holding inherited pipes must not turn a completed
                    # backend into a timeout. Kill the owned group, then drain EOF.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if not selector.get_map():
                        reason = 'passed' if process.returncode == 0 else 'nonzero-exit'
                        break
        finally:
            if process is not None:
                # Also clean inherited workers after an apparently successful leader.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)
                process.stdout.close()
                process.stderr.close()
            if trapped:
                signal.signal(signal.SIGTERM, previous)
    return {'status': reason, 'exit_code': process.returncode,
            'elapsed_seconds': round(time.monotonic()-started, 3),
            'peak_sampled_group_rss_bytes': peak, 'captured_output_bytes': used,
            'policy': {'timeout_seconds': timeout, 'max_rss_bytes': max_rss_bytes,
                       'max_output_bytes': max_output_bytes, 'sample_interval_seconds': interval,
                       'rss_measurement': 'Linux /proc process-group RSS sum; shared pages may double count'},
            **{name: data.decode('utf-8', errors='replace') for name, data in output.items()}}
