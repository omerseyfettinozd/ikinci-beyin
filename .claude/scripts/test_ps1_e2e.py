"""PowerShell portunun calistirma-kaniti (Faz: ps1 execution proof).

pwsh bulunan makinede session-start.ps1 gercekten calistirilir, cikti
bash surumuyle ayni fixture uzerinde karsilastirilir. pwsh yoksa tum
testler atlanir; suit her yerde yesil kalir.

Not: kanca sonundaki ayrik cocuklar (flush --maybe-compile, maintain
--quiet) gercek kasada rutin bakim dongusunu tetikler; ayni seyi her
oturumda normal kanca da yapar, test hermetisitesi bilerek burada
bozulmustur (calistirilan dosya gercek dosya olmali).
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "hooks"


def _find_pwsh():
    found = shutil.which("pwsh")
    if found:
        return found
    candidate = Path.home() / ".local" / "pwsh" / "pwsh"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None

PWSH = _find_pwsh()


def _make_fixture(root: Path) -> str:
    comp = root / "🔮 850-Companion"
    comp.mkdir(parents=True)
    parts = ["# Last Session"]
    for day in range(1, 9):
        parts.append(f"## Session: 2026-09-{day:02d}")
        parts += [f"govde-satiri {day}-{i} " + "x" * 40 for i in range(10)]
    parts += ["## Previous", "eski-bolum"]
    (comp / "Last-Session.md").write_text("\n".join(parts) + "\n", encoding="utf-8")
    (comp / "Session-Handoff.md").write_text("# Devir\n" + "handoff govde " * 100 + "\n", encoding="utf-8")
    (comp / "Threads.md").write_text("## Active\n### Konu A\n**Status:** acik\n## Closed\n", encoding="utf-8")
    (comp / "Kurallar.md").write_text("kural satiri\n" * 30, encoding="utf-8")
    (comp / "Journal.md").write_text("## 2026-09-25\n" + "gunluk not " * 60 + "\n", encoding="utf-8")
    (root / "knowledge").mkdir()
    # Satirlar gercekci uzunlukta: kavram satiri gercek vault'ta ~165
    # karakter. Kisa satirlar 13 satirlik pencereye sigar ve kirpma
    # yolu hic denenmezdi.
    (root / "knowledge" / "index.md").write_text(
        ("indeks satiri " + "y" * 180 + "\n") * 120, encoding="utf-8")
    (root / "daily").mkdir()
    today = dt.date.today().isoformat()
    (root / "daily" / f"{today}.md").write_text("# Gunluk\n" + "log satiri\n" * 25, encoding="utf-8")
    return today


def _run_ps1(root: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "BEYIN_INVOKED_BY"}
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env["BEYIN_CONTEXT_MODE"] = "resume"
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(HOOKS / "session-start.ps1")],
        input='{"session_id":"ps1-proof"}', capture_output=True, text=True,
        timeout=120, env=env, cwd=str(root))


def _run_sh(root: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "BEYIN_INVOKED_BY"}
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env["BEYIN_CONTEXT_MODE"] = "resume"
    return subprocess.run(
        ["bash", str(HOOKS / "session-start.sh")],
        input='{"session_id":"ps1-proof"}', capture_output=True, text=True,
        timeout=120, env=env, cwd=str(root))


@unittest.skipUnless(PWSH, "pwsh kurulu degil; ps1 calistirma-kaniti atlandi")
class Ps1ExecutionTests(unittest.TestCase):
    HEADERS = ["Son Oturum", "Aktif Konular", "Kurallar",
               "Son Journal", "ndeks", "Logu"]

    def _context(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        envelope = json.loads(proc.stdout)
        self.assertEqual(envelope["hookSpecificOutput"]["hookEventName"], "SessionStart")
        return envelope["hookSpecificOutput"]["additionalContext"]

    def test_ps1_emits_full_context(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _make_fixture(root)
            ctx = self._context(_run_ps1(root))
            for header in self.HEADERS:
                self.assertIn(header, ctx)
            # Iki-gecis: 6. bolum basligi var, govdesi yok.
            self.assertIn("## Session: 2026-09-06", ctx)
            self.assertNotIn("govde-satiri 6-0", ctx)
            # Indeks penceresi 2200 karakter; gercekci satir uzunlugunda
            # kirpma olur ve notu baglamda gorunur.
            self.assertIn("kırpıldı", ctx)

    def test_ps1_writes_meter(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _make_fixture(root)
            self._context(_run_ps1(root))
            meter_path = root / ".claude" / "scripts" / ".state" / "injection-meter.json"
            self.assertTrue(meter_path.is_file(), "meter dosyasi yazilmadi")
            meter = json.loads(meter_path.read_text(encoding="utf-8"))
            self.assertLessEqual(meter["total"], 16000)
            for section, cap in (("last_session", 4000),
                                 ("threads", 2000), ("rules", 5400),
                                 ("journal", 1800), ("index", 1000)):
                with self.subTest(section=section):
                    self.assertLessEqual(meter["sections"][section], cap)
            # Kirpma oldugunda bayrak da kurulmali. Onceki surum
            # bolum kirpmasini saymiyordu ve panel "kesinti: yok"
            # derken uc bolum sessizce kesiliyordu.
            clipped = [s for s, cap in (("last_session", 4000),
                                        ("threads", 2000), ("rules", 5400),
                                        ("journal", 1800), ("index", 1000))
                       if meter["sections"][s] >= cap]
            self.assertTrue(clipped, "fixture kirpma uretmiyor, test boslaga calisiyor")
            self.assertTrue(meter["truncated"], "kirpma oldu ama bayrak kurulmadi")

    def test_ps1_matches_sh_on_same_fixture(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash yok")
        with tempfile.TemporaryDirectory() as folder:
            roots = [Path(folder) / "ps1", Path(folder) / "sh"]
            for root in roots:
                root.mkdir()
                _make_fixture(root)
            ps1_ctx = self._context(_run_ps1(roots[0]))
            sh_ctx = self._context(_run_sh(roots[1]))
            for header in self.HEADERS:
                self.assertIn(header, ps1_ctx)
                self.assertIn(header, sh_ctx)
            # Ayni fixture: kesinti bayraklari esit, toplamlar yakin.
            ps1_meter = json.loads((roots[0] / ".claude" / "scripts" / ".state" / "injection-meter.json").read_text(encoding="utf-8"))
            sh_meter = json.loads((roots[1] / ".claude" / "scripts" / ".state" / "injection-meter.json").read_text(encoding="utf-8"))
            self.assertEqual(bool(ps1_meter["truncated"]), bool(sh_meter["truncated"]))
            self.assertEqual(ps1_meter["sections"]["index"], sh_meter["sections"]["index"])
            tolerance = max(1, int(sh_meter["total"] * 0.05))
            self.assertLess(abs(ps1_meter["total"] - sh_meter["total"]), tolerance,
                            f"toplam farki tolerans disi: ps1={ps1_meter['total']} sh={sh_meter['total']}")


if __name__ == "__main__":
    unittest.main()
