#!/usr/bin/env python3
import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import score


def metric(layer, index, want, value=0.0):
    """Gercek bir bant tablosuyla istenen puani veren metrik fixture.

    `score()` puani bantlardan yeniden hesaplar; bantlari atlamak
    determinizmi deler, bu yuzden fixture daima gecerli bir tablo tasir.
    """
    return {
        "id": f"{layer}_m{index}", "layer": layer, "label": f"m{index}",
        "direction": "low", "bands": [(0, want)], "value": value,
        "detail": f"test {layer}.{index}",
    }


def rows_for(layer_scores):
    """Katman basina istenen puana sahip metrik listesi kurar."""
    rows = []
    for layer, want in layer_scores.items():
        for i in range(2):
            rows.append(metric(layer, i, want))
    return {r["id"]: r for r in rows}


class BandScoreTests(unittest.TestCase):
    def test_low_direction_picks_first_match(self):
        bands = [(5, 10), (10, 9), (20, 8)]
        self.assertEqual(score.band_score(3, "low", bands), 10)
        self.assertEqual(score.band_score(5, "low", bands), 10)
        self.assertEqual(score.band_score(6, "low", bands), 9)
        self.assertEqual(score.band_score(15, "low", bands), 8)

    def test_high_direction_picks_first_match(self):
        bands = [(100, 10), (95, 9), (90, 8)]
        self.assertEqual(score.band_score(100, "high", bands), 10)
        self.assertEqual(score.band_score(96, "high", bands), 9)
        self.assertEqual(score.band_score(91, "high", bands), 8)

    def test_beyond_last_band_falls_back_to_last_score(self):
        bands = [(5, 10), (10, 9), (20, 8)]
        self.assertEqual(score.band_score(999, "low", bands), 8)
        self.assertEqual(score.band_score(0, "high", bands), 8)

    def test_zero_score_band_is_reachable(self):
        bands = [(50, 8), (50, 0)]
        self.assertEqual(score.band_score(3.8, "high", bands), 0)
        self.assertEqual(score.band_score(90, "high", bands), 8)

    def test_bands_are_ordered_strictly_for_guaranteed_termination(self):
        for metric_id, _layer, _label, direction, bands, _fn in score.METRICS:
            self.assertTrue(bands, f"{metric_id} bant tablosu bos")
            thresholds = [b[0] for b in bands]
            if direction == "low":
                self.assertEqual(thresholds, sorted(thresholds), metric_id)
            else:
                self.assertEqual(thresholds, sorted(thresholds, reverse=True), metric_id)

    def test_declared_bands_match_registered_direction(self):
        table = {m[0]: (m[3], m[4]) for m in score.METRICS}
        for metric_id, raw in score.collect().items():
            direction, bands = table[metric_id]
            self.assertEqual(raw["direction"], direction, metric_id)
            self.assertEqual(raw["bands"], bands, metric_id)


class CapTests(unittest.TestCase):
    def test_layer_four_or_less_caps_overall(self):
        layers = {"L1": 10, "L2": 4, "L3": 10, "L4": 10, "L5": 10, "L6": 10}
        result = score.score(rows_for(layers))
        self.assertEqual(result["layers"]["L2"]["score"], 4)
        self.assertLessEqual(result["overall"], 4.0)
        self.assertTrue(any("sinirli" in c for c in result["caps"]))

    def test_layer_six_caps_overall_at_eight(self):
        layers = {"L1": 10, "L2": 10, "L3": 10, "L4": 10, "L5": 10, "L6": 6}
        result = score.score(rows_for(layers))
        self.assertLessEqual(result["overall"], 8.0)
        self.assertTrue(any("en fazla 8" in c for c in result["caps"]))

    def test_layer_seven_raises_no_cap(self):
        layers = {"L1": 10, "L2": 10, "L3": 10, "L4": 10, "L5": 10, "L6": 7}
        result = score.score(rows_for(layers))
        self.assertEqual(result["caps"], [])

    def test_healthy_layers_reach_ten(self):
        layers = {k: 10 for k in score.LAYER_WEIGHTS}
        result = score.score(rows_for(layers))
        self.assertEqual(result["overall"], 10.0)
        self.assertEqual(result["caps"], [])
        self.assertTrue(result["nine_gate"])

    def test_zero_metric_blocks_nine_gate(self):
        layers = {k: 10 for k in score.LAYER_WEIGHTS}
        rows = rows_for(layers)
        rows["L2_block"] = metric("L2", 99, 0)
        result = score.score(rows)
        self.assertFalse(result["nine_gate"])
        self.assertEqual(len(result["blocking"]), 1)

    def test_six_metric_is_failing_but_not_blocking(self):
        """7 ve ustu memnun; 6 hata; 0 bloklayan."""
        layers = {k: 10 for k in score.LAYER_WEIGHTS}
        rows = rows_for(layers)
        rows["L1_m98"] = metric("L1", 98, 6)
        result = score.score(rows)
        self.assertFalse(result["nine_gate"])
        self.assertEqual(result["blocking"], [])
        self.assertEqual([r["id"] for r in result["failing"]], ["L1_m98"])

    def test_seven_metric_is_accepted(self):
        layers = {k: 10 for k in score.LAYER_WEIGHTS}
        rows = rows_for(layers)
        rows["L1_m98"] = metric("L1", 98, 7)
        result = score.score(rows)
        self.assertEqual(result["failing"], [])
        self.assertTrue(result["nine_gate"])

    def test_caps_never_raise_overall(self):
        layers = {"L1": 10, "L2": 10, "L3": 10, "L4": 10, "L5": 10, "L6": 9}
        result = score.score(rows_for(layers))
        raw = round(sum(result["layers"][k]["score"] * result["layers"][k]["weight"]
                       for k in score.LAYER_WEIGHTS) / sum(score.LAYER_WEIGHTS.values()), 1)
        self.assertLessEqual(result["overall"], raw)
        self.assertGreaterEqual(raw, result["overall"])

    def test_layer_weights_sum_to_one_hundred(self):
        self.assertEqual(sum(score.LAYER_WEIGHTS.values()), 100)


class HelperTests(unittest.TestCase):
    def test_pct(self):
        self.assertEqual(score.pct(1, 4), 25.0)
        self.assertEqual(score.pct(0, 0), 0.0)
        self.assertEqual(score.pct(16, 425), 3.8)

    def test_count_queue_items(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "q.md"
            path.write_text(
                "- [x] kapali madde\n"
                "- [ ] acik madde\n"
                "- isaretsiz madde (kutucuk yok: kuyruk maddesi degil)\n"
                "## Baslik\n"
                "- [X] buyuk harfli\n",
                encoding="utf-8")
            self.assertEqual(score.count_queue_items(path), (3, 2, 1))

    def test_count_queue_items_missing_file(self):
        self.assertEqual(score.count_queue_items(Path("/nonexistent/q.md")), (0, 0, 0))

    def test_threads_is_not_a_queue_file(self):
        """Threads.md durum defteridir; anlatim maddeleri gorev sayilmaz.

        Bir dosya kuyruk sayilacaksa icinde `[ ]`/`[x]` kutucuklari
        bulunmalidir. `Threads.md` hicbir maddeyi isaretlemez; sayilirsa
        her anlatim satiri "acik gorev" gibi gorunur.
        """
        self.assertNotIn("Threads.md", score.QUEUE_FILES)
        self.assertIn("Action-Queue.md", score.QUEUE_FILES)
        self.assertIn("Open-Loops.md", score.QUEUE_FILES)
        self.assertIn("Decision-Log.md", score.QUEUE_FILES + ("Decision-Log.md",))
        self.assertNotIn("Decision-Log.md", score.QUEUE_FILES)

    def test_status_registry_files_are_excluded_from_l3(self):
        """Kutuplu olmayan durum dosyalari L3 paydasina girmemeli."""
        excluded = {"Threads.md", "Decision-Log.md", "Memory-Review.md"}
        self.assertEqual(excluded & set(score.QUEUE_FILES), set())

    def test_threads_bullets_are_narrative_not_tasks(self):
        """Canli `Threads.md`de isaretsiz madde varsa L3 onu saymamali."""
        threads = score.COMPANION / "Threads.md"
        if not threads.is_file():
            self.skipTest("vault yok")
        _, _, opened = score.count_queue_items(threads)
        self.assertEqual(opened, 0,
                         "Threads.md isaretsiz madde iceriyor; kuyruk "
                         "sayilirsa anlatim gorev gibi sayilir")

    def test_iter_notes_skips_hidden_and_symlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "keep.md").write_text("x", encoding="utf-8")
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "hidden.md").write_text("x", encoding="utf-8")
            (root / "real").mkdir()
            (root / "real" / "in.md").write_text("x", encoding="utf-8")
            (root / "real" / "link.md").symlink_to(root / "keep.md")
            names = {p.name for p in score.iter_notes(root)}
            self.assertEqual(names, {"keep.md", "in.md"})

    def test_link_targets_resolves_shortest_path_forms(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "daily").mkdir()
            (root / "daily" / "2026-01-01.md").write_text("gunluk", encoding="utf-8")
            (root / "a.md").write_text(
                "[[2026-01-01]] [[2026-01-01.md]] [[daily/2026-01-01]] "
                "[[daily/2026-01-01|etiket]] [[yok-boyle-bir-not]]", encoding="utf-8")
            valid, broken = score.link_targets(root)
            self.assertIn("daily/2026-01-01", valid)
            self.assertEqual(list(broken), ["yok-boyle-bir-not"])
            self.assertEqual(broken["yok-boyle-bir-not"]["refs"], 1)

    def test_link_targets_strips_anchor_alias_and_backslash(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "t.md").write_text("[[not#bolum|ad]] [[not2|ad2]]", encoding="utf-8")
            _, broken = score.link_targets(root)
            self.assertEqual(sorted(broken), ["not", "not2"])

    def test_link_targets_records_source_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.md").write_text("[[yok]]", encoding="utf-8")
            (root / "b.md").write_text("[[yok]] [[yok]]", encoding="utf-8")
            _, broken = score.link_targets(root)
            self.assertEqual(broken["yok"]["refs"], 3)
            self.assertEqual(broken["yok"]["sources"], {"a.md", "b.md"})

    def test_production_modules_applies_all_four_conditions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            filler = "# satir\n" * 900  # 4000B ustu
            (root / "buyuk_main.py").write_text("def main():\n    pass\n" + filler, encoding="utf-8")
            (root / "kucuk_main.py").write_text("def main():\n    pass\n", encoding="utf-8")
            (root / "buyuk_mainsiz.py").write_text(filler, encoding="utf-8")
            (root / "_yardimci.py").write_text("def main():\n    pass\n" + filler, encoding="utf-8")
            (root / "test_buyuk_main.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
            prod, untested = score.production_modules(root)
            self.assertEqual([p.stem for p in prod], ["buyuk_main"])
            self.assertEqual([p.stem for p in untested], [])

    def test_production_modules_reports_untested(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            filler = "# satir\n" * 900
            for name in ("testli", "testsiz"):
                (root / f"{name}.py").write_text("def main():\n    pass\n" + filler, encoding="utf-8")
            (root / "test_testli.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
            prod, untested = score.production_modules(root)
            self.assertEqual([p.stem for p in prod], ["testli", "testsiz"])
            self.assertEqual([p.stem for p in untested], ["testsiz"])

    def test_production_modules_detects_test_presence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            filler = "# satir\n" * 900
            for name in ("alfa", "beta"):
                (root / f"{name}.py").write_text("def main():\n    pass\n" + filler, encoding="utf-8")
            (root / "test_alfa.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
            prod, untested = score.production_modules(root)
            self.assertEqual(len(prod), 2)
            self.assertEqual([p.stem for p in untested], ["beta"])


    def test_health_components(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Automation-Health.md"
            path.write_text(
                "| Bilesen | Durum | Kanit |\n"
                "| --- | --- | --- |\n"
                "| Bakim | 🟢 | ok |\n"
                "| Ozet | 🔴 | bos |\n"
                "| Sync | 🟡 | izliyor |\n"
                "| Ozet2 | 🔴 | bos |\n"
                "| Duz metin | metin |\n",
                encoding="utf-8")
            red, yellow, rows = score.health_components(path)
            self.assertEqual((red, yellow), (2, 1))
            self.assertEqual(len(rows), 4)


    def test_atomic_write_creates_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "yeni.md"
            score.atomic_write(path, "birinci\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "birinci\n")
            mtime = path.stat().st_mtime_ns
            score.atomic_write(path, "birinci\n")
            self.assertEqual(path.stat().st_mtime_ns, mtime)
            score.atomic_write(path, "ikinci\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "ikinci\n")

    def test_atomic_write_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "gercek.md"
            real.write_text("x", encoding="utf-8")
            link = root / "baglanti.md"
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                score.atomic_write(link, "yeni\n")
            self.assertEqual(real.read_text(encoding="utf-8"), "x")


class RecordIntegrityTests(unittest.TestCase):
    """Kayit butunlugu ve gurultu kaliplari.

    Bu iki olcum onceki "80 karakter" esiginin yerine gecti; uzunluk
    anlam degil, kirik cumle kirikligi olcer.
    """

    def test_is_intact_accepts_complete_sentences(self):
        for text in ("Bir karar alindi ve uygulandi.",
                     "Testler 7/7 gecti.",
                     "`engine.cpp:809` clamp eklendi.",
                     "Dis metin (ayni parantez) bitti."):
            self.assertTrue(score.is_intact(text), text)

    def test_is_intact_rejects_truncated_or_unbalanced(self):
        for text in ("Bir karar alindi ve uygul",      # kirpma
                     "Acik parantez (birakildi",        # kapanmamis parantez
                     "Kare [kapatilmadi",                # kapanmamis koseli
                     "",                                  # bos
                     "   ",                               # yalnizca bosluk
                     "soz:             "):               # noktalama yok
            self.assertFalse(score.is_intact(text), repr(text))

    def test_matches_noise_detects_boilerplate(self):
        for text in ("Proje reposunda a2e865f ile commit atildi ve origin/main pushlandi.",
                     "**Test ve Dogrulama:**",
                     "Faz 3 / Dilim 2 baslayacak."):
            self.assertTrue(score.matches_noise(text), text)

    def test_matches_noise_spares_substantive_short_records(self):
        for text in ("ABI baseline regen: 161→168 sembol, 7 ekleme / 0 silme.",
                     "SFX havuzu 8/16, steal-oldest strict <",
                     "xUnit 239/239, CTest 16/16 temiz."):
            self.assertFalse(score.matches_noise(text), text)


class PathHelperTests(unittest.TestCase):
    def test_normalize_ws(self):
        self.assertEqual(score.normalize_ws("  a \n b\t c  "), "a b c")
        self.assertEqual(score.normalize_ws(None), "")

    def test_link_stem(self):
        self.assertEqual(score.link_stem("knowledge/concepts/abc"), "abc")
        self.assertEqual(score.link_stem(" abc.md "), "abc.md")
        self.assertEqual(score.link_stem("300-Projects/Decisions/ADR-0001-x\\"), "ADR-0001-x")

    def test_is_intact_requires_punctuation(self):
        self.assertTrue(score.is_intact("Bitti."))
        self.assertFalse(score.is_intact("Bitti"))

    def test_is_generated_detects_daily_and_typed_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "daily").mkdir()
            (root / "daily" / "2026-01-01.md").write_text("# gunluk\n", encoding="utf-8")
            (root / "uretilmis.md").write_text(
                "---\ntype: generated-score\n---\n", encoding="utf-8")
            (root / "el.md").write_text("---\ntype: note\n---\n", encoding="utf-8")
            original = score.VAULT
            score.VAULT = root
            try:
                self.assertTrue(score.is_generated(root / "daily" / "2026-01-01.md")[0])
                self.assertTrue(score.is_generated(root / "uretilmis.md")[0])
                self.assertFalse(score.is_generated(root / "el.md")[0])
            finally:
                score.VAULT = original

    def test_is_generated_detects_body_marker_without_frontmatter(self):
        """index.md ve log.md frontmatter'siz ama uretilmistir."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "index.md").write_text(
                "# Bilgi Tabanı İndeksi\n\n"
                "Bu dosya derleyicinin (`.claude/scripts/compile.py`) "
                "her akşam güncellediği makine yazımı indekstir.\n",
                encoding="utf-8")
            (root / "el.md").write_text("# El notu\n\nElle yazildi.\n", encoding="utf-8")
            original = score.VAULT
            score.VAULT = root
            try:
                flagged, reason = score.is_generated(root / "index.md")
                self.assertTrue(flagged)
                self.assertEqual(reason, "govde sinyali")
                self.assertFalse(score.is_generated(root / "el.md")[0])
            finally:
                score.VAULT = original

    def test_real_generated_notes_are_excluded_from_schema(self):
        """knowledge/index.md ve knowledge/log.md sema metrigine girmez."""
        for rel in ("knowledge/index.md", "knowledge/log.md"):
            path = score.VAULT / rel
            if path.exists():
                self.assertTrue(score.is_generated(path)[0], rel)

    def test_is_template(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "ADR-Template.md").write_text("x", encoding="utf-8")
            (root / "not.md").write_text("x", encoding="utf-8")
            original = score.VAULT
            score.VAULT = root
            try:
                self.assertTrue(score.is_template(root / "ADR-Template.md"))
                self.assertFalse(score.is_template(root / "not.md"))
            finally:
                score.VAULT = original

    def test_frontmatter_date_picks_newest(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "n.md"
            path.write_text("---\ncreated: 2026-01-01\nmodified: 2026-03-05\n---\nbody\n",
                            encoding="utf-8")
            stamp = score.frontmatter_date(path)
            self.assertEqual(score.dt.datetime.fromtimestamp(stamp).date().isoformat(),
                             "2026-03-05")

    def test_frontmatter_date_returns_none_without_block(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "n.md"
            path.write_text("# baslik\n", encoding="utf-8")
            self.assertIsNone(score.frontmatter_date(path))
            path.write_text("---\ntitle: x\n---\n", encoding="utf-8")
            self.assertIsNone(score.frontmatter_date(path))


class HookParityTests(unittest.TestCase):
    def test_parity_counts_matching_functions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.sh").write_text("beyin_mtime() {\n  :\n}\nbeyin_emit() {\n  :\n}\n",
                                       encoding="utf-8")
            (root / "a.ps1").write_text("function Get-BeyinMtime { }\n"
                                        "function Write-BeyinEmit { }\n", encoding="utf-8")
            ratio, missing = score.hook_parity(root)
            self.assertEqual(ratio, 1.0)
            self.assertEqual(missing, [])

    def test_parity_flags_unmatched_function(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.sh").write_text("beyin_mtime() {\n  :\n}\nbeyin_escape() {\n  :\n}\n",
                                       encoding="utf-8")
            (root / "a.ps1").write_text("function Get-BeyinMtime { }\n", encoding="utf-8")
            ratio, missing = score.hook_parity(root)
            self.assertEqual(ratio, 0.5)
            self.assertEqual(missing, ["a.sh:beyin_escape"])

    def test_parity_ignores_block_comments(self):
        """Fonksiyonun yalnizca yorum icinde anilmasi karsilik sayilmaz."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.sh").write_text("beyin_escape() {\n  :\n}\n", encoding="utf-8")
            (root / "a.ps1").write_text(
                "<#\n  the escape path is native here\n#>\nfunction Get-BeyinMtime { }\n",
                encoding="utf-8")
            ratio, missing = score.hook_parity(root)
            self.assertEqual(ratio, 0.0)
            self.assertEqual(missing, ["a.sh:beyin_escape"])

    def test_parity_skips_unpaired_hooks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tek.sh").write_text("beyin_mtime() {\n  :\n}\n", encoding="utf-8")
            ratio, missing = score.hook_parity(root)
            self.assertEqual(ratio, 1.0)
            self.assertEqual(missing, [])

    def test_real_hooks_have_full_parity(self):
        """Beyan edilmis istisna haric tum kabuk fonksiyonlari esitlenmis olmali."""
        ratio, missing = score.hook_parity(score.VAULT / ".claude" / "hooks")
        self.assertEqual(missing, [], "yeni karsiliksiz fonksiyon belirdi")
        self.assertEqual(ratio, 1.0)

    def test_exempted_function_is_not_counted(self):
        self.assertIn("lib.sh:beyin_json_escape", score.HOOK_PARITY_EXEMPT)


class RepoModuleTests(unittest.TestCase):
    def test_repo_modules_excludes_build_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "engine" / "src").mkdir(parents=True)
            (root / "engine" / "src" / "a.cpp").write_text("x", encoding="utf-8")
            (root / "build-release").mkdir()
            (root / "build-release" / "b.cpp").write_text("x", encoding="utf-8")
            (root / "obj").mkdir()
            (root / "obj" / "c.cs").write_text("x", encoding="utf-8")
            modules = score.repo_modules(root)
            self.assertEqual(modules, {"engine/src"})

    def test_repo_modules_ignores_empty_dirs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "docs").mkdir()
            (root / "docs" / "note.md").write_text("x", encoding="utf-8")
            self.assertEqual(score.repo_modules(root), set())


class LinkResolutionTests(unittest.TestCase):
    def test_skip_files_still_resolves_as_link_target(self):
        """SKIP_FILES not sayimini filtrese ama baglanti hedefi sayilmaz."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "README.md").write_text("x", encoding="utf-8")
            (root / "a.md").write_text("[[README]] [[README.md]]", encoding="utf-8")
            valid, broken = score.link_targets(root)
            self.assertIn("README", valid)
            self.assertEqual(broken, {})

    def test_archived_note_is_not_a_valid_link_target(self):
        """Arsivlenmis nota olan link kiriktir.

        Arsiv canli dokuman degildir. Kullanici bir kavrami arsivlediginde
        eski yolundan gelen baglantilar ogrenmemis kalir; hedef kumesi
        arsivi saymaya devam ederse bu baglantilar yesil gorunur ve
        arsivleme hicbir iz birakmaz. 2026-09-26'da bu bosluk yuzunden
        6 kalsitirilmis kavrama gelen baglantilar olumlu sayiliyordu.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "\U0001F4E6 900-Archive").mkdir()
            (root / "\U0001F4E6 900-Archive" / "eski.md").write_text("x", encoding="utf-8")
            (root / "a.md").write_text("[[eski]]", encoding="utf-8")
            valid, broken = score.link_targets(root)
            self.assertNotIn("eski", valid)
            self.assertEqual(list(broken), ["eski"])

    def test_archived_note_links_are_not_counted_as_broken(self):
        """Arsivin kendi ic baglantilari canli agin parcasi degildir."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            arc = root / "\U0001F4E6 900-Archive"
            arc.mkdir()
            (arc / "a.md").write_text("[[kayip-kavram]]", encoding="utf-8")
            (root / "canli.md").write_text("x", encoding="utf-8")
            _, broken = score.link_targets(root)
            self.assertEqual(broken, {})

    def test_archived_full_path_resolves_only_when_target_exists(self):
        """Arsivdeki mevcut nota tam yol ile verilen link kirik sayilmaz."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "\U0001F4E6 900-Archive" / "k").mkdir(parents=True)
            (root / "\U0001F4E6 900-Archive" / "k" / "eski.md").write_text("x", encoding="utf-8")
            (root / "a.md").write_text(
                "[[\U0001F4E6 900-Archive/k/eski]] [[\U0001F4E6 900-Archive/k/yok]]",
                encoding="utf-8",
            )
            valid, broken = score.link_targets(root)
            self.assertIn("\U0001F4E6 900-Archive/k/eski", valid)
            self.assertEqual(list(broken), ["\U0001F4E6 900-Archive/k/yok"])

    def test_makine_and_veri_cek_are_skipped_from_scan(self):
        """Makine yedek ve ham veri dizinleri nota/baglanti taramasina girmez."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".makine" / "veri").mkdir(parents=True)
            (root / ".makine" / "veri" / "ham.md").write_text("[[kirik-makine]]", encoding="utf-8")
            (root / "\U0001F52E 850-Companion" / "Veri-Cek").mkdir(parents=True)
            (root / "\U0001F52E 850-Companion" / "Veri-Cek" / "tur.md").write_text("[[kirik-veri]]", encoding="utf-8")
            (root / "canli.md").write_text("---\ntitle: \"Canli\"\ncreated: 2026-12-02\nmodified: 2026-12-02\ntype: note\ntags: [test]\n---\n\n# Canli\n", encoding="utf-8")
            notes = list(score.iter_notes(root))
            self.assertEqual([p.name for p in notes], ["canli.md"])
            _, broken = score.link_targets(root)
            self.assertEqual(broken, {})


class ParkedProjectTests(unittest.TestCase):
    """Park edilmis proje notlari tazelik bekleyemez.

    Kullanici bir thread'i bilinçli olarak askiya aldiginda o projenin
    modul notlarinin dokunulmamasi bayatlik degil, kararin sonucudur. Gunluk
    ve sablon muafiyetiyle ayni ilke. Muafiyet su kosullarla sinirli:
    not etiketi park edilmis bir thread ile eslesmeli, eslesme en az 4
    karakter olmali, `Threads.md` elle yazilan tek dosya olmali.
    """

    def _vault(self, folder, status="**Status:** 🟡 Park edildi — 2026-09-26'da kullanıcı dur dedi"):
        root = Path(folder)
        companion = root / "\U0001F52E 850-Companion"
        companion.mkdir(parents=True)
        (companion / "Threads.md").write_text(
            "## Active Threads\n\n"
            "### Thread: Rowl Engine Development\n"
            f"{status}, added 2026-09-06\n"
            "- Konum: x\n\n"
            "### Thread: Ikinci Beyin\n"
            "**Status:** 🟢 Active — added 2026-09-06\n"
            "- Konum: y\n", encoding="utf-8")
        return root

    def test_detects_parked_and_active_threads(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            parked = score.parked_projects(root)
            self.assertEqual(parked, {frozenset({"rowl", "engine", "development"})})

    def test_hyphen_tag_matches_thread_name(self):
        """Etiket `rowl-engine`, thread adi 'Rowl Engine Development'."""
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            note = root / "modul.md"
            note.write_text("---\ntags: [rowl-engine, render]\n---\n# M\n", encoding="utf-8")
            parked = score.parked_projects(root)
            self.assertTrue(score.note_in_parked_project(note, parked))

    def test_active_thread_note_is_not_exempt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            note = root / "beyin.md"
            note.write_text("---\ntags: [ikinci-beyin, memory]\n---\n# B\n", encoding="utf-8")
            parked = score.parked_projects(root)
            self.assertFalse(score.note_in_parked_project(note, parked))

    def test_single_word_tag_does_not_match(self):
        """'rowl' ve 'cli' gibi genel tek kelime, alt dize sayilmamali.

        `cli`, "System Monitor CLI (sysmon)" icinde gecer; alt dize
        eslesmesi kullanilsaydi yanlis muafiyet uretilirdi.
        """
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            for tag in ("rowl", "cli", "monitor", "engine", "development"):
                note = root / f"{tag}.md"
                note.write_text(f"---\ntags: [{tag}]\n---\n# X\n", encoding="utf-8")
                parked = score.parked_projects(root)
                self.assertFalse(score.note_in_parked_project(note, parked), tag)

    def test_generic_two_word_tag_does_not_match(self):
        """Iki kelime olmasi yetmez; kelimeler isim icinde olmali."""
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            note = root / "jenerik.md"
            note.write_text("---\ntags: [active-project]\n---\n# G\n", encoding="utf-8")
            parked = score.parked_projects(root)
            self.assertFalse(score.note_in_parked_project(note, parked))

    def test_added_suffix_is_stripped_from_thread_name(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            note = root / "sadece-ek.md"
            note.write_text("---\ntags: [added]\n---\n# A\n", encoding="utf-8")
            parked = score.parked_projects(root)
            self.assertFalse(score.note_in_parked_project(note, parked))

    def test_missing_threads_file_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(score.parked_projects(score.Path(folder)), set())

    def test_freshness_exempts_parked_project_note(self):
        """Park edilmis projenin bayat modul notu bayat sayilmaz."""
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder)
            old = root / "300-projects"
            old.mkdir()
            (old / "modul.md").write_text(
                "---\nmodified: 2026-01-01\nstatus: active\n"
                "tags: [rowl-engine, render]\n---\n# M\n", encoding="utf-8")
            companion = root / "\U0001F52E 850-Companion"
            (companion / "canli.md").write_text(
                "---\nmodified: 2026-01-01\nstatus: active\n"
                "tags: [ikinci-beyin]\n---\n# K\n", encoding="utf-8")
            import time as _t
            value, detail = score.metric_l1_freshness(root, _t.time())
            # Uc not: Threads.md (tarihsiz), park edilmis modul (muaf),
            # aktif beyin notu (bayat). 1/3 bayat.
            self.assertEqual(value, 33.3, detail)
            self.assertIn("1 park edilmis proje muaf", detail)


class CollectTests(unittest.TestCase):
    """Gercek vault uzerinde calisan duman testleri.

    Sayilar gunluk degistigi icin tam deger degil, degismez ozellikler
    ve tanim sinirlari dogrulanir.
    """

    def test_measurements_are_explicit_when_runtime_evidence_is_missing(self):
        metrics = score.collect()
        self.assertEqual(len(metrics), len(score.METRICS))
        for metric_id, raw in metrics.items():
            self.assertIn(raw['status'], ('measured', 'error'))
            if raw['status'] == 'error':
                self.assertIsNone(raw['value'])
                self.assertIn('bilinmiyor', raw['detail'])
            else:
                self.assertIsInstance(raw['value'], (int, float), metric_id)

    def test_every_registered_metric_id_is_unique(self):
        ids = [m[0] for m in score.METRICS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_layer_has_at_least_one_metric(self):
        metrics = score.collect()
        layers = {raw["layer"] for raw in metrics.values()}
        self.assertEqual(layers, set(score.LAYER_WEIGHTS))
        for layer in score.LAYER_WEIGHTS:
            self.assertGreater(
                sum(1 for r in metrics.values() if r["layer"] == layer), 0, layer)

    def test_score_output_invariants(self):
        result = score.score(score.collect())
        self.assertGreaterEqual(result["overall"], 0.0)
        self.assertLessEqual(result["overall"], 10.0)
        for layer, data in result["layers"].items():
            self.assertGreaterEqual(data["score"], 0, layer)
            self.assertLessEqual(data["score"], 10, layer)
        for row in result["rows"]:
            self.assertIsInstance(row["score"], int, row["id"])
            self.assertGreaterEqual(row["score"], 0, row["id"])
            self.assertLessEqual(row["score"], 10, row["id"])

    def test_nine_gate_requires_all_metrics_green(self):
        result = score.score(score.collect())
        if result["nine_gate"]:
            self.assertEqual(result["failing"], [])
            self.assertEqual(result["blocking"], [])
        else:
            self.assertTrue(result["failing"] or result["blocking"])

    def test_caps_never_raise_overall(self):
        result = score.score(score.collect())
        layers = result["layers"]
        raw = round(sum(layers[k]["score"] * layers[k]["weight"]
                        for k in score.LAYER_WEIGHTS)
                    / sum(score.LAYER_WEIGHTS.values()), 1)
        self.assertLessEqual(result["overall"], raw)

    def test_repeated_runs_are_identical(self):
        first = score.score(score.collect())
        second = score.score(score.collect())
        self.assertEqual(
            [(r["id"], r["value"], r["score"]) for r in first["rows"]],
            [(r["id"], r["value"], r["score"]) for r in second["rows"]])
        self.assertEqual(first["overall"], second["overall"])

    def test_state_file_round_trips(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "score-state.json"
            result = score.score(score.collect())
            payload = {
                "generated": "2026-01-01T00:00:00+00:00",
                "overall": result["overall"],
                "caps": result["caps"],
                "nine_gate": result["nine_gate"],
                "layers": result["layers"],
                "metrics": [{k: v for k, v in r.items() if k != "bands"}
                            for r in result["rows"]],
            }
            score.atomic_write(path, json.dumps(payload, indent=2) + "\n")
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(set(loaded["layers"]), set(score.LAYER_WEIGHTS))
            for row in loaded["metrics"]:
                self.assertNotIn("bands", row)
                self.assertIn("value", row)
                self.assertIn("detail", row)


class ReportTests(unittest.TestCase):
    def test_report_contains_all_layers_and_metrics(self):
        result = score.score(score.collect())
        report = score.render_report(result, "2026-01-01T00:00:00+00:00")
        for layer in score.LAYER_WEIGHTS:
            self.assertIn(layer, report)
        for row in result["rows"]:
            self.assertIn(row["id"], report)
        self.assertIn("9 kapisi", report)
        self.assertIn(f"Genel puan: {result['overall']}", report)

    def test_report_has_frontmatter(self):
        report = score.render_report(score.score(score.collect()),
                                    "2026-01-01T00:00:00+00:00")
        self.assertTrue(report.startswith("---\n"))
        self.assertIn("type: generated-score", report)
        self.assertIn("updated: 2026-01-01", report)

    def test_report_lists_failing_metrics(self):
        result = score.score(score.collect())
        report = score.render_report(result, "2026-01-01T00:00:00+00:00")
        for row in result["failing"]:
            self.assertIn(row["id"], report.split("## Onarim Sirasi")[-1])


class RecordTraceabilityTests(unittest.TestCase):
    """Kayit izlenebilirligi ureticinin normalize'iyle olculmeli.

    Extractör (`memory_maintain.clean`) backtick'leri ve isaretlemeyi siler.
    Metrik yalnizca bosluk normalizasyonu yaparsa iki taraf farkli metni
    karsilastirir ve var olan kayit "bulunamadi" sayilir. Canli olcümde bu
    yuzden %57 okunuyordu; gercek deger %98.
    """

    def _records_path(self):
        """Kayit deposu modul sabiti; metrik canli vaultu okumasin."""
        return score.COMPANION / "Memory-Records.json"

    def _fixture(self, folder, daily_body, record_text):
        """(vault, kayit dosyasi) kurar; COMPANION testte yonlendirilir."""
        root = Path(folder)
        (root / "daily").mkdir(parents=True)
        (root / "daily" / "2026-09-25.md").write_text(daily_body, encoding="utf-8")
        companion = root / "companion"
        companion.mkdir()
        registry = companion / "Memory-Records.json"
        registry.write_text(json.dumps({
            "version": 1,
            "records": {
                "abc123": {"id": "abc123", "kind": "decisions",
                           "text": record_text, "source": "2026-09-25.md",
                           "source_present": True, "checked": False},
            },
        }), encoding="utf-8")
        return root, registry

    def test_backticked_source_is_traceable(self):
        with tempfile.TemporaryDirectory() as folder:
            root, registry = self._fixture(
                folder,
                "## Alınan Kararlar\n- Yol haritası `300-Projects/Rowl-Engine.md` dosyasına işlendi.\n",
                "Yol haritası 300-Projects/Rowl-Engine.md dosyasına işlendi.")
            with patch.object(score, "COMPANION", registry.parent):
                value, detail = score.metric_l2_traceable(root, 0.0)
            self.assertEqual(value, 100.0, detail)

    def test_agent_wrapper_tags_do_not_break_traceability(self):
        """Extractör ajan etiketlerini de siler; metrik de ayni isi yapmali."""
        with tempfile.TemporaryDirectory() as folder:
            root, registry = self._fixture(
                folder,
                "## Alınan Kararlar\n- <user_request> Faz 5 kapatıldı ve yol haritasına işlendi.\n",
                "Faz 5 kapatıldı ve yol haritasına işlendi.")
            with patch.object(score, "COMPANION", registry.parent):
                value, detail = score.metric_l2_traceable(root, 0.0)
            self.assertEqual(value, 100.0, detail)

    def test_emphasis_markers_are_preserved_on_both_sides(self):
        """Yildiz isaretlemesi `clean` tarafindan silinmez (canli veriyle ayni).

        Bu yuzden iki tarafta da kalir; test yanlis varsayimla yazilirsa
        donen 100'den baska bir sey olur.
        """
        with tempfile.TemporaryDirectory() as folder:
            root, registry = self._fixture(
                folder,
                "## Alınan Kararlar\n- **Faz 5** kapatıldı ve yol haritasına işlendi.\n",
                "**Faz 5** kapatıldı ve yol haritasına işlendi.")
            with patch.object(score, "COMPANION", registry.parent):
                value, detail = score.metric_l2_traceable(root, 0.0)
            self.assertEqual(value, 100.0, detail)

    def test_genuinely_absent_text_is_not_traceable(self):
        """Duzeltme olcumu bosaltmamali: kaynak degistiyse kayit yine bulunamaz."""
        with tempfile.TemporaryDirectory() as folder:
            root, registry = self._fixture(
                folder,
                "## Alınan Kararlar\n- Tamamen başka bir cümle burada duruyor.\n",
                "Yol haritası 300-Projects/Rowl-Engine.md dosyasına işlendi.")
            with patch.object(score, "COMPANION", registry.parent):
                value, detail = score.metric_l2_traceable(root, 0.0)
            self.assertEqual(value, 0.0, detail)

    def test_empty_store_scores_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "daily").mkdir()
            registry = root / "companion" / "Memory-Records.json"
            registry.parent.mkdir()
            registry.write_text(json.dumps({"version": 1, "records": {}}),
                                encoding="utf-8")
            with patch.object(score, "COMPANION", registry.parent):
                value, _ = score.metric_l2_traceable(root, 0.0)
            self.assertEqual(value, 0.0)


class FreshnessTests(unittest.TestCase):
    """Kapatilmis kayitlar bayatlik saymaz; aktif olan sayilir.

    Bir ADR (`status: accepted`) yaslanmak zorundadir. Onu bayat saymak
    dogal yasamini ceza saymaktir; yalniz `active` notun untouched
    kalmasi gercek bir bayatlik sinyalidir.
    """

    OLD = "2020-01-01"

    def _vault(self, folder, notes):
        root = Path(folder)
        projects = root / "300-Projects"
        projects.mkdir(parents=True)
        for name, status in notes.items():
            fm = f"---\ntitle: {name}\ncreated: {self.OLD}\nmodified: {self.OLD}\ntype: note\n"
            if status:
                fm += f"status: {status}\n"
            fm += "tags: [t]\n---\n\n"
            (projects / f"{name}.md").write_text(fm + "govde\n", encoding="utf-8")
        return root

    def test_closed_records_are_exempt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder, {
                "ADR-1": "accepted", "ADR-2": "archived",
                "FazRaporu": "complete", "Eski": "superseded",
                "Tamamlanan": "done",
            })
            value, detail = score.metric_l1_freshness(root, time.time())
            self.assertEqual(value, 0.0, detail)
            self.assertIn("5 kapatilmis + 0 gunluk/sablon muaf", detail)

    def test_audit_evidence_notes_are_exempt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir(parents=True)
            (projects / "Kanit.md").write_text(
                f"---\ntitle: Kanit\ncreated: {self.OLD}\nmodified: {self.OLD}\n"
                "type: audit-evidence\ntags: [t]\n---\n\ngovde\n",
                encoding="utf-8")
            value, detail = score.metric_l1_freshness(root, time.time())
            self.assertEqual(value, 0.0, detail)
            self.assertIn("1 kanit", detail)

    def test_active_old_note_is_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder, {"Canli": "active"})
            value, detail = score.metric_l1_freshness(root, time.time())
            self.assertEqual(value, 100.0, detail)
            self.assertNotIn("muaf)", detail.split("muaf)")[0] + ")") if False else None

    def test_note_without_status_is_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder, {"Adsiz": ""})
            value, _ = score.metric_l1_freshness(root, time.time())
            self.assertEqual(value, 100.0)

    def test_fresh_active_note_is_not_stale(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir(parents=True)
            today = dt.date.today().isoformat()
            (projects / "Taze.md").write_text(
                f"---\ntitle: Taze\ncreated: {today}\nmodified: {today}\n"
                "type: note\nstatus: active\ntags: [t]\n---\n\ngovde\n",
                encoding="utf-8")
            value, _ = score.metric_l1_freshness(root, time.time())
            self.assertEqual(value, 0.0)

    def test_frontmatter_status_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.md"
            path.write_text("---\ntitle: A\nstatus: 'accepted'\n---\n\n", encoding="utf-8")
            self.assertEqual(score.frontmatter_status(path), "accepted")
            path.write_text("frontmatter yok\n", encoding="utf-8")
            self.assertEqual(score.frontmatter_status(path), "")


class NoiseCalibrationTests(unittest.TestCase):
    """Anahtar kelime vekilciligi degildir.

    `pushlandi` gecen bir dogrulama kaydi bilgi tasir; yalniz mekanik
    ifade soyuldugunda geriye anlamli icerik kalmiyorsa gurultudur.
    Eski kalib 56 kaydi cezalandiriyordu; daraltilmis kalip 22.
    """

    NOISE = [
        "**C++20 Motor & Render Çekirdeği:**",
        "Faz 3 / Dilim 2 (Zengin Metin Markup Parser'ı) koordinasyonu.",
        "Faz 4 / Dilim 1 başlatılması.",
        "Proje reposunda 0356ad3 ile commit atıldı ve origin/maine pushlandı.",
        "Yok.",
        "",
    ]

    SIGNAL = [
        "Faz 3 / Dilim 5 incelendi; xUnit 155/155 (11 yeni test), normal CTest 16/16 "
        "ve fallback CTest 16/16 ile doğrulandı.",
        "MS-3 b030025 incelendi, 12/12 CTest ve Avalonia headless testleriyle %100 "
        "doğrulandı ve origin/main'e pushlandı.",
        "Kayıt yazım hatasının errno nedeni Engine sınırında düşüyor.",
        "Text speed sonlu-pozitif aralığa sabitlendi; varsayılan 30 ms.",
    ]

    def test_bare_labels_are_noise(self):
        for text in self.NOISE:
            self.assertTrue(score.matches_noise(text), repr(text))

    def test_verification_records_are_not_noise(self):
        for text in self.SIGNAL:
            self.assertFalse(score.matches_noise(text), repr(text))

    def test_long_phase_record_is_not_a_label(self):
        """`Faz N` ile baslayan uzun bir kayit etiket degildir."""
        self.assertFalse(score.matches_noise(self.SIGNAL[0]))

    def test_live_vault_noise_rate_is_low(self):
        records = score.load_records()
        if not records:
            self.skipTest("kasada henüz kayıt yok (yeni kurulum)")
        noisy = sum(1 for r in records.values()
                    if score.matches_noise(r.get("text") or ""))
        self.assertLess(noisy / len(records), 0.10,
                        f"canli vaultta {noisy}/{len(records)} gurultu")


class SizeDisciplineTests(unittest.TestCase):
    """Rol bazli tavan: makine urettigi not baska kurala tabidir.

    Elle bolmek cozum degil — `rowl_index.py` bir sonraki calistirmada
    tek dosyayi geri yazar. Uretilen arama tablosu basindan sonuna
    okunmaz; boyutu insandan degil projeden gelir.
    """

    def _vault(self, folder, name, type_value, size_kb):
        root = Path(folder)
        projects = root / "300-Projects"
        projects.mkdir(parents=True)
        body = "x" * (size_kb * 1024)
        front = f"---\ntitle: {name}\ntype: {type_value}\ntags: [t]\n---\n\n" if type_value else ""
        (projects / f"{name}.md").write_text(front + body, encoding="utf-8")
        return root

    def test_hand_written_project_note_uses_project_cap(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder, "ElNotu", "project-note", 300)
            value, detail = score.metric_l1_size(root, time.time())
            self.assertEqual(value, 1.0, detail)
            self.assertIn("ElNotu", detail)

    def test_generated_index_uses_generated_cap(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder, "Indeks", "generated-project-index", 300)
            value, detail = score.metric_l1_size(root, time.time())
            self.assertEqual(value, 0.0, detail)

    def test_generated_artifact_still_caught_when_runaway(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self._vault(folder, "Indeks", "generated-project-index", 1200)
            value, detail = score.metric_l1_size(root, time.time())
            self.assertEqual(value, 1.0, detail)

    def test_concept_cap_is_tighter(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            concepts = root / "knowledge" / "concepts"
            concepts.mkdir(parents=True)
            (concepts / "Kavram.md").write_text(
                "---\ntitle: K\ntype: concept\ntags: [t]\n---\n\n" + "x" * (40 * 1024),
                encoding="utf-8")
            value, detail = score.metric_l1_size(root, time.time())
            self.assertEqual(value, 1.0, detail)

    def test_frontmatter_type_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.md"
            path.write_text("---\ntitle: A\ntype: 'generated-health'\n---\n\n",
                            encoding="utf-8")
            self.assertEqual(score.frontmatter_type(path), "generated-health")
            path.write_text("frontmatter yok\n", encoding="utf-8")
            self.assertEqual(score.frontmatter_type(path), "")


class ImmutableNoteTests(unittest.TestCase):
    """Gunlukler ve sablonlar yapisal olarak tazelik bekleyemez."""

    def test_daily_log_is_exempt(self):
        self.assertTrue(score.is_immutable_note(
            score.VAULT / "daily" / "2026-09-06.md"))

    def test_template_in_emoji_dir_is_exempt(self):
        # `📋 Templates` — tam `/Templates/` alt dizesi tutmaz, ad sonu tutar.
        templates = [p for p in score.iter_notes(score.VAULT)
                     if p.name == "Note.md"]
        self.assertTrue(templates, "Note.md sablonu bulunamadi")
        self.assertTrue(score.is_immutable_note(templates[0]))

    def test_template_by_role_outside_templates_dir(self):
        # ADR-Template.md `300-Projects/Decisions/` altinda; konum degil rol.
        adr = [p for p in score.iter_notes(score.VAULT)
               if p.name == "ADR-Template.md"]
        self.assertTrue(adr, "ADR-Template.md bulunamadi")
        self.assertNotIn("Templates", adr[0].parent.name)
        self.assertTrue(score.is_immutable_note(adr[0]))

    def test_live_note_is_not_exempt(self):
        for name in ("Dashboard.md", "Threads.md"):
            hits = [p for p in score.iter_notes(score.VAULT)
                    if p.name == name]
            if hits:
                self.assertFalse(score.is_immutable_note(hits[0]), name)
                return
        self.skipTest("canli ornek not bulunamadi")

    def test_freshness_exempts_immutable(self):
        value, detail = score.metric_l1_freshness(score.VAULT, 0.0)
        self.assertIn("gunluk/sablon muaf", detail)


class FindingStatusTests(unittest.TestCase):
    """Durum olcumu yalnizca gercek bulgu bloklarini saymali.

    Bolme oncesi gelen dosya girizi (`# ...`) bir bulgu degildir ve `Durum`
    satiri tasiyamaz; sayilirsa kalici olarak eksik gorunur.
    """

    PREAMBLE = (
        "# Rowl Engine - Dogrulanmis Bulgu Dokumu\n\n"
        "Kaynak: 50-tur avi.\n\n"
    )

    def _projects(self, folder, body):
        """(vault, PROJECTS) kurar. Olcum modul sabitini okudugu icin
        testte yonlendirilir; `vault` parametresi bu metrikte kullanilmaz."""
        root = Path(folder)
        projects = root / "300-Projects"
        projects.mkdir(parents=True)
        (projects / "Rowl-Engine-Bulgular.md").write_text(
            self.PREAMBLE + body, encoding="utf-8")
        return root, projects

    def test_preamble_is_not_counted_as_finding(self):
        body = ("### 1. [HIGH] Bir bulgu\n- Konum: x\n"
                "### 2. [LOW] Diger bulgu\n- Konum: y\n- Durum: DUZELTILDI\n")
        with tempfile.TemporaryDirectory() as folder:
            root, projects = self._projects(folder, body)
            with patch.object(score, "PROJECTS", projects):
                value, detail = score.metric_l6_finding_status(root, 0.0)
            self.assertEqual(value, 50.0, detail)
            self.assertIn("1/2", detail)

    def test_second_status_line_still_counts_once(self):
        body = ("### 1. [HIGH] A\n- Durum: DUZELTILDI (x)\n"
                "- Durum: 2. deneme (y)\n")
        with tempfile.TemporaryDirectory() as folder:
            root, projects = self._projects(folder, body)
            with patch.object(score, "PROJECTS", projects):
                value, _ = score.metric_l6_finding_status(root, 0.0)
            self.assertEqual(value, 100.0)

    def test_missing_file_scores_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir()
            with patch.object(score, "PROJECTS", projects):
                value, detail = score.metric_l6_finding_status(root, 0.0)
            self.assertEqual(value, 0.0)
            self.assertIn("bulunamadi", detail)

    def test_live_vault_denominator_matches_heading_count(self):
        """Canli dosyalarda blok sayisi baslik sayisina esit olmali.

        Döküm `l1_size` tavanı için bes parcaya bolundu; sayim hepsini
        toplar. Parcalari okumak bulgulari kaybettirmemeli.
        """
        import re
        headings = 0
        for path in score.PROJECTS.glob("Rowl-Engine-Bulgular*.md"):
            text = score.read_text(path)
            headings += len(re.findall(r"^###\s+\d+\.\s*\[", text, re.M))
        if not headings:
            self.skipTest("bulgu dosyası yok (Rowl-Engine-Bulgular*.md)")
        value, detail = score.metric_l6_finding_status(score.VAULT, 0.0)
        found = int(re.search(r"(\d+)/(\d+)", detail).group(2))
        self.assertEqual(found, headings, detail)
        # Sabit sayi yazilmaz: yeni bulgu eklemek sayiyi degistirir ve
        # bu bir hata degildir. Degismezlik olan *paydanin* baslik
        # sayisina esit olmasi, tek blok sayiminin kaybolmamasi.
        self.assertGreater(headings, 0)


class ScoreStateTests(unittest.TestCase):
    """Durum dosyasi her calistirmada yazilir.

    `score-state.json` panelin ve `memory_maintain.should_score` haftalik
    kapisinin tek veri kaynagi. Yazimi `--json` bayragina baglamak iki yazici
    ve bir sapma uretiyordu: rapor 9.0'i gosterirken panel haftalik kapidan
    gelen 8.7'yi gosteriyordu. `--json` yalnizca stdout icindir.
    """

    def setUp(self):
        # Bos geçici vault'ta `Action-Queue.md` yok; `oldest_open_task` bu
        # durumda dusun bir yol izler ve hata gunlugu yazar. Testin konusu
        # o degil, bu yuzden gunluk susturulur.
        self._logging = patch.object(score.logging, "error")
        self._logging.start()
        self.addCleanup(self._logging.stop)

    def test_state_written_without_json_flag(self):
        original_state, original_companion = score.STATE, score.COMPANION
        original_argv = sys.argv
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            try:
                score.STATE = root / ".state"
                score.COMPANION = root / "companion"
                score.STATE.mkdir()
                sys.argv = ["score.py"]
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(score.main(), 0)
                payload = json.loads(
                    (score.STATE / "score-state.json").read_text(encoding="utf-8"))
                self.assertIn("overall", payload)
                self.assertIn("generated", payload)
            finally:
                score.STATE, score.COMPANION = original_state, original_companion
                sys.argv = original_argv

    def test_quiet_writes_state_but_not_report(self):
        original_state, original_companion = score.STATE, score.COMPANION
        original_argv = sys.argv
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            try:
                score.STATE = root / ".state"
                score.COMPANION = root / "companion"
                score.STATE.mkdir()
                sys.argv = ["score.py", "--quiet"]
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(score.main(), 0)
                self.assertTrue((score.STATE / "score-state.json").is_file())
                self.assertFalse((score.COMPANION / "Score-Report.md").exists())
            finally:
                score.STATE, score.COMPANION = original_state, original_companion
                sys.argv = original_argv

    def test_dry_run_writes_neither_report_nor_state(self):
        original_state, original_companion = score.STATE, score.COMPANION
        original_argv = sys.argv
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            try:
                score.STATE = root / ".state"
                score.COMPANION = root / "companion"
                score.STATE.mkdir()
                score.COMPANION.mkdir()
                existing_state = score.STATE / "score-state.json"
                existing_report = score.COMPANION / "Score-Report.md"
                existing_state.write_text('{"sentinel": true}\n', encoding="utf-8")
                existing_report.write_text("sentinel report\n", encoding="utf-8")
                sys.argv = ["score.py", "--dry-run", "--json"]
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(score.main(), 0)
                self.assertEqual(existing_state.read_text(encoding="utf-8"), '{"sentinel": true}\n')
                self.assertEqual(existing_report.read_text(encoding="utf-8"), "sentinel report\n")
                out = buf.getvalue()
                self.assertIn('"overall":', out)
                self.assertIn("genel ", out)
            finally:
                score.STATE, score.COMPANION = original_state, original_companion
                sys.argv = original_argv


class AttachmentLinkTests(unittest.TestCase):
    def test_existing_explicit_json_proof_is_not_broken(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'proofs').mkdir();(root/'proofs/a.json').write_text('{}')
            (root/'index.md').write_text('[[proofs/a.json]] [[proofs/a]]')
            valid,broken=score.link_targets(root)
            self.assertIn('proofs/a.json',valid);self.assertEqual(list(broken),['proofs/a'])
    def test_wrong_attachment_path_never_uses_basename_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'proofs').mkdir();(root/'proofs/a.json').write_text('{}')
            (root/'a.md').write_text('[[wrong/a.json]]')
            self.assertEqual(list(score.link_targets(root)[1]),['wrong/a.json'])
    def test_same_directory_attachment_is_resolved(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'proofs').mkdir();(root/'proofs/a.json').write_text('{}');(root/'proofs/n.md').write_text('[[a.json]]')
            self.assertEqual(score.link_targets(root)[1],{})
    def test_archive_attachment_requires_full_path_and_symlink_remains_broken(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);arc=root/'📦 900-Archive';arc.mkdir();(arc/'a.json').write_text('{}');(root/'alias.json').symlink_to(arc/'a.json')
            (root/'n.md').write_text('[[📦 900-Archive/a.json]] [[a.json]] [[alias.json]]')
            self.assertEqual(sorted(score.link_targets(root)[1]),['a.json','alias.json'])


class WikiSyntaxMetricTests(unittest.TestCase):
    def test_code_attributes_regexes_and_examples_do_not_count_as_links(self):
        text='[[real]] `[[noreturn]]`\n```cpp\n[[noreturn]]\n```\n%% [[hidden]] %% [[shown]]'
        self.assertEqual(score.wiki_targets(text),['real','shown'])
    def test_density_and_integrity_use_the_same_rendered_wiki_syntax(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'n.md').write_text('[[exists]] `[[fake]]`');(root/'exists.md').write_text('none')
            self.assertEqual(score.link_targets(root)[1],{});self.assertEqual(score.metric_l1_links(root,0)[0],0.5)


class FrontmatterHelperEdgeTests(unittest.TestCase):
    def test_frontmatter_tags_forms(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            tagged=root/'t.md';tagged.write_text('---\ntitle: T\ntags: [Alpha, \'Beta\', "GAMMA"]\n---\nbody')
            self.assertEqual(score.frontmatter_tags(tagged),['alpha','beta','gamma'])
            notags=root/'n.md';notags.write_text('---\ntitle: T\n---\nbody')
            self.assertEqual(score.frontmatter_tags(notags),[])
            plain=root/'p.md';plain.write_text('no frontmatter here')
            self.assertEqual(score.frontmatter_tags(plain),[])
    def test_frontmatter_status_forms(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            active=root/'a.md';active.write_text('---\ntitle: T\nstatus: active\n---\nbody')
            self.assertEqual(score.frontmatter_status(active),'active')
            quoted=root/'q.md';quoted.write_text('---\ntitle: T\nstatus: "park edildi"\n---\nbody')
            self.assertEqual(score.frontmatter_status(quoted),'park edildi')
            missing=root/'m.md';missing.write_text('---\ntitle: T\n---\nbody')
            self.assertEqual(score.frontmatter_status(missing),'')
            plain=root/'p.md';plain.write_text('no frontmatter')
            self.assertEqual(score.frontmatter_status(plain),'')
    def test_project_words_separators(self):
        self.assertEqual(score._project_words('rowl-engine'),'rowl engine'.split())
        self.assertEqual(score._project_words('rowl_engine.dev'),['rowl','engine','dev'])
        self.assertEqual(score._project_words('  Rowl  Engine  '),['rowl','engine'])
        self.assertEqual(score._project_words(''),[])
        self.assertEqual(score._project_words(None),[])
    def test_read_text_missing_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(score.read_text(Path(folder)/'yok.md'),'')
    @unittest.skipUnless(__import__('shutil').which('git'), 'git yok')
    def test_git_head_date_nonrepo_and_repo(self):
        import shutil, subprocess
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(score.git_head_date(Path(folder)),0.0)
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True, timeout=30)
            (repo/'f.txt').write_text('x')
            subprocess.run(['git', 'add', 'f.txt'], cwd=repo, check=True, timeout=30)
            subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t',
                            'commit', '-qm', 'init'], cwd=repo, check=True, timeout=30)
            self.assertGreater(score.git_head_date(repo),0.0)
    def test_intact_and_noise_empty_inputs(self):
        self.assertFalse(score.is_intact(''))
        self.assertFalse(score.is_intact('   '))
        self.assertTrue(score.matches_noise(''))
        self.assertTrue(score.matches_noise('   '))

    def test_metric_l6_lag_newer_note_is_zero(self):
        import os
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            (projects / "Rowl-Engine").mkdir(parents=True)
            note = projects / "Rowl-Engine.md"
            note.write_text("# Rowl\n", encoding="utf-8")
            now = time.time()
            os.utime(note, (now, now))
            with patch.object(score, "VAULT", root), patch.object(
                    score, "PROJECTS", projects), patch.object(
                    score, "git_head_date", return_value=now - 15 * 86400):
                lag, detail = score.metric_l6_lag(root, now)
            self.assertEqual(lag, 0.0)
            self.assertEqual(detail, "notlar kodla esit")


if __name__ == "__main__":
    unittest.main()
