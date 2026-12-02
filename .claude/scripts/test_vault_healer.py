#!/usr/bin/env python3
import tempfile
import unittest
from pathlib import Path
import vault_healer as healer


class VaultHealerTests(unittest.TestCase):
    def test_refactor_link_in_text(self):
        sample = (
            "# Header\n"
            "Here is [[Rowl-Engine-Core]] and [[Rowl-Engine-Core|Core Modülü]].\n"
            "With anchor: [[Rowl-Engine-Core#section|Anchor Test]].\n"
            "```markdown\n"
            "Inside fence: [[Rowl-Engine-Core]] should NOT change\n"
            "```\n"
            "After fence: [[Rowl-Engine-Core]] should change.\n"
        )
        new_text, count = healer.refactor_link_in_text(sample, "Rowl-Engine-Core", "Rowl-Core")
        self.assertEqual(count, 4)
        self.assertIn("[[Rowl-Core]]", new_text)
        self.assertIn("[[Rowl-Core|Core Modülü]]", new_text)
        self.assertIn("[[Rowl-Core#section|Anchor Test]]", new_text)
        self.assertIn("Inside fence: [[Rowl-Engine-Core]]", new_text)

    def test_refactor_link_file_system(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "doc1.md").write_text("Check [[Old-Note]] for info.", encoding="utf-8")
            (root / "doc2.md").write_text("Check [[Old-Note|Alias]] here.", encoding="utf-8")
            (root / "doc3.md").write_text("No link here.", encoding="utf-8")

            # Dry-run
            dry_results = healer.refactor_link(root, "Old-Note", "New-Note", dry_run=True)
            self.assertEqual(len(dry_results), 2)
            self.assertIn("[[Old-Note]]", (root / "doc1.md").read_text(encoding="utf-8"))

            # Real run
            results = healer.refactor_link(root, "Old-Note", "New-Note", dry_run=False)
            self.assertEqual(len(results), 2)
            self.assertIn("[[New-Note]]", (root / "doc1.md").read_text(encoding="utf-8"))
            self.assertIn("[[New-Note|Alias]]", (root / "doc2.md").read_text(encoding="utf-8"))

    def test_lint_and_fix_frontmatter(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            proj_dir = root / "300-Projects"
            proj_dir.mkdir()
            no_fm = proj_dir / "My-Proj.md"
            no_fm.write_text("# My Awesome Project\nThis is content.\n", encoding="utf-8")

            # Lint without fix
            res = healer.lint_frontmatter(root, fix=False)
            self.assertEqual(len(res["issues"]), 1)
            self.assertEqual(res["issues"][0][0], Path("300-Projects/My-Proj.md"))

            # Lint with fix
            res_fix = healer.lint_frontmatter(root, fix=True)
            self.assertEqual(len(res_fix["fixed"]), 1)

            fixed_content = no_fm.read_text(encoding="utf-8")
            self.assertTrue(fixed_content.startswith("---"))
            self.assertIn("title: \"My Awesome Project\"", fixed_content)
            self.assertIn("type: project-note", fixed_content)
            self.assertIn("# My Awesome Project\nThis is content.", fixed_content)

            # Re-lint should find zero issues
            res_clean = healer.lint_frontmatter(root, fix=False)
            self.assertEqual(len(res_clean["issues"]), 0)

    def test_refactor_link_handles_md_extension(self):
        sample = "See [[Architecture]] and [[docs/System.md]] for details."
        new_text, count = healer.refactor_link_in_text(sample, "Architecture.md", "NewArchitecture.md")
        self.assertEqual(count, 1)
        self.assertIn("[[NewArchitecture]]", new_text)

        new_text2, count2 = healer.refactor_link_in_text(sample, "docs/System", "docs/NewSystem")
        self.assertEqual(count2, 1)
        self.assertIn("[[docs/NewSystem]]", new_text2)

    def test_parse_simple_yaml_multiline_lists_and_inline(self):
        yaml_text = (
            "title: \"Test Document\"\n"
            "type: project-note\n"
            "tags:\n"
            "  - etiket1\n"
            "  - \"etiket2\"\n"
            "  - 'etiket3'\n"
            "categories: [cat1, cat2, cat3]\n"
            "status: active\n"
        )
        fields = healer.parse_simple_yaml(yaml_text)
        self.assertEqual(fields["title"], "Test Document")
        self.assertEqual(fields["type"], "project-note")
        self.assertEqual(fields["tags"], ["etiket1", "etiket2", "etiket3"])
        self.assertEqual(fields["categories"], ["cat1", "cat2", "cat3"])
        self.assertEqual(fields["status"], "active")

    def test_parse_simple_yaml_empty_list_and_comments(self):
        yaml_text = (
            "# Top comment\n"
            "title: Minimal\n"
            "# Middle comment\n"
            "tags:\n"
            "- single-tag\n"
        )
        fields = healer.parse_simple_yaml(yaml_text)
        self.assertEqual(fields["title"], "Minimal")
        self.assertEqual(fields["tags"], ["single-tag"])

    def test_parse_simple_yaml_colons_in_list_and_scalar(self):
        yaml_text = (
            "title: \"Project: Advanced Subsystem\"\n"
            "urls:\n"
            "  - https://example.com/ornek\n"
            "  - note: reference item\n"
            "summary: \"A short summary: with colon inside\"\n"
        )
        fields = healer.parse_simple_yaml(yaml_text)
        self.assertEqual(fields["title"], "Project: Advanced Subsystem")
        self.assertEqual(fields["urls"], [
            "https://example.com/ornek",
            "note: reference item",
        ])
        self.assertEqual(fields["summary"], "A short summary: with colon inside")


class ArchiveIsNotTouchedTests(unittest.TestCase):
    """Arsiv canli dokuman degildir ve **degistirilmez**.

    2026-09-26'da bu dosya `SKIP_DIRS`'te arsiv adi olmadigi icin
    `lint_frontmatter(fix=True)` ve `refactor_link` ile arsivlenmis notlari
    yeniden yaziyordu: emekliye ayrilan kavramin govdesi, kaldirildigi andaki
    haliyle degil, sonradan normalize edilmis haliyle duruyordu.
    """

    def _vault(self, folder):
        root = Path(folder)
        arc = root / '📦 900-Archive' / 'knowledge-concepts'
        arc.mkdir(parents=True)
        (arc / 'kalsitirilmis.md').write_text('# Arsivli\n', encoding='utf-8')
        live = root / '300-Projects'
        live.mkdir()
        (live / 'canli.md').write_text('# Canli\n', encoding='utf-8')
        return root

    def test_markdown_files_skip_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            names = [p.name for p in healer.get_markdown_files(root)]
            self.assertEqual(names, ['canli.md'])

    def test_lint_frontmatter_does_not_rewrite_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            target = root / '📦 900-Archive' / 'knowledge-concepts' / 'kalsitirilmis.md'
            before = target.read_text(encoding='utf-8')
            healer.lint_frontmatter(root, fix=True)
            self.assertEqual(target.read_text(encoding='utf-8'), before)

    def test_refactor_link_leaves_archive_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            target = root / '📦 900-Archive' / 'knowledge-concepts' / 'kalsitirilmis.md'
            target.write_text('# Arsivli\n[[Rowl-Engine-Core]]\n', encoding='utf-8')
            live = root / '300-Projects' / 'canli.md'
            live.write_text('# Canli\n[[Rowl-Engine-Core]]\n', encoding='utf-8')
            before = target.read_text(encoding='utf-8')
            changed = healer.refactor_link(root, 'Rowl-Engine-Core', 'Rowl-Engine-Core/Core')
            self.assertTrue(changed)
            self.assertEqual(target.read_text(encoding='utf-8'), before)
            self.assertIn('Rowl-Engine-Core/Core', live.read_text(encoding='utf-8'))

    def test_nested_archive_is_also_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / '300-Projects' / '📦 900-Archive'
            nested.mkdir(parents=True)
            (nested / 'eski.md').write_text('# Eski\n', encoding='utf-8')
            self.assertEqual(healer.get_markdown_files(root), [])


if __name__ == "__main__":
    unittest.main()
