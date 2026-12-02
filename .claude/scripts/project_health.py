#!/usr/bin/env python3
"""Read-only multi-project evidence inventory; never a blanket acceptance score.

Each registered checkout is shown separately. Missing, invalid and stale graphs
are distinct. Source freshness is observed per backend at the recorded time;
queries must still recheck it. No indexing, route repair or note edits occur.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import sqlite3

import code_graph as cg
import graph_backend_contract as gb
import hybrid_query as hq
import note_scope_audit as ns
import project_registry as pr
from _verification import acceptance


def stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def graph_state(project: str, root: Path, backend: str, vault: Path) -> dict:
    result = {'backend': backend, 'observed_at': stamp(), 'relationship_claim_verified': False}
    path = cg.index_path(project, root, vault) if backend == 'graphify' else gb.candidate_path(project, root, vault, backend)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        return dict(result, status='invalid', error='unsafe-index-path')
    try:
        bundle = gb.load(project, root, backend, vault)
        freshness = cg.freshness(bundle)
        metadata = bundle['metadata']
        return dict(result, status='fresh' if freshness['fresh'] else 'stale', freshness=freshness,
                    indexed_files=len(metadata['files']),
                    coverage=metadata.get('coverage'),
                    provenance={key: metadata.get(key) for key in
                                ('backend_version', 'backend_revision', 'engine', 'built_at')},
                    notice='SHA freshness of static evidence; not relation precision or project acceptance.')
    except FileNotFoundError as exc:
        if not path.exists():
            return dict(result, status='missing', notice='No graph was built or substituted.')
        return dict(result, status='invalid', error='source-read-failed:' + str(exc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return dict(result, status='invalid', error=str(exc))


def inspect(vault: Path = pr.VAULT, project: str | None = None, include_notes: bool = False) -> dict:
    vault = vault.resolve(strict=True)
    base = {'schema': 1, 'generated': stamp(), 'vault': str(vault),
            'scope': 'per-checkout routing/static evidence inventory; no project/task/device acceptance',
            'vault_python_verification': acceptance(vault), 'projects': []}
    try:
        projects = pr.manifest(vault)
        bindings = pr.bindings(vault, projects)
        selected = [pr.canonical(project, projects)] if project else sorted(projects)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(base, status='unknown', registry_error=str(exc),
                    notice='Registry preserved. No default project or substitute checkout was selected.')
    note_audit = None
    if include_notes:
        try:
            note_audit = ns.audit(vault)
            base['note_scope_review'] = note_audit
        except (OSError, ValueError, sqlite3.Error) as exc:
            base['note_scope_review'] = {'status': 'unknown', 'error': str(exc), 'claim_verified': False}
    for key in selected:
        entries = sorted((b for b in bindings if b['project'] == key), key=lambda b: b['checkout'])
        row = {'project': key, 'binding_status': 'unbound-project' if not entries else
               'ambiguous-checkout' if len(entries) > 1 else 'bound', 'checkouts': [],
               'project_acceptance': {'status': 'unknown',
                                      'notice': 'Vault Python tests and graph counts are not project acceptance.'}}
        for entry in entries:
            root = Path(entry['source_root'])
            route = pr.resolve(key, root=Path(entry['checkout']), vault=vault)
            checkout = dict(entry, route_status=route['status'], graphs={})
            if route['status'] == 'ready':
                checkout['graphs'] = {b: graph_state(key, root, b, vault) for b in sorted(gb.BACKENDS)}
                default = checkout['graphs']['graphify']['status']
                checkout['retrieval_status'] = 'ready' if default == 'fresh' else 'degraded'
            else:
                checkout['retrieval_status'] = 'degraded'
                checkout['notice'] = 'Missing/moved checkout preserved; no source discovery or rebuild.'
            row['checkouts'].append(checkout)
        row['retrieval_status'] = ('root-selection-required' if len(entries) > 1 else
                                   entries and row['checkouts'][0]['retrieval_status'] or 'unbound-project')
        if note_audit is not None:
            row['routable_historical_notes'] = note_audit['routable_counts'].get(key, 0)
        base['projects'].append(row)
    base['status'] = 'observed'
    base['notice'] = ('No overall green badge: all checkouts are explicit; optional CGC candidates do not replace '
                      'Graphify. Note routing inventory is not factual verification or active rule curation.')
    return base


def render(report: dict) -> str:
    lines = ['# İkinci Beyin — proje kanıt sağlığı', '', 'Gözlem: ' + report['generated'], '',
             'Bu görünüm kayıt/kaynak/graf envanteridir; proje, görev veya donanım kabulü değildir.', '',
             'Kasa Python kabulü: ' + report['vault_python_verification']['status'] +
             ' (yalnız kasa kaynakları)', '']
    if 'registry_error' in report:
        return '\n'.join(lines + ['Kayıt durumu bilinmiyor: ' + report['registry_error']])
    lines += ['| Proje | Checkout/kod kökü | Yönlendirme | Graphify | CGC adayı | Roslyn C# adayı | Proje kabulü |',
              '| --- | --- | --- | --- | --- | --- | --- |']
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', ' ')
    for row in report['projects']:
        for checkout in row['checkouts'] or [{}]:
            graphs = checkout.get('graphs', {})
            values = [row['project'], checkout.get('source_root', 'kayıt yok'),
                      row['binding_status'] if row['binding_status'] != 'bound' else checkout['route_status'],
                      graphs.get('graphify', {}).get('status', 'unchecked'),
                      graphs.get('codegraphcontext', {}).get('status', 'unchecked'),
                      graphs.get('roslyn', {}).get('status', 'unchecked'), 'unknown']
            lines.append('| ' + ' | '.join(cell(value) for value in values) + ' |')
    review = report.get('note_scope_review')
    if review:
        lines += ['', 'Not kapsam incelemesi: ' + (str(review['candidate_count']) +
                  ' yönlendirme adayı; uygulanmadı.' if 'candidate_count' in review else 'unknown; ' + review['error'])]
    lines += ['', 'Birden çok checkout varsa açık root seç. Stale/missing/invalid grafı güncel sayma.',
              'Her sorgu kaynak hash’lerini yeniden kontrol eder; bu rapor kalıcı doğruluk garantisi değildir.']
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vault', type=Path, default=pr.VAULT)
    parser.add_argument('--project', help='Exact project ID/declared alias; omitted means every declared project')
    parser.add_argument('--include-notes', action='store_true', help='Also run existing read-only note scope review')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = inspect(args.vault, args.project, args.include_notes)
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
        return 2 if result['status'] == 'unknown' else 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'status': 'unknown', 'error': str(exc)}, ensure_ascii=False))
        return 1


def collect(vault: Path) -> dict:
    try:
        projects = pr.manifest(vault)
        bindings = pr.bindings(vault, projects)
    except (OSError, ValueError):
        return {'projects':[], 'complete':False, 'status':'unknown', 'notice':'Project manifest/bindings unavailable; full acceptance blocked.'}
    rows = []
    # Use explicit manifest/frontmatter scope. Filename prefixes grant no access.
    notes = []
    import score
    for p in score.iter_notes(vault):
        notes.append((p.relative_to(vault).as_posix(), score.read_text(p)))
    for key, item in projects.items():
        scoped = [p for p, body in notes if hq.note_scope(p, body, key, tuple(item['note_paths']), tuple(item['aliases']))]
        scoped_text = '\n'.join(body for p,body in notes if p in scoped)
        roots = []
        coverage = []
        lags = []
        linked = item.get('note_sources', {})
        for binding in bindings:
            if binding['project'] != key:
                continue
            root = Path(binding['source_root'])
            status = 'unavailable'
            if root.is_dir():
                try:
                    status = 'fresh' if cg.freshness(cg.load(key, root, vault))['fresh'] else 'stale'
                except (OSError, ValueError, KeyError):
                    status = 'unknown'
            module_ratio = None
            if root.is_dir():
                files = cg.inventory(root)
                modules = {str(Path(name).parent) for name in files}
                mentioned = {str(Path(source).parent) for values in linked.values() for source in values if (root/source).is_file()}
                hit = sum(module in mentioned or (module != '.' and module in scoped_text) for module in modules)
                module_ratio = score.pct(hit, len(modules)) if modules else None
                coverage.append(module_ratio)
                head = score.git_head_date(Path(binding['checkout']))
                stamps = [score.frontmatter_date(vault/p) or (vault/p).stat().st_mtime for p in scoped if not score.is_generated(vault/p)[0]]
                if head and stamps:
                    # Only head-anchored checkouts contribute lag. A registered
                    # non-git tree (export/scratch) has no head to anchor notes
                    # against; it contributes no signal instead of vetoing the
                    # whole project's lag. Per-checkout rows stay separate.
                    # Not koddan daha yeniyse gecikme 0.0 gundur; yalnizca kod nottan
                    # ileri gittiginde gecikme artar.
                    lags.append(max(0.0, head-max(stamps))/86400)
            roots.append({**binding, 'status': status, 'module_mention_percentage':module_ratio})
        linked = item.get('note_sources', {})
        findings = item.get('finding_paths')  # No schema means N/A, never 100%.
        marked = total = 0
        findings_available = bool(findings) and all((vault/path).is_file() for path in findings)
        if findings_available:
            for path in findings:
                blocks = [b for b in score.FINDING_SPLIT_RE.split(score.read_text(vault/path)) if score.FINDING_HEAD_RE.match(b)]
                total += len(blocks)
                marked += sum(bool(score.STATUS_RE.search(b)) for b in blocks)
        rows.append({'project': key, 'note_count': len(scoped), 'explicit_source_links': len(linked),
                     'checkouts': roots, 'status': 'fresh' if roots and all(r['status']=='fresh' for r in roots) else ('unavailable' if not roots else 'incomplete'),
                     'module_mention_percentage':sum(coverage)/len(coverage) if coverage and all(c is not None for c in coverage) else None,
                     'lag_days':max(lags) if lags else None,
                     'finding_status':'not-applicable' if findings is None else ('measured' if findings_available and total else 'unknown'),
                     'finding_marked':marked if findings_available else None, 'finding_total':total if findings_available else None,
                     'finding_percentage':score.pct(marked,total) if findings_available and total else None})
    return {'projects': rows, 'complete': bool(rows) and all(r['status']=='fresh' and r['note_count'] for r in rows),
            'aggregation': 'equal project weight; missing/unknown checkouts block full acceptance',
            'notice': 'Inventory and SHA freshness, not answer quality or verified claims.'}


if __name__ == '__main__':
    raise SystemExit(main())
