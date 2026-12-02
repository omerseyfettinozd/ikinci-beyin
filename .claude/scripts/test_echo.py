#!/usr/bin/env python3
"""Regression tests for echo.py clean command in isolated temporary vaults."""

from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import _portalock

VAULT_ROOT = Path(__file__).resolve().parents[2]
if str(VAULT_ROOT) not in sys.path:
    sys.path.append(str(VAULT_ROOT))

import echo
import memory_maintain

SCRIPTS = Path(__file__).resolve().parent
from contextlib import redirect_stdout
import json


class EchoCleanTests(unittest.TestCase):
    def _make_file(self, path: Path, age_seconds: float, content: bytes = b"") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
        return path

    def test_clean_sweeps_vault_locks_and_stale_state_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = root / ".claude" / "scripts" / ".state"

            # Kasa geneli kilitler (esik: 1 saat)
            old_daily_lock = self._make_file(root / "daily" / "2026-10-01.md.lock", 7200)
            old_state_lock = self._make_file(state / "stale.lock", 7200)
            fresh_lock = self._make_file(root / "daily" / "2026-12-01.md.lock", 1200)
            nonempty_lock = self._make_file(state / "nonempty.lock", 7200, b"x")
            held_lock = self._make_file(root / "300-Projects" / "held.md.lock", 7200)
            git_lock = self._make_file(root / ".git" / "index.lock", 7200)
            wt_lock = self._make_file(root / ".claude" / "worktrees" / "wt" / "x.lock", 7200)

            # .state kokundeki dosyalari hazirla
            flush_old = self._make_file(state / "flush-old.json", 4 * 86400, b"{}")
            flush_fresh = self._make_file(state / "flush-fresh.json", 2 * 86400, b"{}")
            start_old = self._make_file(state / "session_start_time.abc", 8 * 86400, b"1")
            start_fresh = self._make_file(state / "session_start_time.def", 5 * 86400, b"1")
            prompt_old = self._make_file(state / "prompt_count.abc", 8 * 86400, b"3")
            prompt_fresh = self._make_file(state / "prompt_count.def", 5 * 86400, b"3")
            ag_old = self._make_file(state / "antigravity-conv1.json", 8 * 86400, b"{}")
            ag_start_old = self._make_file(state / "antigravity-start-conv1.json", 8 * 86400, b"{}")
            ag_fresh = self._make_file(state / "antigravity-conv2.json", 5 * 86400, b"{}")
            health_old = self._make_file(state / "health.json", 30 * 86400, b"{}")
            nested_state = self._make_file(state / "sub" / "session_start_time.nested", 30 * 86400, b"1")

            # Shell kilit dizini (.lock biten dizin) cokmemeli ve silinmemeli
            prompt_dir_lock = state / "prompt_count.abc.lock"
            prompt_dir_lock.mkdir(parents=True)
            old_stamp = time.time() - (8 * 86400)
            os.utime(prompt_dir_lock, (old_stamp, old_stamp))

            with held_lock.open("a+b") as handle, _portalock.exclusive(handle):
                # dry-run hicbir seyi silmemeli
                buf_dry = io.StringIO()
                with contextlib.redirect_stdout(buf_dry):
                    dry_summary = echo.run_clean(dry_run=True, vault_root=root, all_locks=True)

                self.assertEqual(set(dry_summary["locks"]), {old_state_lock, old_daily_lock})
                self.assertEqual(dry_summary["flush_dumps"], 1)
                self.assertEqual(dry_summary["state_files"], 4)
                self.assertIn("Would delete: 2 orphaned locks, 1 stale flush dumps, 4 stale state files.", buf_dry.getvalue())
                for p in (old_daily_lock, old_state_lock, flush_old, start_old, prompt_old, ag_old, ag_start_old):
                    self.assertTrue(p.exists(), f"dry-run silmemeliydi: {p}")

                # gercek temizlik
                buf_real = io.StringIO()
                with contextlib.redirect_stdout(buf_real):
                    with patch.object(echo, "_busy_vault_processes", return_value=[]):
                        real_summary = echo.run_clean(dry_run=False, vault_root=root, all_locks=True)

            self.assertEqual(set(real_summary["locks"]), {old_state_lock, old_daily_lock})
            self.assertEqual(real_summary["flush_dumps"], 1)
            self.assertEqual(real_summary["state_files"], 4)
            self.assertIn("Deleted: 2 orphaned locks, 1 stale flush dumps, 4 stale state files.", buf_real.getvalue())

            for deleted in (old_daily_lock, old_state_lock, flush_old, start_old, prompt_old, ag_old, ag_start_old):
                self.assertFalse(deleted.exists(), f"silinmeliydi: {deleted}")

            for kept in (
                fresh_lock,
                nonempty_lock,
                held_lock,
                git_lock,
                wt_lock,
                flush_fresh,
                start_fresh,
                prompt_fresh,
                ag_fresh,
                health_old,
                nested_state,
                prompt_dir_lock,
            ):
                self.assertTrue(kept.exists(), f"korunmaliydi: {kept}")

    def test_clean_cli_respects_dry_run_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = root / ".claude" / "scripts" / ".state"
            stale_lock = self._make_file(root / "daily" / "2026-10-01.md.lock", 7200)

            with patch.object(echo, "VAULT_ROOT", root), \
                 patch.object(echo, "STATE_DIR", state), \
                 patch.object(sys, "argv", ["echo.py", "clean", "--locks", "--dry-run"]):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    echo.main()

            self.assertTrue(stale_lock.exists())
            self.assertIn("Would delete: 1 orphaned locks", buf.getvalue())

            with patch.object(echo, "VAULT_ROOT", root), \
                 patch.object(echo, "STATE_DIR", state), \
                 patch.object(echo, "_busy_vault_processes", return_value=[]), \
                 patch.object(sys, "argv", ["echo.py", "clean", "--locks"]):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    echo.main()

            self.assertFalse(stale_lock.exists())
            self.assertIn("Deleted: 1 orphaned locks", buf.getvalue())

    def test_default_clean_touches_only_state_root_locks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = root / ".claude" / "scripts" / ".state"
            state_lock = self._make_file(state / "stale.lock", 7200)
            daily_lock = self._make_file(root / "daily" / "2026-10-01.md.lock", 7200)
            with contextlib.redirect_stdout(io.StringIO()):
                summary = echo.run_clean(dry_run=False, vault_root=root)
            self.assertEqual(summary["locks"], [state_lock])
            self.assertFalse(state_lock.exists())
            self.assertTrue(daily_lock.exists())

    def test_vault_wide_sweep_skipped_while_vault_scripts_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily_lock = self._make_file(root / "daily" / "2026-10-01.md.lock", 7200)
            buf = io.StringIO()
            with patch.object(echo, "_busy_vault_processes", return_value=[4242]), \
                 contextlib.redirect_stdout(buf):
                summary = echo.run_clean(dry_run=False, vault_root=root, all_locks=True)
            self.assertEqual(summary["locks"], [])
            self.assertTrue(daily_lock.exists())
            self.assertIn("kilitler atlandi", buf.getvalue())


class EchoQueueUnretireTests(unittest.TestCase):
    def _write_registry(self, companion: Path, records: dict) -> Path:
        companion.mkdir(parents=True, exist_ok=True)
        path = companion / "Memory-Records.json"
        path.write_text(
            json.dumps({"version": 1, "records": records}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def test_queue_unretire_restores_matching_retired_record_in_isolated_vault(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            state = root / ".claude" / "scripts" / ".state"
            records = {
                "r1": {
                    "id": "r1",
                    "kind": "tasks",
                    "text": "P1 oyuncu sozlesmesi matrisi",
                    "checked": False,
                    "retired": True,
                    "retired_reason": "gecici",
                    "retired_on": "2026-10-01",
                },
                "r2": {
                    "id": "r2",
                    "kind": "tasks",
                    "text": "Baska bir emekli kayit",
                    "checked": False,
                    "retired": True,
                    "retired_reason": "eski",
                    "retired_on": "2026-10-01",
                },
            }
            registry_path = self._write_registry(companion, records)

            out = io.StringIO()
            with patch.multiple(echo, SCRIPTS_DIR=SCRIPTS, STATE_DIR=state, COMPANION_DIR=companion):
                with redirect_stdout(out):
                    echo.main(["queue", "unretire", "oyuncu"])

            import memory_maintain
            data = memory_maintain.load_registry_with_archive(registry_path)["records"]
            for field in ("retired", "retired_reason", "retired_on"):
                self.assertNotIn(field, data["r1"])
            self.assertTrue(data["r2"]["retired"])
            self.assertIn("Kuyruğa geri alındı (1): r1", out.getvalue())

    def test_queue_unretire_rejects_empty_needle_without_modifying_records(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            state = root / ".claude" / "scripts" / ".state"
            registry_path = self._write_registry(
                companion,
                {
                    "r1": {
                        "id": "r1",
                        "kind": "tasks",
                        "text": "Korunacak emekli kayit",
                        "checked": False,
                        "retired": True,
                        "retired_reason": "gecici",
                        "retired_on": "2026-10-01",
                    }
                },
            )
            before = registry_path.read_bytes()

            with patch.multiple(echo, SCRIPTS_DIR=SCRIPTS, STATE_DIR=state, COMPANION_DIR=companion):
                with redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit) as ctx:
                        echo.main(["queue", "unretire", "   "])
            self.assertNotEqual(ctx.exception.code, 0)
            self.assertEqual(registry_path.read_bytes(), before)

    def test_queue_unretire_no_match_leaves_registry_untouched_and_matches_review_hint(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            state = root / ".claude" / "scripts" / ".state"
            registry_path = self._write_registry(companion, {})
            before = registry_path.read_bytes()

            out = io.StringIO()
            with patch.multiple(echo, SCRIPTS_DIR=SCRIPTS, STATE_DIR=state, COMPANION_DIR=companion):
                with redirect_stdout(out):
                    echo.main(["queue", "unretire", "olmayan"])

            self.assertEqual(registry_path.read_bytes(), before)
            self.assertIn("Eşleşen retired kayıt bulunamadı", out.getvalue())

        review = memory_maintain.build_review([], [], [], [], {"karantina": []}, False, "test")
        self.assertIn('echo.py queue unretire "<metin>"', review)



if __name__ == "__main__":
    unittest.main()
