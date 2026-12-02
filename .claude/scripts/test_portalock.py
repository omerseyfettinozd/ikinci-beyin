#!/usr/bin/env python3
"""Regression tests for _portalock.py lock naming and stale-lock sweeping."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import _portalock
import _verification
import antigravity_hooks
import code_graph as cg
import code_syntax as cs
import flush
import graph_backend_contract as gb
import inbox_processor as inbox
import project_registry as pr
import rule_learner as learner
import vault_healer as healer


class PortalockPathTests(unittest.TestCase):
    def test_lock_path_for_standard_format(self):
        self.assertEqual(
            _portalock.lock_path_for(Path("daily/2026-09-08.md")),
            Path("daily/2026-09-08.md.lock"),
        )
        self.assertEqual(
            _portalock.lock_path_for("state/antigravity-start-abc.json"),
            Path("state/antigravity-start-abc.json.lock"),
        )
        self.assertEqual(
            _portalock.lock_path_for(Path("README")),
            Path("README.lock"),
        )

    def test_inbox_and_flush_produce_identical_lock_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily_dir = root / "daily"
            daily_dir.mkdir()
            daily_path = daily_dir / "2026-12-01.md"
            now = dt.datetime(2026, 12, 1, 10, 30).astimezone()

            inbox.append_to_daily_section(daily_path, "Yapılacaklar", ["Görev 1"])
            self.assertTrue(
                flush._append_daily(root, "Kısa özet.", "sessionend", now, 1, "offline")
            )

            locks = sorted(p.name for p in daily_dir.glob("*.lock"))
            self.assertEqual(locks, ["2026-12-01.md.lock"])
            self.assertEqual(locks[0], _portalock.lock_path_for(daily_path).name)

            # Ayni kilit yolu uzerinden gercek karsilikli dislama dogrulamasi
            lock_path = _portalock.lock_path_for(daily_path)
            with lock_path.open("a+b") as held, _portalock.exclusive(held):
                with lock_path.open("a+b") as contender, _portalock.exclusive(contender, blocking=False) as got:
                    self.assertFalse(got)

    def test_callers_use_standard_file_plus_lock_naming(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            # rule_learner
            rules_path = root / "Kurallar.md"
            rules_path.write_text("# Kurallar\n\n## Kurallar\n", encoding="utf-8")
            self.assertTrue(learner.add_rule("Ortak kilit yolu kullan", "Test", rules_path))
            self.assertTrue((root / "Kurallar.md.lock").exists())

            # vault_healer
            proj_dir = root / "300-Projects"
            proj_dir.mkdir()
            note = proj_dir / "Probe.md"
            note.write_text("# Probe\nBody\n", encoding="utf-8")
            healer.lint_frontmatter(root, fix=True)
            self.assertTrue((proj_dir / "Probe.md.lock").exists())

            # _verification
            ver_json = root / "receipt.json"
            _verification.atomic_json(ver_json, {"ok": True})
            self.assertTrue((root / "receipt.json.lock").exists())
            self.assertFalse((root / "receipt.lock").exists())

            # project_registry
            (root / ".claude" / "config").mkdir(parents=True)
            (root / ".claude" / "config" / "hybrid-projects.json").write_text(
                '{"version": 1, "projects": {"probe": {"aliases": [], "note_paths": []}}}',
                encoding="utf-8",
            )
            checkout = root / "repo"
            checkout.mkdir()
            (checkout / "a.py").write_text("def f():\n    pass\n", encoding="utf-8")
            pr.register("probe", checkout, vault=root)
            reg_path = pr.state_path(root)
            self.assertTrue(_portalock.lock_path_for(reg_path).exists())
            self.assertFalse(reg_path.with_suffix(".lock").exists())

            # graph_backend_contract
            bundle = {
                "metadata": {
                    "contract": 1,
                    "project": "probe",
                    "root": str(checkout),
                    "backend": "codegraphcontext",
                    "engine": "tree-sitter",
                    "backend_version": "1",
                    "backend_revision": "r1",
                    "relationship_claim_verified": False,
                    "files": cg.inventory(checkout),
                },
                "graph": {
                    "nodes": [{"id": "n1", "label": "f()", "source_file": "a.py", "source_location": "L1"}],
                    "edges": [],
                },
            }
            gb.publish(bundle, "probe", checkout, vault=root)
            gb_path = gb.candidate_path("probe", checkout, root, "codegraphcontext")
            self.assertTrue(_portalock.lock_path_for(gb_path).exists())
            self.assertFalse(gb_path.with_suffix(".lock").exists())

            # code_syntax
            cs.enrich("probe", checkout, root, Path(sys.executable))
            cs_path = cs.path_for("probe", checkout, root)
            self.assertTrue(_portalock.lock_path_for(cs_path).exists())
            self.assertFalse(cs_path.with_suffix(".lock").exists())

            # antigravity_hooks
            state_dir = root / "ag-state"
            ok_stdout = json.dumps({"hookSpecificOutput": {"additionalContext": "ok"}})
            with patch.object(antigravity_hooks, "STATE_DIR", state_dir), \
                 patch.dict(os.environ, {}, clear=True):
                fake_proc = subprocess.CompletedProcess(["sh"], 0, ok_stdout, "")
                antigravity_hooks.pre_invocation(
                    {"conversationId": "c-lock-test", "invocationNum": 0},
                    runner=lambda *a, **k: fake_proc,
                )
            start_path = state_dir / antigravity_hooks._start_state_path("c-lock-test").name
            self.assertTrue(_portalock.lock_path_for(start_path).exists())
            self.assertFalse(start_path.with_suffix(".lock").exists())


class SweepStaleLocksTests(unittest.TestCase):
    def _touch_age(self, path: Path, age_seconds: float, content: bytes = b"") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return path

    def test_removes_old_empty_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stale = self._touch_age(root / "daily" / "2026-01-01.md.lock", 7200)
            fresh = self._touch_age(root / "daily" / "2026-12-01.md.lock", 60)
            other = self._touch_age(root / "daily" / "2026-01-01.md", 7200)

            removed = _portalock.sweep_stale_locks(root, older_than_seconds=3600, dry_run=False)
            self.assertEqual(removed, [stale])
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(other.exists())

    def test_held_lock_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            held_in_proc = self._touch_age(root / ".claude" / "scripts" / ".state" / "held.lock", 7200)
            held_subproc = self._touch_age(root / "daily" / "subproc.md.lock", 7200)
            unlocked = self._touch_age(root / "daily" / "orphan.md.lock", 7200)

            # Ayri surecte tutulan kilit dosyasi da silinmemeli
            script = (
                "import fcntl, sys\n"
                "from pathlib import Path\n"
                "with Path(sys.argv[1]).open('r+b') as f:\n"
                "    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                "    print('locked', flush=True)\n"
                "    sys.stdin.read()\n"
            )
            with subprocess.Popen(
                [sys.executable, "-c", script, str(held_subproc)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            ) as proc:
                try:
                    assert proc.stdout is not None
                    self.assertEqual(proc.stdout.readline().strip(), "locked")
                    with held_in_proc.open("a+b") as handle, _portalock.exclusive(handle):
                        removed = _portalock.sweep_stale_locks(root, older_than_seconds=3600, dry_run=False)
                finally:
                    if proc.stdin:
                        proc.stdin.close()
                    proc.wait(timeout=5)

            self.assertEqual(removed, [unlocked])
            self.assertTrue(held_in_proc.exists())
            self.assertTrue(held_subproc.exists())
            self.assertFalse(unlocked.exists())

    def test_nonempty_lock_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nonempty = self._touch_age(root / "daily" / "payload.md.lock", 7200, content=b"123")
            removed = _portalock.sweep_stale_locks(root, older_than_seconds=3600, dry_run=False)
            self.assertEqual(removed, [])
            self.assertTrue(nonempty.exists())

    def test_dry_run_reports_without_deleting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stale = self._touch_age(root / "300-Projects" / "Rowl.md.lock", 7200)

            removed = _portalock.sweep_stale_locks(root, older_than_seconds=3600, dry_run=True)
            self.assertEqual(removed, [stale])
            self.assertTrue(stale.exists())

    def test_skips_git_worktrees_directories_and_symlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            git_lock = self._touch_age(root / ".git" / "index.lock", 7200)
            wt_lock = self._touch_age(root / ".claude" / "worktrees" / "wt1" / "a.lock", 7200)
            state_lock = self._touch_age(root / ".claude" / "scripts" / ".state" / "old.lock", 7200)

            lock_dir = root / ".claude" / "scripts" / ".state" / "prompt_count.abc.lock"
            lock_dir.mkdir(parents=True)
            old_stamp = time.time() - 7200
            os.utime(lock_dir, (old_stamp, old_stamp))

            target = self._touch_age(root / "target.txt", 7200)
            sym_lock = root / "daily" / "sym.lock"
            sym_lock.parent.mkdir(parents=True)
            sym_lock.symlink_to(target)

            removed = _portalock.sweep_stale_locks(root, older_than_seconds=3600, dry_run=False)
            self.assertEqual(removed, [state_lock])
            self.assertFalse(state_lock.exists())
            self.assertTrue(git_lock.exists())
            self.assertTrue(wt_lock.exists())
            self.assertTrue(lock_dir.is_dir())
            self.assertTrue(sym_lock.is_symlink())
            self.assertTrue(target.exists())




class SweepInodeGuardTests(unittest.TestCase):
    def test_sweep_skips_when_path_points_to_new_inode(self):
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "x.md.lock"
            lock.write_bytes(b"")
            old = time.time() - 7200
            os.utime(lock, (old, old))
            real_lstat = os.lstat

            def swapped_lstat(path, *a, **k):
                st = real_lstat(path, *a, **k)
                if Path(path) == lock:
                    return os.stat_result((st.st_mode, st.st_ino + 1) + tuple(st)[2:])
                return st

            with patch.object(_portalock.os, "lstat", side_effect=swapped_lstat):
                self.assertFalse(_portalock._try_sweep_lock(lock, time.time() - 3600, False))
            self.assertTrue(lock.exists())


class OpenExclusiveTests(unittest.TestCase):
    def test_open_exclusive_acquires_and_blocks_contender(self):
        with tempfile.TemporaryDirectory() as folder:
            lock_path = Path(folder) / "state.lock"
            with _portalock.open_exclusive(lock_path) as handle:
                self.assertIsNotNone(handle)
                with _portalock.open_exclusive(lock_path, blocking=False) as contender:
                    self.assertIsNone(contender)
            with _portalock.open_exclusive(lock_path, blocking=False) as reacquired:
                self.assertIsNotNone(reacquired)

    def test_open_exclusive_retries_when_unlinked_before_flock(self):
        with tempfile.TemporaryDirectory() as folder:
            lock_path = Path(folder) / "race.lock"
            real_acquire = _portalock.acquire
            attempts = {"count": 0}

            def racing_acquire(handle, blocking=True):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    lock_path.unlink(missing_ok=True)
                return real_acquire(handle, blocking=blocking)

            with patch.object(_portalock, "acquire", side_effect=racing_acquire):
                with _portalock.open_exclusive(lock_path) as handle:
                    self.assertIsNotNone(handle)
                    fd_st = os.fstat(handle.fileno())
                    path_st = os.lstat(lock_path)
                    self.assertEqual((fd_st.st_ino, fd_st.st_dev), (path_st.st_ino, path_st.st_dev))
            self.assertEqual(attempts["count"], 2)

    def test_open_exclusive_raises_after_five_inode_mismatches(self):
        with tempfile.TemporaryDirectory() as folder:
            lock_path = Path(folder) / "swap.lock"
            real_lstat = os.lstat
            calls = {"count": 0}

            def mismatching_lstat(path, *a, **k):
                st = real_lstat(path, *a, **k)
                if Path(path) == lock_path:
                    calls["count"] += 1
                    return os.stat_result((st.st_mode, st.st_ino + calls["count"]) + tuple(st)[2:])
                return st

            with patch.object(_portalock.os, "lstat", side_effect=mismatching_lstat):
                with self.assertRaises(TimeoutError):
                    with _portalock.open_exclusive(lock_path):
                        pass
            self.assertEqual(calls["count"], 5)

    def test_open_exclusive_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "target.txt"
            target.write_text("keep", encoding="utf-8")
            link = root / "sym.lock"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                with _portalock.open_exclusive(link):
                    pass
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")


class SweepDirLocksTests(unittest.TestCase):
    def _touch_age(self, path: Path, age_seconds: float, content: bytes = b"") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return path

    def test_sweep_dir_locks_pattern_and_safety(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            stale = self._touch_age(state / "flush-old.lock", 7200)
            fresh = self._touch_age(state / "flush-fresh.lock", 60)
            nonempty = self._touch_age(state / "flush-nonempty.lock", 7200, b"x")
            other = self._touch_age(state / "antigravity-start-old.json.lock", 7200)
            nested = self._touch_age(state / "sub" / "flush-nested.lock", 7200)
            held = self._touch_age(state / "flush-held.lock", 7200)
            target = self._touch_age(state / "real.txt", 7200)
            sym = state / "flush-sym.lock"
            sym.symlink_to(target)

            with held.open("a+b") as lock_handle, _portalock.exclusive(lock_handle):
                dry = _portalock.sweep_dir_locks(state, older_than_seconds=3600, pattern="flush-*.lock", dry_run=True)
                self.assertEqual(dry, [stale])
                self.assertTrue(stale.exists())

                removed = _portalock.sweep_dir_locks(state, older_than_seconds=3600, pattern="flush-*.lock", dry_run=False)
                self.assertEqual(removed, [stale])

            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(nonempty.exists())
            self.assertTrue(other.exists())
            self.assertTrue(nested.exists())
            self.assertTrue(held.exists())
            self.assertTrue(sym.is_symlink())
            self.assertTrue(target.exists())

if __name__ == "__main__":
    unittest.main()
