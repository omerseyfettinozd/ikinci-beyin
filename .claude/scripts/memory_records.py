#!/usr/bin/env python3
"""List or explicitly edit durable memory records by their exact ID.

Scoped actions (`reopen-scoped`, `project-scoped`) call only
`memory.reopen_record_scoped` and `memory.publish_scoped_queue`
(memory_maintain.py). They never route through `edit_record`, so
`_maintain_locked` regeneration is not triggered on this path; that
guarantee is asserted by test_memory_records_scoped.py (`_maintain_locked`
is patched to fail under the fixture tests).
"""
import argparse
import json
import re
from pathlib import Path

import memory_maintain as memory

_HEX24 = re.compile(r'^[0-9a-f]{24}$')
_HEX64 = re.compile(r'^[0-9a-f]{64}$')


def _bounded_line(value, limit):
    return (isinstance(value, str) and value.strip()
            and len(value) <= limit and '\n' not in value and '\r' not in value)


def _require_dry_run(parser, args):
    if args.dry_run is None:
        parser.error('--dry-run true|false is mandatory for scoped actions')
    return args.dry_run == 'true'


def _require_vault(parser, args):
    if not args.vault or not args.vault.strip():
        parser.error('scoped actions require an explicit --vault root')
    return Path(args.vault)


def _reopen_scoped(parser, args):
    if not args.id or not _HEX24.fullmatch(args.id):
        parser.error('reopen-scoped requires an exact 24-hex record ID')
    if not args.expected_record_sha256 or not _HEX64.fullmatch(args.expected_record_sha256):
        parser.error('reopen-scoped requires --expected-record-sha256 as 64-hex')
    if not args.expected_registry_sha256 or not _HEX64.fullmatch(args.expected_registry_sha256):
        parser.error('reopen-scoped requires --expected-registry-sha256 as 64-hex')
    if not _bounded_line(args.actor, 120):
        parser.error('reopen-scoped requires --actor as one line (at most 120 chars)')
    if not _bounded_line(args.reason, 2000):
        parser.error('reopen-scoped requires --reason as one line (at most 2000 chars)')
    if not args.evidence_file or not args.evidence_file.strip():
        parser.error('reopen-scoped requires --evidence-file (vault-relative closure evidence)')
    if not args.evidence_sha256 or not _HEX64.fullmatch(args.evidence_sha256):
        parser.error('reopen-scoped requires --evidence-sha256 as 64-hex')
    vault = _require_vault(parser, args)
    dry_run = _require_dry_run(parser, args)
    return memory.reopen_record_scoped(
        args.id,
        expected_record_sha256=args.expected_record_sha256,
        actor=args.actor,
        reason=args.reason,
        review_evidence={'file': args.evidence_file, 'sha256': args.evidence_sha256},
        vault=vault,
        expected_registry_sha256=args.expected_registry_sha256,
        dry_run=dry_run,
    )


def _project_scoped(parser, args):
    if not args.manifest:
        parser.error('project-scoped requires --manifest (JSON object of record ID -> record SHA256)')
    try:
        manifest = json.loads(Path(args.manifest).read_bytes())
    except OSError:
        parser.error('--manifest file could not be read')
        return
    except ValueError:
        parser.error('--manifest must contain valid JSON')
        return
    if not isinstance(manifest, dict) or not manifest:
        parser.error('--manifest must be a non-empty JSON object')
    for identity, sha in manifest.items():
        if not (isinstance(identity, str) and _HEX24.fullmatch(identity)
                and isinstance(sha, str) and _HEX64.fullmatch(sha)):
            parser.error('--manifest keys must be 24-hex record IDs and values 64-hex SHA256')
    if not args.expected_queue_sha256 or not _HEX64.fullmatch(args.expected_queue_sha256):
        parser.error('project-scoped requires --expected-queue-sha256 as 64-hex')
    vault = _require_vault(parser, args)
    dry_run = _require_dry_run(parser, args)
    return memory.publish_scoped_queue(
        manifest,
        expected_queue_sha256=args.expected_queue_sha256,
        vault=vault,
        dry_run=dry_run,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    # Legacy actions keep their previous behavior (edit_record path).
    parser.add_argument('action', choices=['list', 'done', 'reopen', 'edit', 'supersede',
                                           'reopen-scoped', 'project-scoped'])
    parser.add_argument('id', nargs='?')
    parser.add_argument('--text')
    parser.add_argument('--replacement', help='Yeni kaydin tam kimligi')
    parser.add_argument('--reason', help='Kaynak/kanit ile degistirme gerekcesi')
    parser.add_argument('--evidence-file', help='Vault-relative closure evidence path')
    parser.add_argument('--evidence-sha256', help='Expected current closure evidence SHA256')
    # Scoped action parameters (all mandatory, validated below).
    parser.add_argument('--actor')
    parser.add_argument('--expected-record-sha256')
    parser.add_argument('--expected-registry-sha256')
    parser.add_argument('--expected-queue-sha256')
    parser.add_argument('--manifest')
    parser.add_argument('--vault')
    parser.add_argument('--dry-run', choices=['true', 'false'], default=None,
                        help='true = CAS dry-run report only; false = commit (explicit choice is mandatory)')
    args = parser.parse_args(argv)
    try:
        if args.action == 'list':
            path = memory.COMPANION / 'Memory-Records.json'
            records = json.loads(path.read_text(encoding='utf-8'))['records'] if path.exists() else {}
            for identity, record in records.items():
                print(identity, record['kind'], 'done' if record['checked'] else 'open', record.get('display_text', record['text']))
            return
        if args.action == 'reopen-scoped':
            result = _reopen_scoped(parser, args)
        elif args.action == 'project-scoped':
            result = _project_scoped(parser, args)
        else:
            if not args.id or (args.action == 'edit' and args.text is None):
                parser.error('An exact record ID is required; edit also requires --text')
            if args.action == 'supersede' and (not args.replacement or not args.reason):
                parser.error('supersede requires --replacement and --reason')
            memory.edit_record(args.id, text=args.text if args.action in ('edit', 'done') else None,
                               checked=None if args.action in ('edit', 'supersede') else args.action == 'done',
                               superseded_by=args.replacement if args.action == 'supersede' else None,
                               reason=args.reason,
                               closure_evidence={'file': args.evidence_file, 'sha256': args.evidence_sha256} if args.evidence_file and args.evidence_sha256 else None)
            print('Record updated:', args.id)
            return
    except (KeyError, ValueError, OSError) as error:
        parser.exit(1, f'Scoped record update failed: {type(error).__name__}: {error}\n')
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))


def main_with_argv(argv):
    """Test entry point: parse the given argv instead of sys.argv."""
    return main(argv)


if __name__ == '__main__':
    raise SystemExit(main())
