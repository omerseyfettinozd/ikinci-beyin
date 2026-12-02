"""Disposable CGC index/export worker; invoked only by an explicit refresh."""
from __future__ import annotations
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    state = args.state.resolve(strict=True)
    snapshot = args.snapshot.resolve(strict=True)
    os.environ.update(DEFAULT_DATABASE='ladybugdb', CGC_RUNTIME_DB_TYPE='ladybugdb',
        LADYBUGDB_PATH=str(state/'db'), CGC_RUNTIME_DB_PATH=str(state/'db'),
        CGC_EMBEDDED_BUFFER_POOL_MB='512', SCIP_INDEXER='false', PARALLEL_WORKERS='2',
        ENABLE_VECTOR_RESOLVE='false', ENABLE_AUTO_WATCH='false',
        DEBUG_LOG_PATH=str(state/'debug.log'), LOG_FILE_PATH=str(state/'cgc.log'),
        HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONDONTWRITEBYTECODE='1')
    from codegraphcontext.cli import config_manager as cfg
    cfg.CONFIG_DIR = state
    cfg.CONFIG_FILE = state/'.env'
    cfg.CONTEXT_CONFIG_FILE = state/'config.yaml'
    cfg._LEGACY_CONTEXT_CONFIG_FILE = state/'cgc_config.yaml'
    cfg._FIRST_RUN_MARKER = state/'.first_run_done'
    cfg.DEFAULT_CONFIG.update(LOG_FILE_PATH=str(state/'cgc.log'),
        DEBUG_LOG_PATH=str(state/'debug.log'), PARALLEL_WORKERS='2',
        ENABLE_VECTOR_RESOLVE='false', ENABLE_AUTO_WATCH='false')
    import ladybug
    original = ladybug.Database
    def bounded(*values, **kwargs):
        kwargs['max_num_threads'] = 2
        return original(*values, **kwargs)
    ladybug.Database = bounded
    import codegraphcontext
    package = Path(codegraphcontext.__file__).parent
    def provenance():
        digest = hashlib.sha256()
        for path in sorted(package.rglob('*.py')):
            digest.update(path.relative_to(package).as_posix().encode()+b'\0')
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return 'installed-python-sha256:'+digest.hexdigest()
    revision = provenance()
    from codegraphcontext.cli.cli_helpers import index_helper, _initialize_services
    index_helper(str(snapshot), no_progress=True)
    manager, builder, finder, context = _initialize_services(cwd=snapshot)
    try:
        with manager.get_driver().session() as session:
            nodes = [row['n'] for row in session.run('MATCH (n) WHERE n:Function OR n:Class OR n:File RETURN n').data()]
            edges = session.run('MATCH (caller)-[call:CALLS|HEURISTIC_CALLS]->(target) RETURN caller,call,target').data()
    finally:
        manager.close_driver()
    if provenance() != revision:
        raise ValueError('cgc-package-changed-during-build')
    from cgc_normalize import normalize
    from code_graph import inventory
    graph, skipped = normalize(nodes, edges, snapshot, inventory(snapshot))
    args.output.write_text(json.dumps({'graph': graph, 'skipped': skipped,
        'backend_version': importlib.metadata.version('codegraphcontext'),
        'backend_revision': revision}, ensure_ascii=False))


if __name__ == '__main__':
    main()
