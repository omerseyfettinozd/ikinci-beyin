"""Isolated unit tests for context_rules.py."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import context_rules


class ContextRulesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault = Path(self._tmp.name)
        self.companion = self.vault / "🔮 850-Companion"
        self.companion.mkdir(parents=True)
        (self.vault / ".claude" / "config").mkdir(parents=True)

    def _write_common(self, content: str) -> None:
        (self.companion / "Kurallar.md").write_text(content, encoding="utf-8")

    def _write_scoped(self, content: str) -> None:
        (self.companion / "Scoped-Rules.md").write_text(content, encoding="utf-8")

    def _write_manifest(self, payload: object) -> None:
        path = self.vault / ".claude" / "config" / "hybrid-projects.json"
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_norm_handles_turkish_chars_and_separators(self) -> None:
        self.assertEqual(context_rules._norm(None), "")
        self.assertEqual(context_rules._norm("   "), "")
        self.assertEqual(context_rules._norm("İkinci_Beyin  Sistem"), "ikinci-beyin-sistem")
        self.assertEqual(context_rules._norm("IĞDIR ÇĞIÖŞÜ"), "igdir-cgiosu")
        self.assertEqual(context_rules._norm("I\u0307stanbul"), "istanbul")

    def test_scoped_headings_and_corrupt_files_fail_safe(self) -> None:
        self.assertEqual(context_rules._scoped_headings(self.vault), [])
        self.assertEqual(context_rules._load_manifest_projects(self.vault), {})

        # Invalid UTF-8 in Scoped-Rules.md must not crash
        (self.companion / "Scoped-Rules.md").write_bytes(b"\xff\xfe\x00")
        self.assertEqual(context_rules._scoped_headings(self.vault), [])

        # Corrupt JSON or wrong type in hybrid-projects.json must return {}
        self._write_manifest("{not-json")
        self.assertEqual(context_rules._load_manifest_projects(self.vault), {})
        self._write_manifest({"projects": ["not-a-dict"]})
        self.assertEqual(context_rules._load_manifest_projects(self.vault), {})

        self._write_scoped("# Title\n## First Scope\n### Sub\n##   \n## İkinci Kapsam\n")
        self.assertEqual(
            context_rules._scoped_headings(self.vault),
            ["First Scope", "İkinci Kapsam"],
        )

    def test_project_scope_resolves_builtin_heading_and_manifest_aliases(self) -> None:
        self._write_scoped("## Pc Eye\n- **kural:** Ekran kuralı.\n")
        self._write_manifest({
            "projects": {
                "pc-eye": {"aliases": ["PCEYE", "Masaüstü Göz"]},
                "custom-app": {"aliases": ["Özel Uygulama"]},
            }
        })

        self.assertIsNone(context_rules.project_scope(None, vault=self.vault))
        self.assertIsNone(context_rules.project_scope("unknown-proj", vault=self.vault))
        self.assertEqual(context_rules.project_scope("rowl-engine", vault=self.vault), "rowl")
        self.assertEqual(context_rules.project_scope("KML", vault=self.vault), "linux")
        self.assertEqual(context_rules.project_scope("PCEYE", vault=self.vault), "pc-eye")
        self.assertEqual(context_rules.project_scope("Masaüstü Göz", vault=self.vault), "pc-eye")
        self.assertEqual(context_rules.project_scope("Özel Uygulama", vault=self.vault), "custom-app")

    def test_read_rules_filters_selected_scopes_and_deduplicates(self) -> None:
        self._write_common(
            "# Ortak\n"
            "- **kural:** Ortak kural bir.\n"
            "- normal madde sayilmaz\n"
            "  - **kural:** Ortak kural bir.\n"
            "- **kural:** Ortak kural iki.\n"
        )
        self._write_scoped(
            "## Rowl Engine\n"
            "- **kural:** Rowl kuralı.\n"
            "- **kural:** Ortak kural iki.\n"
            "## Kontrol Merkezi Linux\n"
            "- **kural:** Linux kuralı.\n"
            "## Özel Başlık\n"
            "- **kural:** Özel kural.\n"
        )
        self._write_manifest({
            "projects": {
                "my-proj": {"aliases": ["Özel Başlık"]},
            }
        })

        # No project / scope -> only common rules, deduplicated
        self.assertEqual(
            context_rules.read_rules(self.vault),
            ["- **kural:** Ortak kural bir.", "- **kural:** Ortak kural iki."],
        )

        # Project via manifest alias + explicit extra scope
        rules = context_rules.read_rules(
            self.vault, project="my-proj", scopes=("rowl",)
        )
        self.assertEqual(
            rules,
            [
                "- **kural:** Ortak kural bir.",
                "- **kural:** Ortak kural iki.",
                "- **kural:** Rowl kuralı.",
                "- **kural:** Özel kural.",
            ],
        )
        self.assertNotIn("- **kural:** Linux kuralı.", rules)

    def test_read_rules_without_common_file_returns_scoped_only(self) -> None:
        self._write_scoped("## Ajan altyapısı\n- **kural:** Altyapı kuralı.\n")
        self.assertEqual(
            context_rules.read_rules(self.vault, scopes=("infrastructure",)),
            ["- **kural:** Altyapı kuralı."],
        )

    def test_cli_main_respects_vault_env_and_invalid_scope(self) -> None:
        self._write_common("- **kural:** Genel.\n")
        self._write_scoped("## Rowl Engine\n- **kural:** Rowl.\n## Other\n- **kural:** Other.\n")

        stdout = io.StringIO()
        env = {**os.environ, "AI_PROJECT": "rowl-engine", "PROJECT_NAME": "ignored"}
        with patch.dict(os.environ, env, clear=True):
            with patch.object(sys, "argv", ["context_rules.py", "--vault", str(self.vault)]):
                with contextlib.redirect_stdout(stdout):
                    context_rules.main()
        self.assertEqual(stdout.getvalue().splitlines(), ["- **kural:** Genel.", "- **kural:** Rowl."])

        # Explicit --scope validation against vault choices
        stderr = io.StringIO()
        with patch.object(
            sys,
            "argv",
            ["context_rules.py", "--vault", str(self.vault), "--scope", "nonexistent-scope"],
        ):
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as ctx:
                    context_rules.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("invalid choice", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
