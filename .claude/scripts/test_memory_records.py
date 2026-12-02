"""Isolated unit tests for memory_records.py CLI and validation."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory_records

VALID_ID = "a" * 24
OTHER_ID = "b" * 24
SHA_A = "1" * 64
SHA_B = "2" * 64
SHA_C = "3" * 64
SHA_Q = "4" * 64


class MemoryRecordsCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault = Path(self._tmp.name)
        self.companion = self.vault / "🔮 850-Companion"
        self.companion.mkdir(parents=True)

    def _run_expect_exit(self, argv: list[str], expected_code: int = 2) -> tuple[str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                memory_records.main_with_argv(argv)
        self.assertEqual(ctx.exception.code, expected_code)
        return stdout.getvalue(), stderr.getvalue()

    def test_bounded_line_rejects_blank_multiline_and_overlong(self) -> None:
        self.assertTrue(memory_records._bounded_line("ok", 10))
        self.assertTrue(memory_records._bounded_line("a" * 10, 10))
        self.assertFalse(memory_records._bounded_line(None, 10))
        self.assertFalse(memory_records._bounded_line(123, 10))
        self.assertFalse(memory_records._bounded_line("   ", 10))
        self.assertFalse(memory_records._bounded_line("a" * 11, 10))
        self.assertFalse(memory_records._bounded_line("line1\nline2", 20))
        self.assertFalse(memory_records._bounded_line("line1\rline2", 20))

    def test_list_action_handles_missing_and_populated_registry(self) -> None:
        with patch.object(memory_records.memory, "COMPANION", self.companion):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                memory_records.main_with_argv(["list"])
            self.assertEqual(stdout.getvalue(), "")

            records = {
                VALID_ID: {
                    "kind": "tasks",
                    "checked": False,
                    "text": "ham metin",
                    "display_text": "görünen metin",
                },
                OTHER_ID: {
                    "kind": "decisions",
                    "checked": True,
                    "text": "karar metni",
                },
            }
            (self.companion / "Memory-Records.json").write_text(
                json.dumps({"version": 1, "records": records}, ensure_ascii=False),
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                memory_records.main_with_argv(["list"])
            lines = stdout.getvalue().splitlines()
            self.assertEqual(
                lines,
                [
                    f"{VALID_ID} tasks open görünen metin",
                    f"{OTHER_ID} decisions done karar metni",
                ],
            )

    def test_legacy_actions_validation_and_forwarding(self) -> None:
        _, err = self._run_expect_exit(["done"])
        self.assertIn("exact record ID", err)

        _, err = self._run_expect_exit(["edit", VALID_ID])
        self.assertIn("--text", err)

        _, err = self._run_expect_exit(["supersede", VALID_ID, "--replacement", OTHER_ID])
        self.assertIn("--reason", err)

        with patch.object(memory_records.memory, "edit_record") as edit_mock:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                memory_records.main_with_argv([
                    "done", VALID_ID,
                    "--text", "tamamlandı",
                    "--reason", "kanıtlandı",
                    "--evidence-file", "daily/2026-12-02.md",
                    "--evidence-sha256", SHA_A,
                ])
            self.assertIn(f"Record updated: {VALID_ID}", stdout.getvalue())
            edit_mock.assert_called_once_with(
                VALID_ID,
                text="tamamlandı",
                checked=True,
                superseded_by=None,
                reason="kanıtlandı",
                closure_evidence={"file": "daily/2026-12-02.md", "sha256": SHA_A},
            )

            edit_mock.reset_mock()
            with contextlib.redirect_stdout(io.StringIO()):
                memory_records.main_with_argv(["reopen", VALID_ID, "--reason", "eksik"])
            edit_mock.assert_called_once_with(
                VALID_ID,
                text=None,
                checked=False,
                superseded_by=None,
                reason="eksik",
                closure_evidence=None,
            )

            edit_mock.reset_mock()
            with contextlib.redirect_stdout(io.StringIO()):
                memory_records.main_with_argv([
                    "supersede", VALID_ID,
                    "--replacement", OTHER_ID,
                    "--reason", "yenilendi",
                ])
            edit_mock.assert_called_once_with(
                VALID_ID,
                text=None,
                checked=None,
                superseded_by=OTHER_ID,
                reason="yenilendi",
                closure_evidence=None,
            )

    def test_legacy_action_error_exits_with_code_1(self) -> None:
        with patch.object(memory_records.memory, "edit_record", side_effect=ValueError("bad-state")):
            _, err = self._run_expect_exit(["reopen", VALID_ID], expected_code=1)
        self.assertIn("Scoped record update failed: ValueError: bad-state", err)

    def test_reopen_scoped_validation_and_forwarding(self) -> None:
        base_args = [
            "reopen-scoped", VALID_ID,
            "--expected-record-sha256", SHA_A,
            "--expected-registry-sha256", SHA_B,
            "--actor", "audit-agent",
            "--reason", "kanıt yetersiz",
            "--evidence-file", "daily/2026-12-02.md",
            "--evidence-sha256", SHA_C,
            "--vault", str(self.vault),
            "--dry-run", "true",
        ]

        bad_cases = [
            (["reopen-scoped", "not-hex", *base_args[2:]], "24-hex"),
            ([*base_args[:2], "--expected-record-sha256", "xyz", *base_args[4:]], "64-hex"),
            ([*base_args[:4], "--expected-registry-sha256", "xyz", *base_args[6:]], "64-hex"),
            ([*base_args[:6], "--actor", "a\nb", *base_args[8:]], "--actor"),
            ([*base_args[:8], "--reason", "r" * 2001, *base_args[10:]], "--reason"),
            ([*base_args[:10], "--evidence-file", "   ", *base_args[12:]], "--evidence-file"),
            ([*base_args[:12], "--evidence-sha256", "short", *base_args[14:]], "--evidence-sha256"),
            ([*base_args[:14], "--vault", "  ", *base_args[16:]], "--vault"),
        ]
        for argv, expected in bad_cases:
            _, err = self._run_expect_exit(argv)
            self.assertIn(expected, err)

        payload = {"status": "dry-run", "record_id": VALID_ID}
        with patch.object(memory_records.memory, "reopen_record_scoped", return_value=payload) as fn:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                memory_records.main_with_argv(base_args)
            self.assertEqual(json.loads(stdout.getvalue()), payload)
            fn.assert_called_once_with(
                VALID_ID,
                expected_record_sha256=SHA_A,
                actor="audit-agent",
                reason="kanıt yetersiz",
                review_evidence={"file": "daily/2026-12-02.md", "sha256": SHA_C},
                vault=self.vault,
                expected_registry_sha256=SHA_B,
                dry_run=True,
            )

    def test_project_scoped_validation_and_forwarding(self) -> None:
        empty_manifest = self.companion / "empty.json"
        empty_manifest.write_text("{}", encoding="utf-8")
        _, err = self._run_expect_exit([
            "project-scoped", "--manifest", str(empty_manifest),
            "--expected-queue-sha256", SHA_Q,
            "--vault", str(self.vault), "--dry-run", "false",
        ])
        self.assertIn("non-empty JSON object", err)

        valid_manifest = self.companion / "valid.json"
        manifest_data = {VALID_ID: SHA_A}
        valid_manifest.write_text(json.dumps(manifest_data), encoding="utf-8")

        _, err = self._run_expect_exit([
            "project-scoped", "--manifest", str(valid_manifest),
            "--expected-queue-sha256", "bad",
            "--vault", str(self.vault), "--dry-run", "false",
        ])
        self.assertIn("--expected-queue-sha256", err)

        result = {"status": "projected", "record_ids": [VALID_ID]}
        with patch.object(memory_records.memory, "publish_scoped_queue", return_value=result) as fn:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                memory_records.main_with_argv([
                    "project-scoped", "--manifest", str(valid_manifest),
                    "--expected-queue-sha256", SHA_Q,
                    "--vault", str(self.vault), "--dry-run", "false",
                ])
            self.assertEqual(json.loads(stdout.getvalue()), result)
            fn.assert_called_once_with(
                manifest_data,
                expected_queue_sha256=SHA_Q,
                vault=self.vault,
                dry_run=False,
            )


if __name__ == "__main__":
    unittest.main()
