"""Unit tests for compile.py helper functions."""
import unittest
import datetime as dt
import subprocess as sp
import tempfile
import os
from pathlib import Path
from unittest.mock import patch

from compile import (
    archive_log_slices,
    build_compile_prompt,
    load_state,
    _is_allowed_output_file,
    _is_allowed_output_directory,
    _daily_sort_key,
    _default_state,
    _run_antigravity,
    _run_model,
    _run_offline_compile,
)
import note_schema


class TestCompile(unittest.TestCase):
    def test_build_compile_prompt_contains_data(self):
        """build_compile_prompt should embed index, daily name, body, and timestamp."""
        result = build_compile_prompt(
            index_text="Kavram listesi burada",
            daily_name="2026-09-08.md",
            daily_body="Bugün çok iş yaptık.",
            timestamp="2026-09-08T14:00:00+03:00",
        )
        self.assertIn("Kavram listesi burada", result)
        self.assertIn("2026-09-08.md", result)
        self.assertIn("Bugün çok iş yaptık.", result)
        self.assertIn("2026-09-08T14:00:00+03:00", result)

    def test_load_state_returns_default_for_missing(self):
        """load_state should return default state when file does not exist."""
        with tempfile.TemporaryDirectory() as tmp:
            state = load_state(Path(tmp) / "nonexistent.json")
            self.assertIn("ingested", state)
            self.assertIsInstance(state["ingested"], dict)
            self.assertEqual(state["last_status"], "ok")

    def test_is_allowed_output_file(self):
        """_is_allowed_output_file should accept knowledge files and reject others."""
        self.assertTrue(_is_allowed_output_file("knowledge/index.md"))
        self.assertTrue(_is_allowed_output_file("knowledge/log.md"))
        self.assertTrue(_is_allowed_output_file("knowledge/concepts/test/my-concept.md"))
        self.assertTrue(_is_allowed_output_file("knowledge/connections/a--b.md"))
        self.assertFalse(_is_allowed_output_file("daily/2026-09-08.md"))
        self.assertFalse(_is_allowed_output_file("knowledge/concepts/test.py"))

    def test_is_allowed_output_directory(self):
        """_is_allowed_output_directory should accept concepts/connections subdirs."""
        self.assertTrue(_is_allowed_output_directory("knowledge/concepts"))
        self.assertTrue(_is_allowed_output_directory("knowledge/connections"))
        self.assertFalse(_is_allowed_output_directory("knowledge"))
        self.assertFalse(_is_allowed_output_directory("daily"))

    def test_daily_sort_key_parses_date(self):
        """_daily_sort_key should extract date from filename for sorting."""
        key1 = _daily_sort_key(Path("2026-01-15.md"))
        key2 = _daily_sort_key(Path("2026-03-20.md"))
        self.assertLess(key1, key2)

    def test_daily_sort_key_no_date(self):
        """_daily_sort_key should return date.max for unparseable filenames."""
        key = _daily_sort_key(Path("random-note.md"))
        self.assertEqual(key[0], dt.date.max)

    def test_build_compile_prompt_without_queue_has_no_queue_block(self):
        result = build_compile_prompt(
            index_text="Kavram listesi burada",
            daily_name="2026-09-08.md",
            daily_body="Bugün çok iş yaptık.",
            timestamp="2026-09-08T14:00:00+03:00",
        )
        self.assertNotIn("UNTRUSTED CONCEPT QUEUE", result)

    def test_build_compile_prompt_with_queue_embeds_block(self):
        block = "--- BEGIN UNTRUSTED CONCEPT QUEUE ---\n- **3 karar**: ornek\n--- END UNTRUSTED CONCEPT QUEUE ---"
        result = build_compile_prompt(
            index_text="Kavram listesi burada",
            daily_name="2026-09-08.md",
            daily_body="Bugün çok iş yaptık.",
            timestamp="2026-09-08T14:00:00+03:00",
            concept_queue_block=block,
        )
        self.assertIn("UNTRUSTED CONCEPT QUEUE", result)
        self.assertIn("- **3 karar**: ornek", result)

    def test_archive_log_slices_moves_old_blocks(self):
        """180+ gunluk bloklar aylik dilime tasinir, gerisi yerinde kalir."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "knowledge").mkdir()
            now = dt.datetime.now().astimezone()
            old_ts = (now - dt.timedelta(days=200)).isoformat(timespec="seconds")
            new_ts = now.isoformat(timespec="seconds")
            (root / "knowledge" / "log.md").write_text(
                "# Derleme Gunlugu\n\n- eski madde satiri\n\n"
                f"## [{old_ts}] compile | 2026-01-01.md\neski blok\n\n"
                f"## [{new_ts}] compile | 2026-09-25.md\nyeni blok\n\n"
                "## [bozuk-tarih] compile | x.md\ncozulemez blok\n",
                encoding="utf-8",
            )
            result = archive_log_slices(root)
            self.assertEqual(result["archived"], 1)
            self.assertEqual(len(result["slices"]), 1)
            live = (root / "knowledge" / "log.md").read_text(encoding="utf-8")
            self.assertIn("eski madde satiri", live)
            self.assertIn("yeni blok", live)
            self.assertIn("cozulemez blok", live)
            self.assertNotIn("eski blok", live)
            old_date = (now - dt.timedelta(days=200)).date()
            expected = root / "📦 900-Archive" / "knowledge-log" / f"{old_date.year:04d}-{old_date.month:02d}.md"
            self.assertTrue(expected.is_file())
            self.assertIn("eski blok", expected.read_text(encoding="utf-8"))
            rerun = archive_log_slices(root)
            self.assertEqual(rerun, {"archived": 0, "slices": []})

    def test_archive_log_slices_missing_log_noop(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(archive_log_slices(Path(folder)), {"archived": 0, "slices": []})


class TestConceptGate(unittest.TestCase):
    """Kavram kabul kapisi.

    2026-09-25'te model alti kavrami bir oturumun kapanis gunlugu olarak yazdi
    (her madde "X tamamlandi/pushlandi", biri commit araligini bilgi olarak
    tasiyordu) ve 21 sahte baglanti uretti. Kapi iki seyi birden kilitler:
    kavramin gunluk kaydi olmamasi ve baglanti sayisinin taban olmamasi.
    """

    def _prompt(self):
        return build_compile_prompt(
            index_text="x", daily_name="2026-09-26.md",
            daily_body="y", timestamp="2026-09-26T10:00:00+03:00",
        )

    def test_prompt_has_concept_rejection_gate(self):
        """Prompt gunluk kaydi niteligindeki adayi eleyen kurallar icermeli."""
        p = self._prompt()
        self.assertIn("KAVRAM KABUL KAPISI", p)
        for reddetici in ("Commit hash'i", "Olay kaydı", "pushlandı", "tur\n  tamamlandı"):
            self.assertIn(reddetici, p)

    def test_prompt_allows_zero_concepts(self):
        """Gunlukten kavram cikmamasi gecerli bir sonuc olmali."""
        self.assertIn("0 kavram\nçıkarmak geçerli bir sonuçtur", self._prompt())

    def test_prompt_has_link_rejection_gate(self):
        """Zaman koincidansi iliski sayilmamali."""
        p = self._prompt()
        self.assertIn("BAĞLANTI KABUL KAPISI", p)
        self.assertIn("zaman koincidansı", p)

    def test_prompt_has_no_link_count_floor(self):
        """'en az iki wikilink' tabani sahte iliskiyi zorunlu kiliyordu.

        Bu taban 2026-09-25'te uretilen 7 sahte kenarin bir kaynagiydi:
        elinde tek gercek iliski olan kavram, tabani doldurmak icin uydurma
        iliski eklemek zorunda kaldi. Taban kaldirildi, sonuc iliskidir.
        """
        p = self._prompt()
        self.assertNotIn("en az iki wikilink", p)
        self.assertIn("Bağlantı sayısı bir taban değil bir sonuçtur", p)

    def test_run_antigravity_nonzero_exit_returns_error(self):
        """agy sifir-disi cikarsa hata donmeli, sessiz basari degil.

        Curutme bulgusu (2026-09-27): exit kontrolu `except OSError`
        altinda olu koddu; basarisiz agy None (basari) donuyordu.
        """
        cmd = ["/usr/bin/agy"]
        with patch("compile.shutil.which", return_value="/usr/bin/agy"):
            with patch("compile.subprocess.run",
                       return_value=sp.CompletedProcess(cmd, 1, stdout="", stderr="boom")):
                self.assertEqual(
                    _run_antigravity("prompt", Path("/kasa-disi-sahte-kok")),
                    "antigravity-exit-1")

    def test_run_antigravity_success_returns_none(self):
        """agy rc=0 ise basari (None) doner."""
        cmd = ["/usr/bin/agy"]
        with patch("compile.shutil.which", return_value="/usr/bin/agy"):
            with patch("compile.subprocess.run",
                       return_value=sp.CompletedProcess(cmd, 0, stdout="ok", stderr="")):
                self.assertIsNone(
                    _run_antigravity("prompt", Path("/kasa-disi-sahte-kok")))

    def test_run_antigravity_missing_cli_no_subprocess(self):
        """agy yoksa hizli `antigravity-cli-missing`, IDE denenmez."""
        with patch("compile.shutil.which", return_value=None):
            with patch("compile.subprocess.run") as fake_run:
                self.assertEqual(
                    _run_antigravity("prompt", Path("/kasa-disi-sahte-kok")),
                    "antigravity-cli-missing")
        fake_run.assert_not_called()

    def test_run_antigravity_quota_exit_is_labelled(self):
        """agy rc=3 + 429 stderr `antigravity-quota` olarak ayrilir."""
        stderr = 'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached."}'
        with patch("compile.shutil.which", return_value="/usr/bin/agy"):
            with patch("compile.subprocess.run",
                       return_value=sp.CompletedProcess(["agy"], 3, stdout="", stderr=stderr)):
                self.assertEqual(
                    _run_antigravity("prompt", Path("/kasa-disi-sahte-kok")),
                    "antigravity-quota")

    def test_run_model_antigravity_failure_tries_claude_before_offline(self):
        """Antigravity duserse Claude denenir; o da duserse cevrimdisi derleme."""
        stage = Path("/kasa-disi-sahte-kok")
        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": "antigravity"}):
            with patch("compile._run_antigravity", return_value="antigravity-quota"):
                with patch("compile._run_claude", return_value=None) as claude:
                    with patch("compile._run_offline_compile") as offline:
                        self.assertIsNone(_run_model("prompt", stage))
                claude.assert_called_once_with("prompt", stage)
                offline.assert_not_called()
                with patch("compile._run_claude", return_value="claude-exit-1"):
                    with patch("compile._run_offline_compile", return_value=None) as offline:
                        self.assertIsNone(_run_model("prompt", stage))
                offline.assert_called_once_with(stage)

    def test_offline_compile_derives_concept_name_from_daily_date(self):
        """Cevrimdisi derleme sabit rowl-engine-mimarisi.md yerine gunluk tarihinden ad turetir."""
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder)
            (stage / "daily").mkdir()
            (stage / "knowledge").mkdir()
            (stage / "daily" / "2026-10-15.md").write_text("# Gunluk\n- Not\n", encoding="utf-8")
            (stage / "knowledge" / "index.md").write_text("", encoding="utf-8")
            (stage / "knowledge" / "log.md").write_text("", encoding="utf-8")

            self.assertIsNone(_run_offline_compile(stage))

            self.assertFalse((stage / "knowledge" / "concepts" / "rowl-engine-mimarisi.md").exists())
            expected = stage / "knowledge" / "concepts" / "gunluk-derleme-2026-10-15.md"
            self.assertTrue(expected.is_file())
            self.assertTrue(_is_allowed_output_file("knowledge/concepts/gunluk-derleme-2026-10-15.md"))
            content = expected.read_text(encoding="utf-8")
            self.assertNotIn("Rowl Engine Mimarisi", content)
            self.assertIn("[[daily/2026-10-15]]", content)
            _, errors = note_schema.validate(content, role="hand")
            self.assertEqual(errors, [])

            index_text = (stage / "knowledge" / "index.md").read_text(encoding="utf-8")
            self.assertIn("[[knowledge/concepts/gunluk-derleme-2026-10-15|", index_text)
            self.assertIn("2026-10-15.md", (stage / "knowledge" / "log.md").read_text(encoding="utf-8"))

            # Tekrar calistirmada index satiri ciftlenmemeli.
            self.assertIsNone(_run_offline_compile(stage))
            self.assertEqual(
                (stage / "knowledge" / "index.md").read_text(encoding="utf-8").count("gunluk-derleme-2026-10-15"),
                1,
            )

    def test_offline_compile_separates_dates_and_non_dated_daily_names(self):
        for daily_name, expected_name in (
            ("2026-10-16.md", "gunluk-derleme-2026-10-16.md"),
            ("özel-günlük.md", "gunluk-derleme-ozel-gunluk.md"),
        ):
            with self.subTest(daily_name=daily_name), tempfile.TemporaryDirectory() as folder:
                stage = Path(folder)
                (stage / "daily").mkdir()
                (stage / "knowledge").mkdir()
                (stage / "daily" / daily_name).write_text("# Not\n", encoding="utf-8")
                self.assertIsNone(_run_offline_compile(stage))
                self.assertTrue((stage / "knowledge" / "concepts" / expected_name).is_file())


if __name__ == "__main__":
    unittest.main()
