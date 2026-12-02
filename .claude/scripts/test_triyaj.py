"""triyaj.py: izole geçici depolar ve kasa ile (ağ yok, model yok)."""
import datetime as dt
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import triyaj

ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def _git(root: Path, *a: str) -> None:
    subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True, env=ENV)


class TriyajTests(unittest.TestCase):
    def test_repo_status_dirty_and_unpushed(self):
        with tempfile.TemporaryDirectory() as d:
            kok = Path(d)
            uzak = kok / "uzak.git"
            subprocess.run(["git", "init", "-q", "--bare", str(uzak)], check=True)
            r = kok / "proje"
            r.mkdir()
            _git(r, "init", "-q", "-b", "main")
            (r / "a.txt").write_text("1")
            _git(r, "add", "-A")
            _git(r, "commit", "-qm", "ilk")
            _git(r, "remote", "add", "origin", str(uzak))
            _git(r, "push", "-q", "-u", "origin", "main")
            (r / "a.txt").write_text("2")
            _git(r, "commit", "-qam", "ikinci")
            (r / "b.txt").write_text("kirli")
            (kok / "duz-klasor").mkdir()
            with patch.object(triyaj, "VAULT", r):
                bulunan = triyaj.depolar([kok])
            self.assertEqual([p.name for p in bulunan], ["proje"])
            s = triyaj.depo_durumu(r, dt.datetime.now().timestamp())
            assert s is not None
            self.assertEqual(s["dal"], "main")
            self.assertEqual(s["kirli"], 1)
            self.assertEqual(s["itilmemis"], 1)
            self.assertEqual(s["son_commit"], "ikinci")
            self.assertIsNone(triyaj.depo_durumu(kok / "duz-klasor", 0))

    def test_last_session_markers_and_queue_window(self):
        with tempfile.TemporaryDirectory() as d:
            comp = Path(d)
            (comp / "Last-Session.md").write_text(
                "---\ntitle: x\n---\n\n# Last Session\n\n"
                "## Site yayında — 2026-11-24\n\nTasarım bitti. Dal itilmedi. Sırada: kullanıcıya göstermek. [[300-Projects/Site]]\n\n"
                "## Eski düz başlık\n\nSırada: bu sayılmamalı.\n\n"
                "## Session: 2026-10-07 — eski biçim\n\nSırada: eski.\n",
                encoding="utf-8")
            bugun = dt.date(2026, 12, 2)
            (comp / "Action-Queue.md").write_text(
                "- [ ] Yeni iş — kaynak: `daily/2026-11-30.md`\n"
                "- [ ] Eski iş — kaynak: `daily/2026-09-01.md`\n"
                "- [x] Bitmiş — kaynak: `daily/2026-12-01.md`\n",
                encoding="utf-8")
            site = comp / "300-Projects" / "Site.md"
            site.parent.mkdir()
            site.write_text("x", encoding="utf-8")  # bugun degisti > 2026-11-24
            with patch.object(triyaj, "COMPANION", comp), patch.object(triyaj, "VAULT", comp):
                o = triyaj.son_oturumlar()
                k = triyaj.kuyruk(bugun)
            self.assertEqual(o[0]["baslik"], "Site yayında")
            self.assertEqual(o[0]["isaretler"], ["Dal itilmedi.", "Sırada: kullanıcıya göstermek."])
            self.assertEqual(o[0]["baglanti"], ["300-Projects/Site"])
            self.assertEqual(len(o[0]["bayat"]), 1)
            self.assertEqual(len(o), 1)  # tarihsiz ve "Session:" baslıklari ayrı bicim
            self.assertEqual(k["acik_toplam"], 2)
            self.assertEqual(k["son_gunler"], [{"tarih": "2026-11-30", "madde": "Yeni iş"}])

    def test_yakala_count_and_markdown(self):
        with tempfile.TemporaryDirectory() as d:
            y = Path(d)
            (y / "a.md").write_text("---\ntype: yakala\ndurum: bekliyor\n---\n", encoding="utf-8")
            (y / "b.md").write_text("---\ntype: yakala\ndurum: islendi\n---\n", encoding="utf-8")
            with patch.object(triyaj, "YAKALA", y):
                self.assertEqual(triyaj.yakala_bekleyen(), 1)
            v = {"zaman": "z", "depolar": [{"ad": "p", "dal": "main", "kirli": 2, "itilmemis": 0,
                                            "son_commit_gun": 1.0, "son_commit": "m"}],
                 "son_oturumlar": [], "son_notlar": [], "kuyruk": {"acik_toplam": 0, "son_gunler": []},
                 "yakala_bekleyen": 1}
            out = triyaj.md(v)
            self.assertIn("**p** (main): 2 commitlenmemiş dosya", out)
            self.assertIn("## Yakala: 1 kart bekliyor", out)
            self.assertNotIn("Devir uyarıları", out)

    def test_receipt_missing_handoff_shows_warning_in_triyaj(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            rdir = state / "receipts" / "2026-12-02"
            rdir.mkdir(parents=True)
            (rdir / "120000-sess1234.json").write_text(
                '{"anahtar": "sess1234", "bitis": "2026-12-02T12:00:00+03:00", "dosyalar": ["300-Projects/Rowl-Engine.md"]}',
                encoding="utf-8",
            )
            (rdir / "110000-sess5678.json").write_text(
                '{"anahtar": "sess5678", "bitis": "2026-12-02T11:00:00+03:00", "dosyalar": ["300-Projects/Ok.md", "🔮 850-Companion/Last-Session.md"]}',
                encoding="utf-8",
            )
            uyarilar = triyaj.devir_uyarilari(state=state, n=3)
            self.assertEqual(len(uyarilar), 1)
            self.assertEqual(uyarilar[0]["anahtar"], "sess1234")
            self.assertEqual(uyarilar[0]["notlar"], ["Rowl-Engine"])
            v = {
                "zaman": "z",
                "depolar": [],
                "son_oturumlar": [],
                "son_notlar": [],
                "kuyruk": {"acik_toplam": 0, "son_gunler": []},
                "yakala_bekleyen": 0,
                "devir_eksikleri": uyarilar,
            }
            out = triyaj.md(v)
            self.assertIn("## Devir uyarıları", out)
            self.assertIn("sess1234", out)
            self.assertIn("Rowl-Engine", out)


if __name__ == "__main__":
    unittest.main()
