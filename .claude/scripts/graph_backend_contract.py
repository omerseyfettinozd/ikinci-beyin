"""Optional graph candidates share Graphify's scope, SHA and query contract.

Candidate storage is separate. Publishing a pilot never replaces the default.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import code_graph as cg
from _portalock import exclusive, lock_path_for

BACKENDS = {'graphify', 'codegraphcontext', 'roslyn'}


def candidate_path(project: str, root: Path, vault: Path, backend: str = 'codegraphcontext') -> Path:
    if backend not in BACKENDS - {'graphify'}:
        raise ValueError('unknown-candidate-backend')
    identity = cg.project_key(project)+'\0'+str(root.resolve())
    return cg.state_dir(vault)/'backend-candidates'/backend/(hashlib.sha256(identity.encode()).hexdigest()+'.json')


def validate_metadata(metadata: dict, project: str, root: Path) -> None:
    if metadata.get('contract') != 1 or metadata.get('backend') not in BACKENDS - {'graphify'}:
        raise ValueError('unsupported-backend-export')
    engines = {'codegraphcontext': {'tree-sitter', 'scip'}, 'roslyn': {'roslyn'}}
    if metadata.get('engine') not in engines[metadata['backend']]:
        raise ValueError('backend-engine-required')
    if metadata.get('project') != cg.project_key(project) or metadata.get('root') != str(root.resolve()):
        raise ValueError('backend-scope-mismatch')
    if not metadata.get('backend_version') or not metadata.get('backend_revision'):
        raise ValueError('backend-provenance-required')
    if metadata.get('relationship_claim_verified') is not False:
        raise ValueError('static-relationships-must-not-be-presented-as-verified')
    if metadata['backend'] == 'roslyn':
        if (not isinstance(metadata.get('coverage'), dict) or
                metadata['coverage'].get('whole_checkout_semantic') is not False or
                not isinstance(metadata.get('build_context'), dict) or not metadata['build_context']):
            raise ValueError('compiler-coverage-context-required')
        covered=metadata['coverage'].get('covered_files')
        if (not isinstance(covered,list) or not covered or any(not isinstance(p,str) for p in covered) or
                len(set(covered))!=len(covered) or any(p not in metadata.get('files',{}) for p in covered) or
                metadata['coverage'].get('covered_file_count')!=len(covered)):
            raise ValueError('invalid-compiler-coverage')


def publish(bundle: dict, project: str, root: Path, vault: Path = cg.VAULT) -> dict:
    """Accept only an explicitly identified, current-source candidate export."""
    metadata = bundle['metadata']
    validate_metadata(metadata, project, root)
    destination = candidate_path(project, root, vault, metadata['backend'])
    destination.parent.mkdir(parents=True, exist_ok=True)
    with lock_path_for(destination).open('a+b') as lock, exclusive(lock):
        if metadata.get('files') != cg.inventory(root):
            raise ValueError('stale-backend-export')
        if not cg.freshness(bundle)['fresh']:
            raise ValueError('stale-backend-build-context')
        graph = cg.validate_graph(bundle['graph'], metadata['files'])
        if not cg.freshness(bundle)['fresh']:
            raise ValueError('source-changed-during-publication')
        cg.atomic_json(destination, {'metadata': metadata, 'graph': graph})
    return metadata


def load(project: str, root: Path, backend: str = 'graphify', vault: Path = cg.VAULT) -> dict:
    if backend not in BACKENDS:
        raise ValueError('unknown-backend')
    if backend == 'graphify':
        return cg.load(project, root, vault)
    bundle = json.loads(candidate_path(project, root, vault, backend).read_text())
    metadata = bundle['metadata']
    validate_metadata(metadata, project, root)
    if metadata['backend'] != backend:
        raise ValueError('backend-namespace-mismatch')
    cg.validate_graph(bundle['graph'], metadata['files'])
    from code_syntax import attach
    return attach(bundle, project, root, vault)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--import-export', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--vault', type=Path, default=cg.VAULT)
    args = parser.parse_args(argv)
    try:
        metadata = publish(json.loads(args.import_export.read_text()), args.project, args.root, args.vault)
        print(json.dumps({'backend':metadata['backend'], 'project':metadata['project'], 'status':'candidate-published; default unchanged'}))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'error':str(exc)}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
