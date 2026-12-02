"""Unit tests for _config.py central configuration and helpers."""
import datetime as dt
import unittest
from pathlib import Path

import _config


class ConfigTests(unittest.TestCase):
    def test_constants_paths(self):
        """All directory constants should be Path objects and reside under VAULT."""
        self.assertIsInstance(_config.VAULT, Path)
        self.assertIsInstance(_config.SCRIPTS_DIR, Path)
        self.assertIsInstance(_config.STATE_DIR, Path)
        self.assertIsInstance(_config.COMPANION_DIR, Path)
        self.assertIsInstance(_config.DAILY_DIR, Path)
        self.assertIsInstance(_config.PROJECTS_DIR, Path)
        self.assertIsInstance(_config.KNOWLEDGE_DIR, Path)
        self.assertIsInstance(_config.INBOX_DIR, Path)
        self.assertIsInstance(_config.ARCHIVE_DIR, Path)
        self.assertIsInstance(_config.COMMAND_CENTER_DIR, Path)

        # Confirm relationships
        self.assertEqual(_config.SCRIPTS_DIR, _config.VAULT / ".claude" / "scripts")
        self.assertEqual(_config.STATE_DIR, _config.SCRIPTS_DIR / ".state")
        self.assertEqual(_config.DAILY_DIR, _config.VAULT / "daily")

    def test_skip_dirs(self):
        """SKIP_DIRS must contain hidden and virtual environment directories."""
        self.assertIn(".git", _config.SKIP_DIRS)
        self.assertIn(".obsidian", _config.SKIP_DIRS)
        self.assertIn(".claude", _config.SKIP_DIRS)
        self.assertIn(".state", _config.SKIP_DIRS)
        self.assertIn("__pycache__", _config.SKIP_DIRS)
        self.assertIn(".venv", _config.SKIP_DIRS)
        self.assertIn("node_modules", _config.SKIP_DIRS)
        self.assertIn(".makine", _config.SKIP_DIRS)
        self.assertIn("Veri-Cek", _config.SKIP_DIRS)

    def test_now_iso_timezone_aware(self):
        """now_iso should return valid ISO timestamp with timezone offset."""
        timestamp = _config.now_iso()
        self.assertIsInstance(timestamp, str)
        parsed = dt.datetime.fromisoformat(timestamp)
        self.assertIsNotNone(parsed.tzinfo)
        # Should contain + or - for timezone offset
        self.assertTrue("+" in timestamp or "-" in timestamp)

    def test_make_frontmatter_standard(self):
        """make_frontmatter should construct canonical YAML frontmatter."""
        fm = _config.make_frontmatter("Test Note", "project-note", tags=["tag1", "tag2"])
        today = dt.date.today().isoformat()
        self.assertTrue(fm.startswith("---\n"))
        self.assertTrue(fm.endswith("---\n"))
        self.assertIn('title: "Test Note"', fm)
        self.assertIn(f"created: {today}", fm)
        self.assertIn(f"modified: {today}", fm)
        self.assertIn("type: project-note", fm)
        self.assertIn("tags: [tag1, tag2]", fm)

    def test_make_frontmatter_escapes_quotes(self):
        """make_frontmatter should escape double quotes in title."""
        fm = _config.make_frontmatter('Special "Quoted" Title')
        self.assertIn(r'title: "Special \"Quoted\" Title"', fm)

    def test_make_frontmatter_preserves_created_and_adds_extra(self):
        """make_frontmatter should respect custom created date and extra fields."""
        fm = _config.make_frontmatter(
            "Historical Note",
            "concept",
            created="2025-01-01",
            extra={"status": "active", "author": "kullanici", "type": "ignored-duplicate"},
        )
        self.assertIn("created: 2025-01-01", fm)
        self.assertIn("status: active", fm)
        self.assertIn("author: kullanici", fm)
        # Standard 'type' should not be overridden by extra
        self.assertIn("type: concept", fm)


if __name__ == "__main__":
    unittest.main()
