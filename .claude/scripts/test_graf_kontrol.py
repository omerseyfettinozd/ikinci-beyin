"""Unit tests for graf_kontrol.py.

Kapsam: hedef ayristirma (alias, baslik, kod parcasi), wikilink metni
temizligi (yorum, kod fences, inline kod), cozumleme (dogrudan, goreli,
dosya adi), kirik baglanti ve yetim not taramasi.
"""
import tempfile
import unittest
from pathlib import Path

import graf_kontrol


class AnahtarTests(unittest.TestCase):
    def test_percent_decoded(self):
        self.assertEqual(graf_kontrol._anahtar("300-Projects/%C3%B6rnek.md"),
                         "300-projects/örnek.md")

    def test_backslash_becomes_slash(self):
        self.assertEqual(graf_kontrol._anahtar("a\\b\\c.md"), "a/b/c.md")

    def test_leading_slash_stripped(self):
        self.assertEqual(graf_kontrol._anahtar("/kok/not.md"), "kok/not.md")

    def test_casefolded(self):
        self.assertEqual(graf_kontrol._anahtar("KOK/Not.MD"), "kok/not.md")

    def test_nfd_and_nfc_agree(self):
        import unicodedata
        composed = unicodedata.normalize("NFC", "İsim.md")
        decomposed = unicodedata.normalize("NFD", "İsim.md")
        self.assertEqual(graf_kontrol._anahtar(composed),
                         graf_kontrol._anahtar(decomposed))


class HedefTests(unittest.TestCase):
    def test_alias_separator(self):
        self.assertEqual(graf_kontrol._hedef("not.md|gorunen metin"), "not.md")

    def test_escaped_pipe_in_table(self):
        self.assertEqual(graf_kontrol._hedef("not.md \\| hucre"), "not.md")

    def test_heading_and_block_refs_dropped(self):
        self.assertEqual(graf_kontrol._hedef("not.md#Bolum"), "not.md")
        self.assertEqual(graf_kontrol._hedef("not.md^blok"), "not.md")

    def test_percent_decoded(self):
        self.assertEqual(graf_kontrol._hedef("%C3%B6rnek.md"), "örnek.md")

    def test_alias_with_heading(self):
        self.assertEqual(graf_kontrol._hedef("not.md#Bolum|gorunen"), "not.md")


class WikilinkMetniTests(unittest.TestCase):
    def test_obsidian_comment_removed(self):
        self.assertEqual(graf_kontrol._wikilink_metni("%% [[gizli]] %% [[gorunur]]"),
                         " [[gorunur]]")

    def test_inline_code_removed(self):
        cleaned = graf_kontrol._wikilink_metni("`[[ornek]]` ve [[gercek]]")
        self.assertNotIn("ornek", cleaned)
        self.assertIn("gercek", cleaned)

    def test_fenced_block_removed(self):
        text = "[[disa]]\n```\n[[icerde]]\n```\n[[son]]\n"
        cleaned = graf_kontrol._wikilink_metni(text)
        self.assertIn("disa", cleaned)
        self.assertNotIn("icerde", cleaned)
        self.assertIn("son", cleaned)

    def test_tilde_fence_removed(self):
        text = "~~~\n[[icerde]]\n~~~\n"
        self.assertNotIn("icerde", graf_kontrol._wikilink_metni(text))

    def test_unclosed_fence_hides_rest(self):
        text = "[[once]]\n```\n[[icerde]]\n"
        self.assertNotIn("icerde", graf_kontrol._wikilink_metni(text))


class AtlanirTests(unittest.TestCase):
    def test_skip_folder(self):
        kok = Path("/kok")
        self.assertTrue(graf_kontrol._atlanir(Path("/kok/.git/x.md"), kok))
        self.assertTrue(graf_kontrol._atlanir(Path("/kok/node_modules/a.md"), kok))

    def test_normal_path_not_skipped(self):
        self.assertFalse(graf_kontrol._atlanir(Path("/kok/not.md"), Path("/kok")))

    def test_outside_root_is_skipped(self):
        self.assertTrue(graf_kontrol._atlanir(Path("/baska/x.md"), Path("/kok")))


class CozumleTests(unittest.TestCase):
    """Cozumleme gercek hedef haritasi uzerinde denenir.

    Harita elle kurulmaz: `by_path` anahtarlari kokе gore goreli yollardir
    ("ic/a.md"), kok oneki tasinmaz. Ureticiyle ayni fonksiyon cagrilir.
    """

    def _cozum(self, root, source, target):
        all_files, _ = graf_kontrol._dosyalari_bul(root)
        by_path, by_name = graf_kontrol._hedef_haritasi(root, all_files)
        return graf_kontrol._cozumle(root, source, target, by_path, by_name)

    def _vault(self, root):
        (root / "a.md").write_text("x", encoding="utf-8")
        (root / "ic").mkdir()
        (root / "ic" / "a.md").write_text("y", encoding="utf-8")
        (root / "ic" / "x.md").write_text("z", encoding="utf-8")
        return root

    def test_explicit_path_without_extension(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder))
            found = self._cozum(root, root / "x.md", "ic/a")
            self.assertIn(root / "ic" / "a.md", found)

    def test_bare_name_maps_to_basename(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder))
            found = self._cozum(root, root / "x.md", "x.md")
            self.assertEqual(found, {root / "ic" / "x.md"})

    def test_relative_target_resolved_from_source_parent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder))
            found = self._cozum(root, root / "ic" / "x.md", "./a.md")
            self.assertEqual(found, {root / "ic" / "a.md"})

    def test_subdirectory_target_resolved_from_source_parent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder))
            found = self._cozum(root, root / "x.md", "ic/a.md")
            self.assertIn(root / "ic" / "a.md", found)

    def test_unknown_target_returns_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder))
            self.assertEqual(self._cozum(root, root / "x.md", "yok.md"), set())


class TaraTests(unittest.TestCase):
    def _vault(self, root, files):
        for name, body in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        return root

    def test_counts_notes_and_reports_broken(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[b]] ve [[yok]]",
                "b.md": "govde",
            })
            total, broken, _ = graf_kontrol.tara(root)
            self.assertEqual(total, 2)
            self.assertEqual([t for _, t in broken], ["yok"])

    def test_external_and_folder_targets_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[https://ornek.com]] [[klasor/]]",
                "b.md": "govde",
            })
            _, broken, _ = graf_kontrol.tara(root)
            self.assertEqual(broken, [])

    def test_orphan_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[b]]",
                "b.md": "govde",
                "c.md": "kimse baglanmiyor",
            })
            _, _, orphans = graf_kontrol.tara(root)
            self.assertEqual([str(o) for o in orphans], ["a.md", "c.md"])

    def test_self_link_does_not_count_as_incoming(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {"a.md": "[[a]] kendine baglanir"})
            _, broken, orphans = graf_kontrol.tara(root)
            self.assertEqual(broken, [])
            self.assertEqual([str(o) for o in orphans], ["a.md"])

    def test_exempt_folders_are_not_orphans(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[b]]",
                "b.md": "govde",
                "daily/2026-01-01.md": "gunluk",
                "📋 Templates/Not.md": "sablon",
            })
            _, _, orphans = graf_kontrol.tara(root)
            self.assertNotIn("daily/2026-01-01.md", [str(o) for o in orphans])
            self.assertNotIn("📋 Templates/Not.md", [str(o) for o in orphans])

    def test_exempt_paths_are_not_orphans(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[b]]",
                "b.md": "govde",
                "AGENTS.md": "yonetici",
            })
            _, _, orphans = graf_kontrol.tara(root)
            self.assertNotIn("AGENTS.md", [str(o) for o in orphans])

    def test_skipped_folder_not_scanned(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "govde",
                ".git/x.md": "[[yok]]",
                "node_modules/y.md": "[[yok]]",
            })
            total, broken, _ = graf_kontrol.tara(root)
            self.assertEqual(total, 1)
            self.assertEqual(broken, [])

    def test_ambiguous_basename_counts_both_not_broken(self):
        """Ayni adi tasiyan iki not: ikisi de gelen kenar alir.

        Yalnizca ilk aday sayilsaydi digeri yanlis yere yetim gorunurdu.
        Onarim raporu icin temiz bir kopuk zincir uydurmamak esastir.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[not]]",
                "bir/not.md": "bir",
                "iki/not.md": "iki",
            })
            total, broken, orphans = graf_kontrol.tara(root)
            self.assertEqual(broken, [])
            orphan_names = [str(o) for o in orphans]
            self.assertNotIn("bir/not.md", orphan_names)
            self.assertNotIn("iki/not.md", orphan_names)

    def test_unreadable_note_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(Path(folder), {
                "a.md": "[[b]]",
                "b.md": "govde",
            })
            original = Path.read_text

            def boom(self, *args, **kwargs):
                if self.name == "a.md":
                    raise OSError("izin yok")
                return original(self, *args, **kwargs)

            Path.read_text = boom
            try:
                total, _, _ = graf_kontrol.tara(root)
            finally:
                Path.read_text = original
            self.assertEqual(total, 2)


class MainCiktiTests(unittest.TestCase):
    def test_truncates_broken_list(self):
        import io
        import contextlib
        import sys

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            links = " ".join(f"[[yok{i}]]" for i in range(graf_kontrol.KIRP + 5))
            (root / "a.md").write_text(links, encoding="utf-8")
            buffer = io.StringIO()
            argv = sys.argv
            sys.argv = ["graf_kontrol.py"]
            cwd = Path.cwd()
            import os
            os.chdir(root)
            try:
                with contextlib.redirect_stdout(buffer):
                    graf_kontrol.main()
            finally:
                os.chdir(cwd)
                sys.argv = argv
            out = buffer.getvalue()
            self.assertIn("KIRIK BAGLANTILAR", out)
            self.assertIn("--tam ile hepsi", out)

    def test_orphan_summary_groups_by_directory(self):
        import io
        import contextlib
        import os
        import sys

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.md").write_text("[[b]]", encoding="utf-8")
            (root / "b.md").write_text("govde", encoding="utf-8")
            (root / "klasor").mkdir()
            (root / "klasor" / "c.md").write_text("yetim", encoding="utf-8")
            buffer = io.StringIO()
            argv = sys.argv
            sys.argv = ["graf_kontrol.py"]
            cwd = Path.cwd()
            os.chdir(root)
            try:
                with contextlib.redirect_stdout(buffer):
                    graf_kontrol.main()
            finally:
                os.chdir(cwd)
                sys.argv = argv
            out = buffer.getvalue()
            self.assertIn("YETIM NOTLAR", out)
            self.assertIn("klasor", out)


if __name__ == "__main__":
    unittest.main()
