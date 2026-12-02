"""Unit tests for render_codex_hooks.py.

Kapsam: komut alıntılama (posix/windows), yalnizca kendi kayıtlarını
temizleme, yabancı kancaları koruma, girdi doğrulama ve atomik yazma.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import render_codex_hooks as rch


class CommandTests(unittest.TestCase):
    def test_posix_uses_shell_quoting(self):
        out = rch._command(Path("/vault/.codex/hooks/session-start.sh"), "posix")
        self.assertEqual(out, "/vault/.codex/hooks/session-start.sh")

    def test_posix_quotes_path_with_spaces(self):
        out = rch._command(Path("/va ult/.codex/hooks/x.sh"), "posix")
        self.assertIn("'", out)
        self.assertIn("va ult", out)

    def test_windows_uses_pwsh_and_quotes(self):
        out = rch._command(Path("C:/vault/.claude/hooks/session-start.ps1"), "windows")
        self.assertTrue(out.startswith("pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "))
        self.assertIn('"C:/vault/.claude/hooks/session-start.ps1"', out)

    def test_windows_escapes_inner_quotes(self):
        out = rch._command(Path('C:/a"b/session-end.ps1'), "windows")
        self.assertIn('\\"', out)
        self.assertEqual(out.count('"') - out.count('\\"'), 2)


class ManagedTests(unittest.TestCase):
    def test_recognises_our_hook_paths(self):
        self.assertTrue(rch._managed("/vault/.codex/hooks/session-end.sh"))
        self.assertTrue(rch._managed("/vault/.claude/hooks/session-start.ps1"))

    def test_backslash_paths_recognised(self):
        self.assertTrue(rch._managed("C:\\vault\\.codex\\hooks\\pre-compact.sh"))

    def test_foreign_command_not_managed(self):
        self.assertFalse(rch._managed("/vault/hooks/basarili.sh"))
        self.assertFalse(rch._managed(""))

    def test_similar_but_different_name_not_managed(self):
        self.assertFalse(rch._managed("/vault/.codex/hooks/session-end.sh.bak"))


class RenderTests(unittest.TestCase):
    def _vault(self, folder):
        root = Path(folder)
        (root / ".codex").mkdir()
        return root

    def _hooks(self, payload):
        return {event: matcher["hooks"][0]
                for event, matchers in payload["hooks"].items()
                for matcher in matchers}

    def test_all_events_registered(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            payload = rch.render(root, "posix")
            for event, (stem, timeout, status) in rch.HOOKS.items():
                entry = self._hooks(payload)[event]
                self.assertEqual(entry["timeout"], timeout)
                self.assertEqual(entry["statusMessage"], status)
                self.assertTrue(entry["command"].endswith(f"{stem}.sh"))

    def test_windows_platform_uses_ps1_and_claude_dir(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            payload = rch.render(root, "windows")
            entry = self._hooks(payload)["SessionStart"]
            self.assertIn("session-start.ps1", entry["command"])
            self.assertIn(".claude", entry["command"])

    def test_missing_vault_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError) as ctx:
                rch.render(Path(folder) / "yok", "posix")
            self.assertIn("vault-not-directory", str(ctx.exception))

    def test_root_not_object_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                rch.render(root, "posix")
            self.assertIn("codex-hooks-root-not-object", str(ctx.exception))

    def test_hooks_not_object_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text(
                json.dumps({"hooks": 5}), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                rch.render(root, "posix")
            self.assertIn("codex-hooks-not-object", str(ctx.exception))

    def test_event_not_list_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text(
                json.dumps({"hooks": {"SessionStart": {"a": 1}}}), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                rch.render(root, "posix")
            self.assertIn("codex-hook-event-not-list", str(ctx.exception))

    def test_our_own_registrations_are_not_duplicated(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            rch.write(root, "posix")
            second = rch.write(root, "posix")
            payload = json.loads(second.read_text(encoding="utf-8"))
            for event in rch.HOOKS:
                self.assertEqual(len(payload["hooks"][event]), 1, event)

    def test_foreign_hook_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text(json.dumps({
                "hooks": {
                    "SessionStart": [
                        {"hooks": [{"type": "command",
                                    "command": "/vault/hooks/basarili.sh",
                                    "timeout": 7}]}
                    ]
                }
            }), encoding="utf-8")
            payload = rch.render(root, "posix")
            commands = [e["command"] for m in payload["hooks"]["SessionStart"]
                        for e in m["hooks"]]
            self.assertIn("/vault/hooks/basarili.sh", commands)

    def test_foreign_event_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text(json.dumps({
                "hooks": {"Stop": [{"hooks": [{"type": "command",
                                               "command": "/x/y.sh"}]}]}
            }), encoding="utf-8")
            payload = rch.render(root, "posix")
            self.assertIn("Stop", payload["hooks"])

    def test_non_dict_matcher_survives(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text(json.dumps({
                "hooks": {"SessionStart": ["ham", {"hooks": []}]}
            }), encoding="utf-8")
            payload = rch.render(root, "posix")
            self.assertIn("ham", payload["hooks"]["SessionStart"])

    def test_existing_description_not_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            (root / ".codex" / "hooks.json").write_text(
                json.dumps({"description": "ozel"}), encoding="utf-8")
            payload = rch.render(root, "posix")
            self.assertEqual(payload["description"], "ozel")

    def test_description_added_when_absent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            payload = rch.render(root, "posix")
            self.assertIn("Codex", payload["description"])


class WriteTests(unittest.TestCase):
    def test_creates_file_and_parents(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destination = rch.write(root, "posix")
            self.assertTrue(destination.is_file())
            self.assertEqual(destination.name, "hooks.json")
            self.assertTrue(json.loads(destination.read_text(encoding="utf-8")))

    def test_written_payload_matches_render(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destination = rch.write(root, "posix")
            self.assertEqual(json.loads(destination.read_text(encoding="utf-8")),
                             rch.render(root, "posix"))

    def test_no_temporary_file_left_behind(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rch.write(root, "posix")
            leftovers = [p.name for p in (root / ".codex").iterdir()
                         if p.name.startswith(".hooks.")]
            self.assertEqual(leftovers, [])

    def test_replace_failure_cleans_up_temporary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("os.replace", side_effect=OSError("beklenmedik")):
                with self.assertRaises(OSError):
                    rch.write(root, "posix")
            leftovers = [p.name for p in (root / ".codex").iterdir()
                         if p.name.startswith(".hooks.")]
            self.assertEqual(leftovers, [])

    def test_output_is_utf8_without_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destination = rch.write(root, "posix")
            body = destination.read_text(encoding="utf-8")
            self.assertIn("Beyin", body)


if __name__ == "__main__":
    unittest.main()
