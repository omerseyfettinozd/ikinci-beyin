"""Unit tests for session-start.sh / session-start.ps1 parity (Faz C1)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "hooks"
SCRIPTS = Path(__file__).resolve().parent
VAULT = Path(__file__).resolve().parents[2]


def _run_bash(script: str, cwd: Path) -> str:
    result = subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _run_session_start_hook(root: Path, last_session_text: str) -> str:
    """Izole gecici kasada gercek session-start.sh kancasini resume kipinde calistir."""
    comp = root / "🔮 850-Companion"
    comp.mkdir(parents=True, exist_ok=True)
    (comp / "Kurallar.md").write_text("- **kural:** Ortak test kurali.\n", encoding="utf-8")
    (comp / "Last-Session.md").write_text(last_session_text, encoding="utf-8")

    hooks = root / ".claude" / "hooks"
    scripts = root / ".claude" / "scripts"
    hooks.mkdir(parents=True, exist_ok=True)
    scripts.mkdir(parents=True, exist_ok=True)
    for name in ("lib.sh", "session-start.sh"):
        shutil.copy2(HOOKS / name, hooks / name)
    shutil.copy2(SCRIPTS / "context_rules.py", scripts / "context_rules.py")
    for name in ("flush.py", "memory_maintain.py"):
        (scripts / name).write_text("pass\n", encoding="utf-8")

    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), BEYIN_CONTEXT_MODE="resume")
    env.pop("BEYIN_INVOKED_BY", None)
    proc = subprocess.run(
        ["bash", str(hooks / "session-start.sh")],
        input='{"session_id":"session-start-test"}',
        text=True,
        capture_output=True,
        cwd=root,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]


class SessionStartTests(unittest.TestCase):
    def test_handoff_starts_at_first_heading_and_cuts_at_30(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lines = ["frontmatter: yok", "# Devir Karti"] + [f"satir {i}" for i in range(50)]
            (root / "Session-Handoff.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            out = _run_bash(
                "awk '/^# / { active = 1 } active { print }' Session-Handoff.md 2>/dev/null | sed -n '1,30p'",
                root,
            ).splitlines()
            self.assertEqual(len(out), 30)
            self.assertEqual(out[0], "# Devir Karti")
            self.assertNotIn("frontmatter: yok", out)

    def test_last_session_first_five_full_later_headers_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            parts = ["# Last Session"]
            for day in range(1, 9):
                parts.append(f"## Session: 2026-09-{day:02d}")
                parts += [f"not {day}-{i}" for i in range(60)]
            parts += ["## Previous", "eski"]
            (root / "Last-Session.md").write_text("\n".join(parts) + "\n", encoding="utf-8")
            full = _run_bash(
                "awk '/^## Session:/ { active = 1; section++ } active && /^## Previous/ { exit } active && section <= 5 { print }' Last-Session.md 2>/dev/null | sed -n '1,50p'",
                root,
            ).splitlines()
            rest = _run_bash(
                "awk '/^## Session:/ { active = 1; section++ } active && /^## Previous/ { exit } active && section > 5 && /^## Session:/ { print }' Last-Session.md 2>/dev/null | sed -n '1,20p'",
                root,
            ).splitlines()
            self.assertEqual(len(full), 50)
            self.assertEqual(full[0], "## Session: 2026-09-01")
            self.assertNotIn("eski", full)
            # Ilk 5 bolum disindakiler yalniz baslik satiri olarak gelir.
            self.assertEqual(
                rest,
                ["## Session: 2026-09-06", "## Session: 2026-09-07", "## Session: 2026-09-08"],
            )

    def test_last_session_two_pass_matches_hook(self):
        """Iki gecisli Last-Session uretimi `.sh` ve `.ps1`de ayni.

        Sayilar **turetilir**, sabit kodlanmaz. Sabit kodlu liste, `.sh`
        sayisi degistiginde testin sessizce geride kalmamasini mumkun
        kiliyordu: 2026-09-26'da 30/2/12 degerleri 20/1/16 olarak
        degistiginde uc test kirildi ve elle duzeltildi. Artik `.sh` tek
        kaynak; `.ps1` onunla eslesmek zorunda.
        """
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertIn("BEYIN_LAST_FULL=$(awk", sh)
        self.assertIn("BEYIN_LAST_REST=$(awk", sh)

        # Yalniz Last-Session blogunu olce: dosyanin baska yerlerinde de
        # `sed -n '1,Np'` vardir (Threads 12, Kurallar 60).
        start = sh.index('BEYIN_LAST_FULL=$(awk')
        end = sh.index('# Session-Handoff.md enjekte edilmez')
        block = sh[start:end]

        sections = int(re.search(r'section <= (\d+)', block).group(1))
        budget = int(re.search(r'budget = (\d+)', block).group(1))
        limits = [int(m) for m in re.findall(r"sed -n '1,(\d+)p'", block)]
        self.assertEqual(len(limits), 1, "baslik blogu icin bir satir siniri bekleniyor")
        self.assertIn("BEYIN_SESSION_PAT=", sh)
        self.assertIn(f"section > {sections} && !/^## Previous/ && $0 ~ pat", block)
        # Butce gercekten kullaniliyor: satir siniri degil karakter siniri.
        self.assertIn("used + length($0) + 1 > budget", block)

        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        self.assertIn("$sessionHeadingPattern =", ps1)
        self.assertIn("elseif ($isSession)", ps1)
        self.assertIn(f"if ($section -le {sections})", ps1)
        self.assertIn(f"$budget = {budget}", ps1)
        self.assertIn(f"Select-Object -First {limits[0]}", ps1)

    def test_last_session_slice_never_hits_section_cap(self):
        """Ne kadar uzun yazilirsa yazilsin butce sagdur.

        Satir sayisi siniri kotu bir olcut: satirlar 200-600 karakter
        uzunlugunda oldugu icin 20 satir bolum tavanini (4.000) asiyordu.
        Karakter butcesi her zaman satir sinirinda keser.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lines = ["## Session: 2026-09-26 — oturum kapanisi"]
            for i in range(40):
                lines.append(f"- {i}. " + ("cok uzun bir madde " * 40))
            lines += ["## Session: 2026-09-25 — onceki tur", "- eski icerik",
                      "## Onceki yol haritasi"]
            (root / "Last-Session.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            out = _run_bash(
                "awk 'BEGIN { budget = 1800; used = 0 }"
                " /^## Session:/ { active = 1; section++ }"
                " active && /^## Previous/ { exit }"
                " active && section <= 1 {"
                "   if (used > 0 && used + length($0) + 1 > budget) { exit }"
                "   print; used += length($0) + 1 }"
                " ' Last-Session.md",
                root,
            )
            self.assertLessEqual(len(out.strip()), 1800)
            self.assertIn("## Session: 2026-09-26", out)
            # Basliklar yine de gelir.
            rest = _run_bash(
                "awk '/^## Session:/ { active = 1; section++ }"
                " active && /^## Previous/ { exit }"
                " active && section > 1 && /^## Session:/ { print }'"
                " Last-Session.md | sed -n '1,16p'",
                root,
            )
            self.assertIn("## Session: 2026-09-25", rest)

    def test_threads_range_and_12_cut(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lines = ["## Active"] + [f"### Konu {i}\n**Status:** acik" for i in range(10)] + ["## Closed"]
            (root / "Threads.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            out = _run_bash(
                "sed -n '/^## Active/,/^## Closed/p' Threads.md 2>/dev/null | grep -E '^### |^\\*\\*Status:\\*\\*' 2>/dev/null | sed -n '1,12p'",
                root,
            ).splitlines()
            self.assertEqual(len(out), 12)
            self.assertTrue(out[0].startswith("### "))

    def test_handoff_card_is_not_read_nor_injected(self):
        """Session-Handoff.md Last-Session'in bayat kopyasiydi; baglamdan cikarildi.

        Yorumda dosya adi gecer, bu yuzden okuma ve enjeksiyon
        ifadeleri aranir; dosya adi tek basina degil.
        """
        for name in ("session-start.sh", "session-start.ps1"):
            with self.subTest(hook=name):
                text = (HOOKS / name).read_text(encoding="utf-8")
                self.assertNotIn("/Session-Handoff.md", text)
                self.assertNotIn("Son Devir Kartı", text)
                self.assertNotIn("devir kartı", text)
        # Dosya yerde kalmali; silinmemis, yalnizca okunmamali.
        self.assertTrue((VAULT / "🔮 850-Companion" / "Session-Handoff.md").is_file())

    def test_ps1_mirrors_section_blocks(self):
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        self.assertIn("Select-Object -First 16", ps1)
        self.assertIn("$budget = 1800", ps1)
        self.assertIn("session-start.sh:49-54", ps1)
        self.assertNotIn("session-start.sh:29-35", ps1)

    def test_index_section_cap_parity(self):
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertIn('beyin_cap_section "$BEYIN_INDEX" 1000', sh)
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        self.assertIn("-Limit 1000 -Note '[not: indeks bölümü", ps1)

    def test_index_window_takes_newest_rows(self):
        """Indeks eski->yeni yazilir; pencereden en yeni kavramlar dusmemeli."""
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertIn("tail -n 6", sh)
        self.assertNotIn("sed -n '1,140p'", sh)
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        self.assertIn("Select-Object -Last 6", ps1)
        self.assertNotIn("Select-Object -First 140", ps1)

    def test_rules_cap_leaves_binding_rules_whole(self):
        """Baglayici kurallar yarim okunursa yanlis uygulanir."""
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertIn('beyin_cap_section "$BEYIN_RULES" 5400', sh)
        self.assertIn('[ "${#BEYIN_RULES}" -gt 5400 ]', sh)
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        self.assertIn("-Limit 5400", ps1)

    def test_truncation_flag_reflects_section_clipping(self):
        """Kirpma olunca bayrak kurulmali; saglik paneli 'kesinti: yok' demeyeyim."""
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertIn("beyin_flag_truncation", sh)
        # Bayrak cap cagrilarindan once kurulur: cap komut ikamesi icinde
        # calistigi icin icinde set edilen degisken ana kabuga gecmez.
        self.assertLess(sh.index("beyin_flag_truncation\n"),
                        sh.index('beyin_cap_section "$BEYIN_LAST_SESSION"'))
        for section, limit in (("LAST_SESSION", 4000),
                               ("THREADS", 2000), ("RULES", 5400),
                               ("JOURNAL", 1800), ("INDEX", 1000)):
            with self.subTest(section=section):
                self.assertIn(f'[ "${{#BEYIN_{section}}}" -gt {limit} ]', sh)

    def test_ps1_numeric_parameters_match_sh(self):
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        # Last-Session sayilari `test_last_session_two_pass_matches_hook`
        # icinde turetilir; burada yalniz sabit kalanlar denetlenir.
        pairs = [
            ("tail -n 8", "-Tail 8"),
            ("BEYIN_JOURNAL_LINE + 24", "$firstHeading + 24,"),
            ("sed -n '1,60p'", "Select-Object -First 60"),
            ("sed -n '1,12p'", "Select-Object -First 12"),
        ]
        for sh_pat, ps1_pat in pairs:
            with self.subTest(sh_pat=sh_pat):
                self.assertIn(sh_pat, sh)
                self.assertIn(ps1_pat, ps1)
        # Kapak sirasi ve degerleri iki dosyada ayni dizilimde olmali.
        name_map = {'HANDOFF': 'handoff', 'LAST_SESSION': 'lastSession', 'THREADS': 'threads',
                    'RULES': 'rules', 'JOURNAL': 'journal', 'REFLECTION': 'reflection', 'INDEX': 'index'}
        sh_caps = [(name_map[m.group(1)], int(m.group(2)))
                   for m in re.finditer(r'beyin_cap_section "\$BEYIN_(\w+)" (\d+)', sh)]
        ps1_caps = [(m.group(1), int(m.group(2)))
                    for m in re.finditer(r'Limit-BeyinSection -Value \$(\w+)\s+-Limit (\d+)', ps1)]
        self.assertEqual(len(sh_caps), 6)
        self.assertEqual(sh_caps, ps1_caps)

    def test_injection_meter_written_before_emit(self):
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertLess(sh.index("injection-meter.json"), sh.index("beyin_emit SessionStart"))
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        self.assertLess(ps1.index("injection-meter.json"), ps1.index("Write-BeyinEmit -Event 'SessionStart'"))

    def test_meter_printf_produces_valid_json(self):
        import json

        script = (
            "BEYIN_METER_JSON=$(printf '{\"total\": %d, \"truncated\": %d, \"sections\": "
            "{\"reflection\": %d, \"handoff\": %d, \"last_session\": %d, \"threads\": %d, "
            "\"rules\": %d, \"journal\": %d, \"index\": %d, \"daily\": %d}}' "
            "10 0 1 2 3 4 5 6 7 8); printf '%s' \"$BEYIN_METER_JSON\""
        )
        with tempfile.TemporaryDirectory() as folder:
            out = _run_bash(script, Path(folder))
        data = json.loads(out)
        self.assertEqual(data["total"], 10)
        self.assertEqual(data["truncated"], 0)
        self.assertEqual(len(data["sections"]), 8)

    def test_ps1_cap_order_matches_sh(self):
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        last_cap = ps1.index("-Limit 4000 -Note '[not: son oturum")
        journal_cap = ps1.index("-Limit 1800 -Note '[not: son Journal")
        index_cap = ps1.index("-Limit 1000 -Note '[not: indeks")
        self.assertLess(last_cap, journal_cap)
        self.assertLess(journal_cap, index_cap)
        reflection_use = ps1.index('if ($reflection)')
        last_use = ps1.index('if ($lastSession)')
        self.assertLess(reflection_use, last_use)

    def test_ps1_trim_protects_core_and_catchup_calls_maintain(self):
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        lines = ps1.splitlines()
        protected_idx = next(i for i, line in enumerate(lines) if "are protected and" in line)
        self.assertIn("Last-Session", lines[protected_idx])
        self.assertIn("never trimmed", lines[protected_idx + 1])
        self.assertIn("memory_maintain.py", ps1)
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        self.assertIn("memory_maintain.py", sh)

    def test_real_hook_selects_newest_dated_heading_over_legacy_session(self):
        """Yeni '## <Baslik> — YYYY-MM-DD' kaydi varken eski '## Session:' secilmemeli."""
        content = (
            "---\n"
            'title: "Last Session"\n'
            "created: 2026-09-08\n"
            "modified: 2026-11-25\n"
            "---\n\n"
            "# Last Session\n\n"
            "## Açıklama\n"
            "Bu baslik bolumu oturum sayilmamali.\n\n"
            "## Telefon optimizasyonu: Honor bitti — 2026-11-25\n"
            "En yeni oturum govdesi.\n\n"
            "## Ikinci yeni kayit — 2026-11-24\n"
            "Ikinci oturum govdesi.\n\n"
            "## Session: 2026-10-07 — Eski kayit\n"
            "Eski 2026-10-07 govdesi.\n\n"
            "## Previous\n"
            "Arsiv govdesi.\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            ctx = _run_session_start_hook(Path(folder), content)
        self.assertIn("## Telefon optimizasyonu: Honor bitti — 2026-11-25", ctx)
        self.assertIn("En yeni oturum govdesi.", ctx)
        self.assertIn("## Ikinci yeni kayit — 2026-11-24", ctx)
        self.assertIn("## Session: 2026-10-07 — Eski kayit", ctx)
        self.assertNotIn("Bu baslik bolumu oturum sayilmamali.", ctx)
        self.assertNotIn("Ikinci oturum govdesi.", ctx)
        self.assertNotIn("Eski 2026-10-07 govdesi.", ctx)
        self.assertNotIn("Arsiv govdesi.", ctx)
        self.assertNotIn("modified: 2026-11-25", ctx)

    def test_real_hook_supports_legacy_session_and_date_first_formats(self):
        """Eski '## Session:' ve tarih onde '## YYYY-MM-DD — ...' bicimleri de calismali."""
        legacy = (
            "---\n"
            'title: "Last Session"\n'
            "---\n\n"
            "# Last Session\n\n"
            "## Genel Bilgi\n"
            "Aciklama metni.\n\n"
            "## Session: 2026-10-07 — En yeni eski bicim\n"
            "Eski bicim birinci govde.\n\n"
            "## Session: 2026-10-06 — Bir onceki\n"
            "Eski bicim ikinci govde.\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            ctx = _run_session_start_hook(Path(folder), legacy)
        self.assertIn("## Session: 2026-10-07 — En yeni eski bicim", ctx)
        self.assertIn("Eski bicim birinci govde.", ctx)
        self.assertIn("## Session: 2026-10-06 — Bir onceki", ctx)
        self.assertNotIn("Aciklama metni.", ctx)
        self.assertNotIn("Eski bicim ikinci govde.", ctx)

        date_first = (
            "## Açıklama — Genel\n"
            "Tarih yok.\n\n"
            "## 2026-11-25 — Tarih onde baslik\n"
            "Tarih onde govde.\n\n"
            "## Tire ayirici - 2026-11-24\n"
            "Tire ayirici govde.\n\n"
            "## Previous — 2026-09-01\n"
            "Durdurulan bolum.\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            ctx2 = _run_session_start_hook(Path(folder), date_first)
        self.assertIn("## 2026-11-25 — Tarih onde baslik", ctx2)
        self.assertIn("Tarih onde govde.", ctx2)
        self.assertIn("## Tire ayirici - 2026-11-24", ctx2)
        self.assertNotIn("Tarih yok.", ctx2)
        self.assertNotIn("Tire ayirici govde.", ctx2)
        self.assertNotIn("Previous — 2026-09-01", ctx2)
        self.assertNotIn("Durdurulan bolum.", ctx2)

    def test_ps1_session_heading_pattern_matches_sh_rules(self):
        sh = (HOOKS / "session-start.sh").read_text(encoding="utf-8")
        ps1 = (HOOKS / "session-start.ps1").read_text(encoding="utf-8")
        sh_pat = re.search(r"BEYIN_SESSION_PAT='([^']+)'", sh).group(1)
        ps_pat = re.search(r"\$sessionHeadingPattern = '([^']+)'", ps1).group(1)
        # PowerShell deseni .sh desenindeki ayni baslik turlerini ve Previous kuralini tasimali.
        ps_py = re.compile(ps_pat)
        sh_norm = sh_pat.replace("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]", "[0-9]{4}-[0-9]{2}-[0-9]{2}")
        sh_py = re.compile(sh_norm)
        samples = [
            "## Telefon optimizasyonu: Honor bitti — 2026-11-25",
            "## Pc-Eye F7 — 2026-11-15/16",
            "## R9T Studio — 2026-10-19 gece",
            "## Session: 2026-10-07 — hibrit not kapsamı",
            "## Session: 2026-09-01",
            "## 2026-11-25 — Tarih onde",
            "## Başlık - 2026-11-24",
            "## Açıklama",
            "## Açıklama — Genel",
            "# Last Session",
            "modified: 2026-11-25",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(bool(ps_py.match(sample)), bool(sh_py.match(sample)))
        self.assertIn("if ($active -and $line -match '^## Previous') { break }", ps1)
        self.assertIn("$line -notmatch '^## Previous'", ps1)


class YakalaNoticeTests(unittest.TestCase):
    def test_pending_yakala_cards_are_counted_not_injected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            yk = root / "📥 000-Inbox" / "Yakala"
            yk.mkdir(parents=True)
            (yk / "a.md").write_text("---\ntype: yakala\ndurum: bekliyor\n---\nGIZLI_ICERIK\n", encoding="utf-8")
            (yk / "b.md").write_text("---\ntype: yakala\ndurum: bekliyor\n---\n", encoding="utf-8")
            (yk / "c.md").write_text("---\ntype: yakala\ndurum: islendi\n---\n", encoding="utf-8")
            ctx = _run_session_start_hook(root, "# Last Session\n")
            self.assertIn("Yakala: 2 kart bekliyor", ctx)
            self.assertNotIn("GIZLI_ICERIK", ctx)

    def test_no_notice_without_pending_cards(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ctx = _run_session_start_hook(root, "# Last Session\n")
            self.assertNotIn("Yakala:", ctx)


class PreferencesModeTests(unittest.TestCase):
    def _prepare_vault(self, root: Path, mode_pref: dict | None = None) -> None:
        comp = root / "🔮 850-Companion"
        comp.mkdir(parents=True, exist_ok=True)
        (comp / "Kurallar.md").write_text("- **kural:** Ortak test kurali.\n", encoding="utf-8")
        (comp / "Scoped-Rules.md").write_text(
            "## Rowl Engine\n- **kural:** Rowl kapsam kurali.\n", encoding="utf-8"
        )
        (comp / "Last-Session.md").write_text(
            "## Son Oturum — 2026-12-01\nGecmis oturum icerigi.\n", encoding="utf-8"
        )
        hooks = root / ".claude" / "hooks"
        scripts = root / ".claude" / "scripts"
        state = scripts / ".state"
        hooks.mkdir(parents=True, exist_ok=True)
        state.mkdir(parents=True, exist_ok=True)
        for name in ("lib.sh", "session-start.sh", "lib.ps1", "session-start.ps1"):
            shutil.copy2(HOOKS / name, hooks / name)
        shutil.copy2(SCRIPTS / "context_rules.py", scripts / "context_rules.py")
        for name in ("flush.py", "memory_maintain.py"):
            (scripts / name).write_text("pass\n", encoding="utf-8")
        if mode_pref is not None:
            (state / "preferences.json").write_text(json.dumps(mode_pref), encoding="utf-8")

    def _run_sh_raw(self, root: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items()
               if k not in ("BEYIN_INVOKED_BY", "BEYIN_CONTEXT_MODE", "AI_PROJECT", "PROJECT_NAME")}
        env["CLAUDE_PROJECT_DIR"] = str(root)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(root / ".claude" / "hooks" / "session-start.sh")],
            input='{"session_id":"pref-test"}',
            text=True,
            capture_output=True,
            cwd=root,
            env=env,
            timeout=10,
        )

    def test_sh_preferences_modes_and_env_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._prepare_vault(root, mode_pref=None)
            # preferences.json yokken varsayilan minimal
            p0 = self._run_sh_raw(root)
            self.assertEqual(p0.returncode, 0, p0.stderr)
            ctx0 = json.loads(p0.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Ortak test kurali.", ctx0)
            self.assertNotIn("Gecmis oturum icerigi.", ctx0)

            # normal -> resume + default_project aktarimi
            (root / ".claude/scripts/.state/preferences.json").write_text(
                json.dumps({"mode": "normal", "default_project": "rowl"}), encoding="utf-8"
            )
            p1 = self._run_sh_raw(root)
            self.assertEqual(p1.returncode, 0, p1.stderr)
            ctx1 = json.loads(p1.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Gecmis oturum icerigi.", ctx1)
            self.assertIn("Rowl kapsam kurali.", ctx1)

            # BEYIN_CONTEXT_MODE acikca verilirse preferences.json'i ezer
            p_ovr = self._run_sh_raw(root, {"BEYIN_CONTEXT_MODE": "minimal"})
            ctx_ovr = json.loads(p_ovr.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertNotIn("Gecmis oturum icerigi.", ctx_ovr)

            # ekonomik -> minimal
            (root / ".claude/scripts/.state/preferences.json").write_text(
                json.dumps({"mode": "ekonomik", "default_project": ""}), encoding="utf-8"
            )
            p2 = self._run_sh_raw(root)
            ctx2 = json.loads(p2.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertNotIn("Gecmis oturum icerigi.", ctx2)
            self.assertNotIn("Rowl kapsam kurali.", ctx2)

            # manuel -> bos cikis, meter total == 0, needs_reflection tuketilmez
            refl = root / ".claude/scripts/.state/needs_reflection.keep"
            refl.write_text("unutma", encoding="utf-8")
            (root / ".claude/scripts/.state/preferences.json").write_text(
                json.dumps({"mode": "manuel"}), encoding="utf-8"
            )
            p3 = self._run_sh_raw(root)
            self.assertEqual(p3.returncode, 0, p3.stderr)
            self.assertEqual(p3.stdout.strip(), "")
            meter = json.loads((root / ".claude/scripts/.state/injection-meter.json").read_text(encoding="utf-8"))
            self.assertEqual(meter["total"], 0)
            self.assertTrue(refl.exists())

    def test_ps1_preferences_modes_when_pwsh_available(self):
        pwsh = shutil.which("pwsh") or (str(Path.home() / ".local" / "pwsh" / "pwsh") if (Path.home() / ".local" / "pwsh" / "pwsh").is_file() else None)
        if not pwsh:
            self.skipTest("pwsh kurulu degil")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._prepare_vault(root, mode_pref={"mode": "normal", "default_project": "rowl"})
            env = {k: v for k, v in os.environ.items()
                   if k not in ("BEYIN_INVOKED_BY", "BEYIN_CONTEXT_MODE", "AI_PROJECT", "PROJECT_NAME")}
            env["CLAUDE_PROJECT_DIR"] = str(root)
            p1 = subprocess.run(
                [pwsh, "-NoProfile", "-NonInteractive", "-File", str(root / ".claude/hooks/session-start.ps1")],
                input='{"session_id":"pref-ps1"}', text=True, capture_output=True, cwd=root, env=env, timeout=30,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            ctx1 = json.loads(p1.stdout)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Gecmis oturum icerigi.", ctx1)
            self.assertIn("Rowl kapsam kurali.", ctx1)

            (root / ".claude/scripts/.state/preferences.json").write_text(
                json.dumps({"mode": "manuel"}), encoding="utf-8"
            )
            p2 = subprocess.run(
                [pwsh, "-NoProfile", "-NonInteractive", "-File", str(root / ".claude/hooks/session-start.ps1")],
                input='{"session_id":"pref-ps1"}', text=True, capture_output=True, cwd=root, env=env, timeout=30,
            )
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertEqual(p2.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
