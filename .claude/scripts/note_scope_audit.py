#!/usr/bin/env python3
"""Read-only project scope inventory. Candidates are data, never active rules."""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
import json
import sqlite3
from pathlib import Path

import hybrid_query as hq
import memory_search as ms
import project_registry as pr


def audit(vault: Path = pr.VAULT) -> dict:
    projects = pr.manifest(vault)
    with closing(sqlite3.connect(':memory:')) as db:
        ms.refresh(db, vault, force=True)
        notes = list(db.execute('SELECT path, body FROM notes_v2 ORDER BY path'))
    counts = Counter(); candidates = []; excluded = 0; general = 0
    for path, body in notes:
        front = hq.frontmatter(body)
        statuses = {s.casefold() for s in hq.field(front, 'status')}
        if statuses & {'retired', 'superseded', 'archived'} or hq.field(front, 'superseded_by'):
            excluded += 1; continue
        scoped = [key for key,item in projects.items()
                  if hq.note_scope(path, body, key, tuple(item['note_paths']), tuple(item['aliases']))]
        counts.update(scoped)
        if scoped:
            continue
        # Exact project identifier prefix is a review hint only, never routing.
        parts = [p.casefold().replace(' ', '-') for p in Path(path).parts]
        hinted = [key for key,item in projects.items()
                  if any(part == name.casefold().replace(' ', '-') or
                         part.startswith(name.casefold().replace(' ', '-')+'-')
                         for name in [key,*item['aliases']] for part in parts)]
        if hinted:
            candidates.append({'path': path, 'project_candidates': hinted,
                               'declared_project': hq.field(front, 'project'),
                               'reason': 'identifier-prefix requires review; not applied',
                               'claim_verified': False})
        else:
            general += 1
    return {'scanned_notes':len(notes), 'routable_counts':dict(counts),
            'lifecycle_excluded':excluded, 'general_or_unidentified_notes':general,
            'candidate_count':len(candidates), 'candidates':candidates,
            'notice':'Scope inventory only. No note edits, active rules, factual verification, or default project.'}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vault',type=Path,default=pr.VAULT)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(audit(args.vault),ensure_ascii=False,indent=2))
        return 0
    except (OSError,ValueError,sqlite3.Error) as exc:
        print(json.dumps({'error':str(exc)},ensure_ascii=False));return 1


if __name__=='__main__':raise SystemExit(main())
