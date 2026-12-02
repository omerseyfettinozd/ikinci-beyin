#!/usr/bin/env python3
"""Unit tests for agent_context.py."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_context as ac
import project_registry as pr


class AgentContextSourceLinksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "checkout"
        self.root.mkdir()

    def test_attach_source_links_unresolved_when_root_none(self):
        result = {"notes": {"results": [{"path": "note.md"}]}}
        ac.attach_source_links(result, None, {"note.md": ["file.py"]})
        links = result["notes"]["results"][0]["source_links"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["status"], "root-unresolved")
        self.assertFalse(links[0]["claim_verified"])

    def test_attach_source_links_present_with_sha(self):
        code_file = self.root / "helper.py"
        content = b"def helper(): pass\n"
        code_file.write_bytes(content)
        expected_sha = hashlib.sha256(content).hexdigest()

        result = {"notes": {"results": [{"path": "note.md"}]}}
        ac.attach_source_links(result, self.root, {"note.md": ["helper.py"]})
        links = result["notes"]["results"][0]["source_links"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["status"], "present")
        self.assertEqual(links[0]["sha256"], expected_sha)
        self.assertFalse(links[0]["claim_verified"])

    def test_attach_source_links_missing_file(self):
        result = {"notes": {"results": [{"path": "note.md"}]}}
        ac.attach_source_links(result, self.root, {"note.md": ["nonexistent.py"]})
        links = result["notes"]["results"][0]["source_links"]
        self.assertEqual(links[0]["status"], "missing")

    def test_attach_source_links_unsafe_symlink_or_escape(self):
        outside = Path(self.tmp.name) / "outside.py"
        outside.write_text("secret")
        symlink = self.root / "linked.py"
        symlink.symlink_to(outside)

        result = {"notes": {"results": [{"path": "note.md"}]}}
        ac.attach_source_links(result, self.root, {"note.md": ["linked.py", "../outside.py"]})
        links = result["notes"]["results"][0]["source_links"]
        self.assertEqual(links[0]["status"], "unsafe-path")
        self.assertEqual(links[1]["status"], "unsafe-path")

    def test_attach_source_links_over_budget(self):
        large_file = self.root / "large.bin"
        large_file.write_bytes(b"x" * (1024 * 1024 + 10))

        result = {"notes": {"results": [{"path": "note.md"}]}}
        ac.attach_source_links(result, self.root, {"note.md": ["large.bin"]})
        links = result["notes"]["results"][0]["source_links"]
        self.assertEqual(links[0]["status"], "over-read-budget")


class AgentContextRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name) / "vault"
        (self.vault / ".claude/config").mkdir(parents=True)
        self.manifest = self.vault / ".claude/config/hybrid-projects.json"
        self.manifest.write_text(json.dumps({
            "version": 1,
            "projects": {
                "test-project": {
                    "aliases": ["Test Project"],
                    "note_paths": ["300-Projects/test.md"],
                    "note_sources": {"300-Projects/test.md": ["test.py"]},
                }
            }
        }))
        self.root = Path(self.tmp.name) / "checkout"
        self.root.mkdir()
        (self.root / "test.py").write_text("def run(): pass\n")
        (self.vault / "300-Projects").mkdir()
        (self.vault / "300-Projects/test.md").write_text("---\ntype: note\n---\ncontent about run")

    def test_refresh_validation(self):
        with self.assertRaisesRegex(ValueError, "candidate-refresh-requires-explicit-backend-export"):
            ac.run("query", "test-project", root=self.root, refresh=True, backend="libclang", symbol="run", vault=self.vault)

        with self.assertRaisesRegex(ValueError, "refresh-requires-explicit-symbol-graph"):
            ac.run("query", "test-project", root=self.root, refresh=True, symbol=None, vault=self.vault)

        with self.assertRaisesRegex(ValueError, "refresh-requires-explicit-symbol-graph"):
            ac.run("query", "test-project", root=self.root, refresh=True, mode="notes", symbol="run", vault=self.vault)

    def test_run_notes_mode_attaches_routing_and_policy(self):
        pr.register("test-project", self.root, None, self.vault)
        result = ac.run("content", "test-project", root=self.root, vault=self.vault)
        self.assertEqual(result["mode"], "notes")
        self.assertIn("routing", result)
        self.assertIn("verification_policy", result)
        self.assertEqual(result["routing"]["project"], "test-project")
        notes = result.get("notes", {}).get("results", [])
        self.assertTrue(len(notes) >= 1)
        self.assertFalse(notes[0]["claim_verified"])
        self.assertIn("source_links", notes[0])

    def test_run_degraded_when_route_not_ready_in_code_mode(self):
        # Without registering, route status is unbound-project
        result = ac.run("query", "test-project", mode="code", symbol="run", vault=self.vault)
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["code_graph"]["status"], "unbound-project")

    def test_run_with_maintenance_refresh_failure(self):
        pr.register("test-project", self.root, None, self.vault)
        with patch("agent_context.im.refresh", side_effect=ValueError("refresh failed")):
            result = ac.run("query", "test-project", root=self.root, symbol="run", refresh=True, vault=self.vault)
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["maintenance"]["status"], "failed")


class AgentContextMainTests(unittest.TestCase):
    def test_main_cli_json_success(self):
        mock_result = {"status": "ok", "routing": {"project": "p"}, "notes": {"results": []}}
        with patch("agent_context.run", return_value=mock_result):
            out = io.StringIO()
            with patch("sys.stdout", out):
                ret = ac.main(["dummy_query", "--project", "p", "--json"])
            self.assertEqual(ret, 0)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed["status"], "ok")
            self.assertIn("routing", parsed)

    def test_main_cli_human_render_success(self):
        mock_result = {"status": "ok", "routing": {"project": "p"}, "mode": "notes", "notes": {"results": []}}
        with patch("agent_context.run", return_value=mock_result), \
             patch("agent_context.hq.render", return_value="Rendered Notes"):
            out = io.StringIO()
            with patch("sys.stdout", out):
                ret = ac.main(["dummy_query", "--project", "p"])
            self.assertEqual(ret, 0)
            self.assertIn("Rendered Notes", out.getvalue())
            self.assertIn("Routing:", out.getvalue())

    def test_main_cli_degraded_exit_code_2(self):
        mock_result = {"status": "degraded", "routing": {"project": "p"}, "notes": {"results": []}}
        with patch("agent_context.run", return_value=mock_result):
            out = io.StringIO()
            with patch("sys.stdout", out):
                ret = ac.main(["dummy_query", "--project", "p", "--mode", "code", "--symbol", "sym", "--json"])
            self.assertEqual(ret, 2)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed["status"], "degraded")

    def test_main_cli_error_exit_code_1(self):
        with patch("agent_context.run", side_effect=ValueError("invalid-args")):
            out = io.StringIO()
            with patch("sys.stdout", out):
                ret = ac.main(["dummy_query", "--refresh", "--mode", "notes"])
            self.assertEqual(ret, 1)
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed["error"], "invalid-args")


if __name__ == "__main__":
    unittest.main()
