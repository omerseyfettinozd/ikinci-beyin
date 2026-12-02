"""receipt.py: oturum makbuzu (izole geçici git kasası; model yok)."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import receipt


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))
    return r.stdout.strip()


def _yaz(root: Path, rel: str, metin: str, yas: float = 0.0) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(metin, encoding="utf-8")
    if yas:
        t = time.time() - yas
        os.utime(p, (t, t))
    return p


class ReceiptTests(unittest.TestCase):
    def _kasa(self, root: Path) -> tuple[str, float]:
        _git(root, "init", "-q")
        _yaz(root, "300-Projects/A.md", "eski\n", yas=600)
        _yaz(root, "🔮 850-Companion/Action-Queue.md", "kuyruk\n", yas=600)
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "ilk")
        for f in root.rglob("*"):
            if f.is_file() and ".git" not in f.parts:
                t = time.time() - 600
                os.utime(f, (t, t))
        return _git(root, "rev-parse", "HEAD"), time.time() - 60

    def test_changes_commits_and_undo_plan(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bas, baslangic = self._kasa(root)
            _yaz(root, "300-Projects/A.md", "yeni\n")
            _yaz(root, "300-Projects/B.md", "b\n")
            _git(root, "add", "300-Projects/B.md")
            _git(root, "commit", "-qm", "B eklendi")
            _yaz(root, "knowledge/yeni.md", "x\n")
            _yaz(root, "🔮 850-Companion/Action-Queue.md", "makine\n")
            _yaz(root, "📥 000-Inbox/Yakala/kart.md", "pano: gizli\n")
            _yaz(root, ".claude/scripts/.state/x.json", "{}\n")
            _yaz(root, "300-Projects/A.md.lock", "")
            m = receipt.olustur(root, baslangic, bas, "abcdef0123456789")
            assert m is not None
            self.assertEqual(m["dosyalar"], ["300-Projects/A.md", "300-Projects/B.md", "knowledge/yeni.md"])
            self.assertEqual(m["makine_dosyalari"], ["🔮 850-Companion/Action-Queue.md"])
            self.assertEqual([c["mesaj"] for c in m["commitler"]], ["B eklendi"])
            plan = "\n".join(m["geri_alma_plani"])
            self.assertIn("git revert --no-edit", plan)
            self.assertIn(f'git restore --source={bas} -- "300-Projects/A.md"', plan)
            self.assertIn('gio trash "knowledge/yeni.md"', plan)
            self.assertNotIn('300-Projects/B.md"', plan)  # commitlendi; revert kapsar
            self.assertNotIn("Yakala", plan)

    def test_only_machine_files_gives_no_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bas, baslangic = self._kasa(root)
            _yaz(root, "🔮 850-Companion/Action-Queue.md", "makine\n")
            self.assertIsNone(receipt.olustur(root, baslangic, bas, "k"))

    def test_save_json_and_markdown_keeps_last_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bas, baslangic = self._kasa(root)
            state = root / ".claude" / "scripts" / ".state"
            _yaz(root, "300-Projects/A.md", "yeni\n")
            for i in range(receipt.MAX_BLOK + 3):
                m = receipt.olustur(root, baslangic, bas, f"k{i:07d}abcd", bitis=baslangic + 1 + i)
                assert m is not None
                receipt.kaydet(root, m, state)
            md = (root / receipt.MAKBUZ_MD).read_text(encoding="utf-8")
            self.assertEqual(md.count("\n## "), receipt.MAX_BLOK)
            self.assertIn("oturum k0000032", md)  # en yeni ustte
            self.assertNotIn("oturum k0000000", md)
            self.assertTrue(md.startswith("---\ntitle: Oturum makbuzları"))
            jsons = list((state / "receipts").glob("*/*.json"))
            self.assertEqual(len(jsons), receipt.MAX_BLOK + 3)
            son = receipt.son(state, 2)
            self.assertEqual(len(son), 2)
            json.dumps(son)

    def test_main_ignores_missing_start(self):
        self.assertEqual(receipt.main(["--baslangic", "0"]), 0)


class DevirTests(unittest.TestCase):
    def _m(self, dosyalar):
        return {"anahtar": "abcdef123456", "dosyalar": dosyalar}

    def test_warns_when_project_note_changed_without_handoff(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            yol = receipt.devir_uyarisi_yaz(state, self._m(["300-Projects/Telefon-Optimizasyonu.md", "echo.py"]))
            assert yol is not None
            self.assertTrue(yol.name.startswith("needs_reflection."))
            metin = yol.read_text(encoding="utf-8")
            self.assertIn("Telefon-Optimizasyonu", metin)
            self.assertEqual(len(metin.splitlines()), 1)

    def test_no_warning_when_handoff_written_or_no_project_note(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            self.assertIsNone(receipt.devir_uyarisi_yaz(
                state, self._m(["300-Projects/A.md", "🔮 850-Companion/Last-Session.md"])))
            self.assertIsNone(receipt.devir_uyarisi_yaz(state, self._m(["echo.py", "300-Projects/K/x.md"])))
            self.assertEqual(list(state.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
