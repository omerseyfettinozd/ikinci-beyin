"""Normalize explicit CGC rows without inventing sources or semantic confidence."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path


def node_id(node: dict) -> str:
    # Native embedded IDs are database scoped, not trusted source locations.
    return 'cgc:'+hashlib.sha256(json.dumps(node['_ID'],sort_keys=True).encode()).hexdigest()


def normalize(node_rows: list[dict], edge_rows: list[dict], root: Path, files: dict) -> tuple[dict, dict]:
    root = root.resolve()
    nodes = {}; edges = []; skipped = {'outside_nodes':0,'unbound_edges':0}
    for raw in node_rows:
        path = Path(raw.get('path') or '')
        if not path.is_absolute() or not path.resolve().is_relative_to(root):
            skipped['outside_nodes'] += 1
            continue
        relative = path.relative_to(root).as_posix()
        if relative not in files:
            skipped['outside_nodes'] += 1
            continue
        key = node_id(raw)
        kind = raw.get('_LABEL', 'unknown')
        line = raw.get('line_number') or (1 if kind == 'File' else None)
        if type(line) is not int or line < 1:
            location = ''
        else:
            location = 'L'+str(line)
        name = raw.get('name') or Path(relative).name
        nodes[key] = {'id':key, 'label':name+('()' if kind=='Function' else ''),
                      'source_file':relative, 'source_location':location, 'type':kind.casefold(),
                      'evidence_type':'static-parser-definition', 'claim_verified':False}
    for row in edge_rows:
        source = node_id(row['caller']); target = node_id(row['target'])
        if source not in nodes:
            skipped['unbound_edges'] += 1
            continue
        line = row['call'].get('line_number')
        relationship = row['call'].get('_LABEL') or 'CALLS'
        edges.append({'source':source, 'target':target,
                      'source_file':nodes[source]['source_file'],
                      'source_location':'L'+str(line) if type(line) is int and line > 0 else '',
                      'relation':'calls', 'backend_relationship':relationship,
                      'evidence_type':'heuristic-parser-call' if relationship=='HEURISTIC_CALLS' else 'static-parser-call',
                      'claim_verified':False,
                      'notice':'Callsite or callback reference candidate; source verification required.'})
    return {'nodes':list(nodes.values()),'edges':edges}, skipped
