"""ruya.py: dışa aktar / uygula (izole geçici dosyalar, model yok)."""
import json
import tempfile
import unittest
from pathlib import Path

import ruya


def _kayit(yol: Path) -> None:
    recs = {
        "a": {"id": "a", "kind": "tasks", "text": "Kurulum paketini Windows'ta dene", "source": "2026-11-24.md"},
        "b": {"id": "b", "kind": "tasks", "text": "cargo test çalıştır", "source": "2026-11-25.md"},
        "c": {"id": "c", "kind": "loops", "text": "4. Parça'nın özeti yazılsın mı?", "source": "2026-11-26.md"},
        "d": {"id": "d", "kind": "tasks", "text": "cargo test koş", "source": "2026-11-26.md"},
        "e": {"id": "e", "kind": "tasks", "text": "eski", "source": "2026-09-01.md", "retired": True},
        "f": {"id": "f", "kind": "decisions", "text": "karar", "source": "2026-11-26.md"},
    }
    yol.write_text(json.dumps({"version": 1, "records": recs}, ensure_ascii=False), encoding="utf-8")


class RuyaTests(unittest.TestCase):
    def test_export_apply_and_skip_reviewed(self):
        with tempfile.TemporaryDirectory() as d:
            k = Path(d)
            kayit, incelendi, kilit = k / "MR.json", k / "incelendi.json", k / "m.lock"
            _kayit(kayit)
            parcalar = ruya.disa_aktar(kayit, k / "out", parca_boyu=3, incelendi=incelendi)
            satirlar = [json.loads(s) for p in parcalar for s in p.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([s["id"] for s in satirlar], ["a", "b", "c", "d"])  # emekli ve karar yok
            self.assertEqual(len(parcalar), 2)

            sonuc = k / "s.json"
            sonuc.write_text(json.dumps({"IC": ["b"], "BAGLAMSIZ": ["c"], "TEKRAR": [{"id": "d", "ilk": "b"}],
                                         "GERCEK": ["a"]}), encoding="utf-8")
            once = kayit.read_bytes()
            self.assertEqual(ruya.uygula(kayit, [sonuc], kuru=True, incelendi=incelendi, kilit=kilit), 3)
            self.assertEqual(kayit.read_bytes(), once)  # dry-run degistirmez
            self.assertEqual(ruya.uygula(kayit, [sonuc], kuru=False, incelendi=incelendi, kilit=kilit), 3)
            r = json.loads(kayit.read_text(encoding="utf-8"))["records"]
            self.assertTrue(r["b"]["retired"] and r["c"]["retired"] and r["d"]["retired"])
            self.assertIn("korunan: b", r["d"]["retired_reason"])
            self.assertNotIn("retired", r["a"])
            self.assertEqual(set(json.loads(incelendi.read_text())), {"a", "b", "c", "d"})
            # GERCEK de incelendi sayilir: bir sonraki disa aktarimda yok
            self.assertEqual(ruya.disa_aktar(kayit, k / "out2", incelendi=incelendi), [])


if __name__ == "__main__":
    unittest.main()
