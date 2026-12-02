#!/usr/bin/env python3
"""Run the offline Python suite and publish a source-bound execution receipt."""
from __future__ import annotations
import argparse
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import code_graph as cg
from _verification import source_digest, atomic_json
import _redact


def verify(vault: Path, timeout: int = 180) -> dict:
    vault = vault.resolve(strict=True)
    before = source_digest(vault)
    command = [sys.executable, '-m', 'unittest', 'discover', '-s',
               str(vault/'.claude/scripts'), '-p', 'test_*.py']
    start = time.monotonic()
    timed_out = False
    try:
        result = cg.run_backend(command, timeout=timeout)
        output = result.stdout+'\n'+result.stderr
        exit_code = result.returncode
    except subprocess.TimeoutExpired:
        timed_out, output, exit_code = True, '', 124
    matches = list(re.finditer(r'^Ran (\d+) tests? in ([\d.]+)s$', output, re.M))
    count = int(matches[-1].group(1)) if matches else 0
    summary = output[matches[-1].start():] if matches else ''
    counts = {k:int(m.group(1)) if (m := re.search(k+r'=(\d+)', summary)) else 0
              for k in ['failures','errors','skipped']}
    after = source_digest(vault)
    finished = bool(re.search(r'^(OK(?: \(.*\))?|FAILED \(.*\))$', summary, re.M))
    valid = not timed_out and count > 0 and finished and before == after
    data = {'schema':1, 'vault':str(vault), 'generated':dt.datetime.now(dt.timezone.utc).isoformat(),
            'source_digest':before, 'tests':count, **counts,
            'exit_code':exit_code if valid else 2, 'elapsed_seconds':round(time.monotonic()-start,3),
            'timed_out':timed_out, 'source_changed':before != after,
            'runner':'unittest-discover', 'scope':'offline-python; no Windows/GUI/device acceptance'}
    # Always replace a previous green receipt after an attempted failure.
    atomic_json(vault/'.claude/scripts/.state/test-acceptance.json',data)
    if data['exit_code'] != 0:
        # Bounded, redacted private diagnostics; do not expose raw transcripts.
        atomic_json(vault/'.claude/scripts/.state/test-failure-detail.json',
                    {'generated':data['generated'],'source_digest':before,
                     'diagnostic':_redact.clean(output[-24000:])})
    return data


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vault',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--timeout',type=int,default=180)
    args=parser.parse_args(argv)
    if not 10 <= args.timeout <= 600: parser.error('timeout must be 10..600 seconds')
    try:
        data=verify(args.vault,args.timeout); print(json.dumps(data,ensure_ascii=False,indent=2))
        return 0 if data['exit_code']==0 else 1
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        print(json.dumps({'status':'error','error_type':type(exc).__name__}));return 1


if __name__=='__main__':raise SystemExit(main())
