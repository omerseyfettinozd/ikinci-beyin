"""Disposable SHA-checked FTS cache. Busy/broken caches fall back to fresh bytes."""
from __future__ import annotations

from contextlib import closing
import os
import json
import hashlib
from pathlib import Path
import sqlite3

import memory_search as ms
from _portalock import exclusive


class RankedBodies(dict):
    """Text and disposable lexical features from the same current-byte refresh."""
    _features = None
    _feature_payloads: dict

    @property
    def rank_features(self):
        if self._features is None:
            import note_rank
            self._features = {}
            for path,body in self.items():
                try:
                    value=json.loads(self._feature_payloads[path])
                    if not isinstance(value,dict) or set(value)!={'title','paragraphs'}:raise ValueError('invalid-features')
                except (ValueError,TypeError,KeyError):value=note_rank.features(body)
                self._features[path]=value
        return self._features


def _query(db: sqlite3.Connection, vault: Path, query: str):
    ms.refresh(db, vault)
    total = db.execute('SELECT count(*) FROM notes_v2').fetchone()[0]
    rows = ms.search(db, query, limit=max(1, total), full_body=True, sentence=True)
    import note_rank
    bodies = RankedBodies(rows); bodies._feature_payloads = {}; bodies._features = None
    db.execute('CREATE TABLE IF NOT EXISTS literal_features_v2 (digest TEXT PRIMARY KEY, payload TEXT NOT NULL, checksum TEXT NOT NULL)')
    for path, body in rows:
        # Versioned normalized-byte key; current raw SHA is still checked by hq.
        digest = 'literal-root-paragraph-v1:' + hashlib.sha256(body.encode()).hexdigest()
        cached = db.execute('SELECT payload, checksum FROM literal_features_v2 WHERE digest=?',(digest,)).fetchone()
        if cached and hashlib.sha256(cached[0].encode()).hexdigest()==cached[1]:
            payload=cached[0]
        else:
            value=note_rank.features(body)
            payload=json.dumps(value,separators=(',',':'))
            db.execute('INSERT OR REPLACE INTO literal_features_v2 VALUES (?,?,?)',(digest,payload,hashlib.sha256(payload.encode()).hexdigest()))
        bodies._feature_payloads[path]=payload
    db.commit()
    return [(path, '') for path, _ in rows], bodies


def _state(vault: Path) -> Path:
    current = vault
    for part in ('.claude', 'scripts', '.state'):
        current = current / part
        if current.is_symlink():
            raise OSError('cache-state-symlink')
        current.mkdir(exist_ok=True, mode=0o700)
    return current


def retrieve(vault: Path, query: str):
    """No cache-only answers: every refresh hashes current note bytes first.

    The per-vault exclusive lock covers refresh and selection. A contender uses
    an independent in-memory index immediately, so no lock wait delays a hook.
    Cache failures never authorize stale results; their reason is visible.
    """
    vault = vault.resolve(strict=True)
    reason = None
    try:
        state = _state(vault)
        path = state / 'hybrid-note-search.sqlite3'
        lock = state / 'hybrid-note-search.lock'
        if any(p.is_symlink() for p in (path, lock, Path(str(path)+'-journal'),
                                        Path(str(path)+'-wal'), Path(str(path)+'-shm'))):
            raise OSError('cache-file-symlink')
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'a+b') as handle, exclusive(handle, blocking=False) as held:
            if not held:
                raise OSError('cache-busy')
            fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            os.close(fd)
            # Cache may contain private note bodies even if a legacy file exists.
            path.chmod(0o600)
            with closing(sqlite3.connect(path, timeout=0)) as db:
                db.execute('CREATE TABLE IF NOT EXISTS cache_identity (root TEXT NOT NULL)')
                rows = db.execute('SELECT root FROM cache_identity').fetchall()
                if rows and rows != [(str(vault),)]:
                    raise ValueError('cache-root-mismatch')
                if not rows:
                    db.execute('INSERT INTO cache_identity VALUES (?)', (str(vault),))
                    db.commit()
                matches, bodies = _query(db, vault, query)
                return matches, bodies, {'mode': 'sha256-incremental', 'fallback_reason': None,
                                        'query_policy': 'literal-sentence-suffix-v2'}
    except (OSError, sqlite3.Error, ValueError) as exc:
        # Preserve a broken cache for diagnosis. Never unlink another writer's DB.
        reason = type(exc).__name__ + ':' + str(exc)[:160]
    with closing(sqlite3.connect(':memory:')) as db:
        matches, bodies = _query(db, vault, query)
    return matches, bodies, {'mode': 'fresh-memory-fallback', 'fallback_reason': reason,
                            'query_policy': 'literal-sentence-suffix-v2'}


def ranked(vault: Path, candidates: list[dict], bodies: dict, query: str, limit: int | None = None):
    """Cache rank signals only after hq verified every candidate's current bytes.

    A changed pool/order/query/source/limit invalidates the whole result. Fresh path,
    SHA, scope and provenance fields always come from the current request.
    """
    import note_rank
    from _verification import source_digest
    try:
        source_identity = source_digest(vault)
    except (OSError,ValueError):
        return note_rank.rank(candidates,bodies,query,limit=limit),{'mode':'fresh-rank-fallback','reason':'source-identity-unavailable'}
    identity = {'source': source_identity, 'query': query, 'limit': limit,
                'pool': [(item['path'],item['sha256']) for item in candidates]}
    key = hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()
    try:
        state=_state(vault);path=state/'hybrid-note-search.sqlite3';lock=state/'hybrid-note-search.lock'
        if any(p.is_symlink() for p in (path,lock,Path(str(path)+'-journal'),Path(str(path)+'-wal'),Path(str(path)+'-shm'))):
            raise OSError('cache-file-symlink')
        fd=os.open(lock,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
        with os.fdopen(fd,'a+b') as handle, exclusive(handle,blocking=False) as held:
            if not held:raise OSError('cache-busy')
            with closing(sqlite3.connect(path,timeout=0)) as db:
                assert db.execute('SELECT root FROM cache_identity').fetchall()==[(str(vault),)],'cache-root-mismatch'
                db.execute('CREATE TABLE IF NOT EXISTS scoped_rank (identity TEXT PRIMARY KEY, payload TEXT NOT NULL, checksum TEXT NOT NULL)')
                cached=db.execute('SELECT payload,checksum FROM scoped_rank WHERE identity=?',(key,)).fetchone()
                if cached and hashlib.sha256(cached[0].encode()).hexdigest()==cached[1]:
                    try:
                        rows=json.loads(cached[0]);lookup={item['path']:item for item in candidates}
                        if (isinstance(rows,list) and len(rows)==len(lookup) and
                            {item['path'] for item in rows}==set(lookup) and
                            all(isinstance(item['rank_signals'],dict) for item in rows)):
                            return [{**lookup[item['path']],'rank_signals':item['rank_signals']} for item in rows],{'mode':'source-sha-pool-bound'}
                    except (ValueError,TypeError,KeyError):pass
                result=note_rank.rank(candidates,bodies,query,limit=limit)
                payload=json.dumps([{'path':item['path'],'rank_signals':item['rank_signals']} for item in result],ensure_ascii=False,allow_nan=False,separators=(',',':'))
                db.execute('INSERT OR REPLACE INTO scoped_rank VALUES (?,?,?)',(key,payload,hashlib.sha256(payload.encode()).hexdigest()));db.commit()
                return result,{'mode':'source-sha-pool-bound'}
    except (OSError,sqlite3.Error,ValueError,AssertionError) as exc:
        return note_rank.rank(candidates,bodies,query,limit=limit),{'mode':'fresh-rank-fallback','reason':type(exc).__name__}
