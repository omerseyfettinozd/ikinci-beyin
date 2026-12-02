import unittest
import datetime as dt
import json
import tempfile
import os
import time
from pathlib import Path
from unittest.mock import patch
from flush import (
    _repair_invalid_json_escapes, write_health, load_hook_input,
    strip_tag_noise, validate_summary, format_turns,
    _sweep_stale_hook_inputs, _run_offline_summary, _run_model,
    _run_claude, _run_antigravity,
    _summarize_transcript, _append_daily, _write_flush_state,
    _clean_sentence_boundary, _message_parts, _text_from_content,
    read_transcript, _effective_hour, _event_now,
    _session_lock_path, _session_state_path, _load_json_object,
    build_flush_prompt,
)
from _sentence import (
    sentence_cut as _sentence_cut,
    balanced_prefix_length as _balanced_prefix_length,
    MIN_SENTENCE_CHARS,
)

class TestFlush(unittest.TestCase):
    def test_repair_invalid_json_escapes(self):
        raw = r'{"key": "value\n\u12"}'
        repaired = _repair_invalid_json_escapes(raw)
        self.assertIn(r'\\u12', repaired)

    def test_write_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            write_health(state_dir, "test error", warning=True)
            health_path = state_dir / "health.json"
            self.assertTrue(health_path.exists())
            data = json.loads(health_path.read_text(encoding="utf-8"))
            self.assertEqual(data["error"], "test error")
            self.assertIn("test error", data["warnings"])

    def test_load_hook_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            hook_file = Path(tmp) / "hookin-1.json"
            hook_file.write_text('{"type": "USER_INPUT"}', encoding="utf-8")
            data = load_hook_input(hook_file)
            self.assertEqual(data["type"], "USER_INPUT")

    def test_strip_tag_noise_removes_tags(self):
        """strip_tag_noise should remove agent XML tags and redact tokens."""
        text = "Hello <USER_REQUEST>World</USER_REQUEST> ghp_AAAABBBBCCCCDDDDEEEEFFFFGGGG end"
        result = strip_tag_noise(text)
        self.assertNotIn("<USER_REQUEST>", result)
        self.assertNotIn("</USER_REQUEST>", result)
        self.assertIn("[REDACTED_TOKEN]", result)
        self.assertIn("Hello", result)
        self.assertIn("end", result)

    def test_strip_tag_noise_empty_and_non_string(self):
        """strip_tag_noise should handle empty strings and non-string inputs gracefully."""
        self.assertEqual(strip_tag_noise(""), "")
        self.assertEqual(strip_tag_noise(None), "")
        self.assertEqual(strip_tag_noise(123), "")

    def test_validate_summary_valid(self):
        """validate_summary should accept properly structured five-section summary."""
        valid = (
            "## Bağlam\nBir bağlam.\n\n"
            "## Önemli Konuşmalar\nKonuşma.\n\n"
            "## Alınan Kararlar\n- Karar 1\n\n"
            "## Öğrenilenler\nÖğrenilen.\n\n"
            "## Yapılacaklar\n- [ ] Görev 1\n"
        )
        self.assertTrue(validate_summary(valid))

    def test_validate_summary_invalid(self):
        """validate_summary should reject summaries with wrong section headings."""
        invalid = "## Bağlam\nBir bağlam.\n\n## Rastgele\nYanlış.\n"
        self.assertFalse(validate_summary(invalid))

    def test_format_turns_basic(self):
        """format_turns should render turns with proper labels."""
        turns = [("user", "Merhaba"), ("assistant", "Selam")]
        rendered, count = format_turns(turns)
        self.assertEqual(count, 2)
        self.assertIn("**User:** Merhaba", rendered)
        self.assertIn("**Assistant:** Selam", rendered)

    def test_format_turns_respects_max(self):
        """format_turns should limit to max_turns."""
        turns = [("user", f"Mesaj {i}") for i in range(100)]
        rendered, count = format_turns(turns, max_turns=5)
        self.assertLessEqual(count, 5)

    def test_sweep_removes_stale_lock_and_antigravity_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            now = time.time()
            old = now - 7200
            fresh = now - 60
            current = state / "hookin-current.json"
            current.write_text("{}", encoding="utf-8")
            stale_hook = state / "hookin-old.json"
            stale_hook.write_text("{}", encoding="utf-8")
            os.utime(stale_hook, (old, old))
            stale_lock = state / "flush-old.lock"
            stale_lock.write_bytes(b"")
            os.utime(stale_lock, (old, old))
            stale_start = state / "antigravity-start-old.json"
            stale_start.write_text("{}", encoding="utf-8")
            os.utime(stale_start, (old, old))
            start_lock = state / "antigravity-start-old.json.lock"
            start_lock.write_bytes(b"")
            os.utime(start_lock, (old, old))
            stale_turn = state / "antigravity-turn-old.jsonl"
            stale_turn.write_text("{}\n", encoding="utf-8")
            os.utime(stale_turn, (old, old))
            fresh_lock = state / "flush-fresh.lock"
            fresh_lock.write_bytes(b"")
            os.utime(fresh_lock, (fresh, fresh))
            held_lock = state / "flush-held.lock"
            held_lock.write_bytes(b"")
            os.utime(held_lock, (old, old))
            sibling_lock = state / "flush-sib.lock"
            sibling_json = state / "flush-sib.json"
            sibling_lock.write_text("x", encoding="utf-8")
            sibling_json.write_text("{}", encoding="utf-8")
            os.utime(sibling_lock, (old, old))
            os.utime(sibling_json, (fresh, fresh))
            os.utime(current, (old, old))
            import _portalock
            with held_lock.open("a+b") as lock_handle, _portalock.exclusive(lock_handle):
                _sweep_stale_hook_inputs(state, current, now)
            self.assertTrue(current.exists())
            self.assertFalse(stale_hook.exists())
            self.assertFalse(stale_lock.exists())
            self.assertFalse(stale_start.exists())
            self.assertTrue(start_lock.exists(), ".json.lock dosyasi antigravity-start-*.json ile silinmemeli")
            self.assertFalse(stale_turn.exists())
            self.assertTrue(fresh_lock.exists())
            self.assertTrue(held_lock.exists(), "tutulan flush-*.lock silinmemeli")
            self.assertTrue(sibling_lock.exists())

    def test_sweep_removes_stale_exported_transcripts(self):
        """opencode koprusu JSONL transkript birakir; sahiplik flush.py'de.

        Kopru transkripti session-end.sh'e yol olarak gecer ve betik
        flush'i nohup ile arkaya attigi icin betik bitince dosya
        HENUZ okunmus olmayabilir. Bu yuzden kopru silmez; bayat
        temizligi burada yapilir.
        """
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            now = time.time()
            old = now - 7200
            fresh = now - 30
            current = state / "hookin-current.json"
            current.write_text("{}", encoding="utf-8")
            transcripts = state / "transcripts"
            transcripts.mkdir()
            stale = transcripts / "ses_old.jsonl"
            stale.write_text("{}\n", encoding="utf-8")
            os.utime(stale, (old, old))
            recent = transcripts / "ses_recent.jsonl"
            recent.write_text("{}\n", encoding="utf-8")
            os.utime(recent, (fresh, fresh))
            _sweep_stale_hook_inputs(state, current, now)
            self.assertFalse(stale.exists(), "bayat transkript temizlenmeli")
            self.assertTrue(recent.exists(), "taze transkript silinmemeli")

    def test_token_redaction_new_patterns(self):
        cases = [
            ("key github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234 end", "[REDACTED_TOKEN]"),
            ("key sk-ant-abcdefghij1234 end", "[REDACTED_TOKEN]"),
            ("key AKIAIOSFODNN7EXAMPLE end", "[REDACTED_TOKEN]"),
            ("hook https://discord.com/api/webhooks/123456/abcdef-_XYZ end", "[REDACTED_WEBHOOK]"),
            ("hook https://hooks.slack.com/services/T000/B000/XXXX end", "[REDACTED_WEBHOOK]"),
            ("pem -----BEGIN RSA PRIVATE KEY----- end", "[REDACTED_PRIVATE_KEY]"),
        ]
        for raw, marker in cases:
            with self.subTest(raw=raw):
                self.assertIn(marker, strip_tag_noise(raw))
        negatives = [
            "https://example.com/docs/sk-ant-guide",
            "https://github.com/user/repo",
            "AKIA kelimesi gecen duz cumle",
        ]
        for raw in negatives:
            with self.subTest(raw=raw):
                self.assertEqual(strip_tag_noise(raw), raw)

    def test_offline_summary_inflected_decision_keywords(self):
        """Cekimli karar halleri ve yeni kokler (-10 penceresi dahil) yakalanmali."""
        lines = [
            "**Assistant:** Proje kurulumu tamamlandi, eski gorevi bitir ve hatalari cozduk.",
            "**Assistant:** Eski tasarimdan vazgectik, yayini iptal ettik, yedekleme eklendi ve rapor duzeltildi.",
        ]
        lines += [f"**Assistant:** Not satiri numara {i} calisma devam ediyor." for i in range(8)]
        summary = _run_offline_summary("\n".join(lines))
        decisions = summary.split("## Alınan Kararlar")[1].split("## Öğrenilenler")[0]
        self.assertIn("Yok.", decisions)
        self.assertNotIn("tamamlandi", decisions)
        self.assertIn("Ajan önerisi/iddiası", summary)

    def test_offline_summary_user_quotes_untruncated(self):
        """150 karakterden uzun kullanici cumlesi 500 sinirla tam gorunmeli."""
        long_sentence = "**User:** " + "Bu cok uzun bir kullanici cumlesidir ve yuz elli karakteri rahatlikla asar, " * 4
        summary = _run_offline_summary(long_sentence + "\n**Assistant:** Kisa not.")
        important = summary.split("## Önemli Konuşmalar")[1].split("## Alınan Kararlar")[0]
        self.assertNotIn("Yok.", important)
        self.assertIn("yuz elli karakteri", important)
        self.assertGreater(len(important), 300)

    def test_run_model_provenance_offline(self):
        """Model hatasinda ucuncu deger offline olmali, ozet dolu olmali."""
        with patch("flush._run_claude", return_value=(None, "claude-cli-missing")):
            summary, error, provenance, model_error = _run_model(
                "**User:** Merhaba\n**Assistant:** Selam", Path("/tmp"))
            self.assertEqual(provenance, "offline")
            self.assertIsNone(error)
            self.assertTrue(summary)

    def test_run_model_reports_why_it_fell_back(self):
        """Cevrimdisi yedeye dusme sebebi kaybolmamali.

        Canli olcumde Claude CLI OAuth oturumu dolmus (`loggedIn: false`);
        yalniz "cevrimdisi yedek" yazisi tanilanabilir degildi.
        """
        with patch("flush._run_claude", return_value=(None, "claude-exit-1")):
            _summary, _err, provenance, model_error = _run_model(
                "prompt", Path("/tmp"))
            self.assertEqual(provenance, "offline")
            self.assertIn("claude-exit-1", model_error)

    def test_model_failure_reason_reaches_health_warnings(self):
        with patch("flush._run_claude", return_value=(None, "claude-exit-1")):
            _summary, _error, warnings, provenance = _summarize_transcript(
                "**User:** selam\n**Assistant:** merhaba", Path("/tmp"))
        self.assertEqual(provenance, "offline")
        joined = " ".join(warnings)
        self.assertIn("model-path-fallback", joined)
        self.assertIn("claude-exit-1", joined)

    def test_model_path_success_records_no_fallback_reason(self):
        with patch("flush._run_claude", return_value=("FLUSH_BOS", None)):
            _summary, _error, warnings, _provenance = _summarize_transcript(
                "**User:** selam\n**Assistant:** merhaba", Path("/tmp"))
        self.assertFalse(any("model-path-fallback" in w for w in warnings))

    def test_run_model_provenance_model(self):
        """Basarili model yolunda ucuncu deger model adi olmali."""
        with patch("flush._run_claude", return_value=("## Ozet", None)):
            summary, error, provenance, model_error = _run_model("prompt", Path("/tmp"))
            self.assertEqual((summary, error, provenance), ("## Ozet", None, "claude"))

    def test_run_model_empty_antigravity_output_falls_back_offline(self):
        """Antigravity IDE ikilisi rc=0 + bos stdout donerse yedege dusulur.

        Canli olcum (2026-09-27): `/usr/bin/antigravity -p ...` bayraklari
        yutup IDE'yi boot ediyor, stdout bos kaliyor; 57/57 antigravity flush
        `summary-empty` ile dusuyordu. Bos donus artik basari sayilmiyor.
        """
        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": "antigravity"}):
            with patch("flush._run_antigravity", return_value=("", None)):
                with patch("flush._run_claude", return_value=(None, "claude-cli-missing")):
                    summary, error, provenance, model_error = _run_model(
                        "**User:** selam\n**Assistant:** merhaba", Path("/tmp"))
        self.assertEqual(provenance, "offline")
        self.assertIsNone(error)
        self.assertTrue(summary)
        self.assertIn("antigravity-empty-output", model_error)
        self.assertIn("claude-cli-missing", model_error)

    def test_run_model_antigravity_failure_falls_back_to_claude(self):
        """Antigravity kotasi doldugunda cevrimdisi yedekten once Claude denenir.

        Canli olcum (2026-10-31): agy 429 RESOURCE_EXHAUSTED ile rc=3;
        7 gunde 211 flush'in 140'i offline ozetle yaziliyordu.
        """
        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": "antigravity"}):
            with patch("flush._run_antigravity", return_value=(None, "antigravity-quota")):
                with patch("flush._run_claude", return_value=("## Ozet", None)) as claude:
                    summary, error, provenance, model_error = _run_model("prompt", Path("/tmp"))
        claude.assert_called_once()
        self.assertEqual((summary, error, provenance), ("## Ozet", None, "claude"))
        self.assertEqual(model_error, "antigravity:antigravity-quota")

    def test_run_model_antigravity_success_skips_claude(self):
        """Antigravity basariliysa Claude cagrilmaz."""
        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": "antigravity"}):
            with patch("flush._run_antigravity", return_value=("## Ozet", None)):
                with patch("flush._run_claude") as claude:
                    summary, _error, provenance, model_error = _run_model("prompt", Path("/tmp"))
        claude.assert_not_called()
        self.assertEqual((summary, provenance, model_error), ("## Ozet", "antigravity", ""))

    def test_run_antigravity_quota_exit_is_labelled(self):
        """agy rc=3 + 429 stderr `antigravity-quota` olarak ayrilir."""
        import subprocess as sp
        stderr = 'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached."}'
        with patch("flush.shutil.which", return_value="/usr/bin/agy"):
            with patch("flush.subprocess.run",
                       return_value=sp.CompletedProcess(["agy"], 3, stdout="", stderr=stderr)):
                text, err = _run_antigravity("prompt", Path("/kasa-disi-sahte-kok"))
        self.assertIsNone(text)
        self.assertEqual(err, "antigravity-quota")

    def test_run_model_blank_claude_output_falls_back_offline(self):
        """Claude yalniz bosluk dondururse de yedege dusulur."""
        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": ""}):
            with patch("flush._run_claude", return_value=("   \n  ", None)):
                summary, error, provenance, model_error = _run_model(
                    "**User:** selam\n**Assistant:** merhaba", Path("/tmp"))
        self.assertEqual(provenance, "offline")
        self.assertIsNone(error)
        self.assertTrue(summary)
        self.assertIn("claude-empty-output", model_error)

    def test_summarize_empty_model_output_appends_offline(self):
        """`summary-empty` regresyon testi: bos model ciktisi fail degil,
        gunluge yazilabilir cevrimdisi ozet uretir."""
        from flush import normalize_summary
        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": "antigravity"}):
            with patch("flush._run_antigravity", return_value=("", None)):
                with patch("flush._run_claude", return_value=("", None)):
                    summary, error, warnings, provenance = _summarize_transcript(
                        "**User:** selam\n**Assistant:** merhaba", Path("/tmp"))
        self.assertIsNone(error)
        self.assertEqual(provenance, "offline")
        self.assertTrue(summary)
        normalized, _ = normalize_summary(summary)
        self.assertIsNotNone(normalized)
        self.assertIn("empty-output", " ".join(warnings))

    def test_run_claude_falls_back_to_default_model(self):
        """haiku takma adi erisimsizse bayraksiz ikinci deneme yapilir."""
        import subprocess as sp
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if "--model" in cmd:
                # Gercek davranis: model hatasi stdout'a duser, stderr bostur.
                return sp.CompletedProcess(
                    cmd, 1, stdout="There's an issue with the selected model (claude-haiku-4-5)",
                    stderr="")
            return sp.CompletedProcess(cmd, 0, stdout="  ozet metni  ", stderr="")

        with patch("flush.shutil.which", return_value="/usr/bin/claude"):
            with patch("flush.subprocess.run", side_effect=fake_run):
                text, err = _run_claude("prompt", Path("/kasa-disi-sahte-kok"))
        self.assertEqual(text, "ozet metni")
        self.assertIsNone(err)
        self.assertEqual(len(calls), 2)
        self.assertIn("--model", calls[0])
        self.assertNotIn("--model", calls[1])

    def test_run_claude_no_fallback_on_other_errors(self):
        """Model-disi hata ikinci denemeye girmez, cikis kodu korunur."""
        import subprocess as sp
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return sp.CompletedProcess(cmd, 2, stdout="", stderr="usage error")

        with patch("flush.shutil.which", return_value="/usr/bin/claude"):
            with patch("flush.subprocess.run", side_effect=fake_run):
                text, err = _run_claude("prompt", Path("/kasa-disi-sahte-kok"))
        self.assertIsNone(text)
        self.assertEqual(err, "claude-exit-2")
        self.assertEqual(len(calls), 1)

    def test_run_antigravity_prefers_agy_cli(self):
        """Iki ad da varsa headless `agy` kullanilir, IDE ikilisi degil."""
        import subprocess as sp

        def fake_which(name):
            return {"agy": "/usr/bin/agy",
                    "antigravity": "/usr/bin/antigravity"}.get(name)

        def fake_run(cmd, **kwargs):
            self.assertEqual(cmd[0], "/usr/bin/agy")
            return sp.CompletedProcess(cmd, 0, stdout="ozet", stderr="")

        with patch("flush.shutil.which", side_effect=fake_which):
            with patch("flush.subprocess.run", side_effect=fake_run):
                text, err = _run_antigravity("prompt", Path("/kasa-disi-sahte-kok"))
        self.assertEqual(text, "ozet")
        self.assertIsNone(err)

    def test_run_antigravity_skips_ide_binary(self):
        """`agy` yoksa `antigravity` IDE ikilisi baslatilmaz.

        Canli olcum (2026-09-27): ikili -p'yi yutup boot oluyor, bos
        donuyor veya asiliyor. Hizli `antigravity-cli-missing` donulur,
        subprocess'e hic girilmez. compile.py ile ayni sozlesme.
        """
        def fake_which(name):
            return "/usr/bin/antigravity" if name == "antigravity" else None

        with patch("flush.shutil.which", side_effect=fake_which):
            with patch("flush.subprocess.run") as fake_run:
                text, err = _run_antigravity("prompt", Path("/kasa-disi-sahte-kok"))
        self.assertIsNone(text)
        self.assertEqual(err, "antigravity-cli-missing")
        fake_run.assert_not_called()

    def test_run_model_antigravity_missing_cli_falls_back_fast(self):
        """Uctan uca: agy yoksa yedege dusulur, IDE boot denenmez."""
        def fake_which(name):
            return "/usr/bin/antigravity" if name == "antigravity" else None

        with patch.dict(os.environ, {"BEYIN_MODEL_RUNNER": "antigravity"}):
            with patch("flush.shutil.which", side_effect=fake_which):
                with patch("flush.subprocess.run") as fake_run:
                    summary, error, provenance, model_error = _run_model(
                        "**User:** selam\n**Assistant:** merhaba", Path("/tmp"))
        self.assertEqual(provenance, "offline")
        self.assertIsNone(error)
        self.assertTrue(summary)
        self.assertIn("antigravity-cli-missing", model_error)
        fake_run.assert_not_called()

    def test_summarize_provenance_passthrough(self):
        """FLUSH_BOS yolunda provenance korunmali."""
        with patch("flush._run_model", return_value=("FLUSH_BOS", None, "offline", "")):
            summary, error, warnings, provenance = _summarize_transcript("t", Path("/tmp"))
            self.assertEqual(summary, "FLUSH_BOS")
            self.assertEqual(provenance, "offline")

    def test_append_daily_provenance_comment(self):
        """Provenance varsa yorum satiri yazilir, yoksa yazilmaz."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = dt.datetime(2026, 9, 25, 10, 15)
            _append_daily(root, "ozet metni", "session", now, provenance="offline")
            content = (root / "daily" / "2026-09-25.md").read_text(encoding="utf-8")
            self.assertIn("<!-- ozet-kaynagi: offline -->", content)
            _append_daily(root, "ikinci ozet", "session", now.replace(hour=11), turn_count=5)
            content = (root / "daily" / "2026-09-25.md").read_text(encoding="utf-8")
            self.assertEqual(content.count("ozet-kaynagi"), 1)

    def test_write_flush_state_provenance_additive(self):
        """Provenance ek alan olarak yazilir, eski anahtarlar korunur."""
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            _write_flush_state(state_dir, "s1", 1000.0, "ok", "appended", "claude")
            data = json.loads((state_dir / "last-flush.json").read_text(encoding="utf-8"))
            self.assertEqual(data["provenance"], "claude")
            self.assertEqual(data["session_id"], "s1")
            self.assertEqual(data["status"], "ok")
            _write_flush_state(state_dir, "s1", 1000.0, "ok", "appended")
            data = json.loads((state_dir / "last-flush.json").read_text(encoding="utf-8"))
            self.assertNotIn("provenance", data)

    def test_append_daily_merges_same_hour_micro(self):
        """Ayni saatte 3 tur alti oturum mevcut basliga Devam olarak eklenir."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = dt.datetime(2026, 9, 25, 10, 5)
            _append_daily(root, "ilk ozet", "session", base, turn_count=5)
            _append_daily(root, "mikro ozet", "session", base.replace(minute=20), turn_count=2)
            content = (root / "daily" / "2026-09-25.md").read_text(encoding="utf-8")
            self.assertEqual(content.count("### Oturum"), 1)
            self.assertIn("#### Devam (10:20, 2 tur)", content)
            self.assertIn("mikro ozet", content)

    def test_append_daily_splits_different_hour(self):
        """Farkli saatte mikro oturum yeni baslik acar."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _append_daily(root, "ilk ozet", "session", dt.datetime(2026, 9, 25, 10, 5), turn_count=5)
            _append_daily(root, "mikro ozet", "session", dt.datetime(2026, 9, 25, 11, 5), turn_count=1)
            content = (root / "daily" / "2026-09-25.md").read_text(encoding="utf-8")
            self.assertEqual(content.count("### Oturum"), 2)
            self.assertNotIn("#### Devam", content)

    def test_append_daily_normal_unchanged(self):
        """turn_count>=3, None veya precompact her zaman yeni baslik acar."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = dt.datetime(2026, 9, 25, 10, 5)
            _append_daily(root, "ilk ozet", "session", base, turn_count=5)
            _append_daily(root, "buyuk ozet", "session", base.replace(minute=20), turn_count=4)
            _append_daily(root, "none ozet", "session", base.replace(minute=30))
            _append_daily(root, "pre ozet", "precompact", base.replace(minute=40), turn_count=1)
            content = (root / "daily" / "2026-09-25.md").read_text(encoding="utf-8")
            self.assertEqual(content.count("### Oturum"), 4)
            self.assertNotIn("#### Devam", content)
            self.assertIn("compaction öncesi", content)

class TestSentenceBoundary(unittest.TestCase):
    """Cumle sonu sozlesmesi: kirpma asla kelime ortasinda bitmez."""

    def test_short_text_untouched(self):
        self.assertEqual(_clean_sentence_boundary("Kisa bir karar.", 180), "Kisa bir karar.")

    def test_cuts_at_last_sentence_end(self):
        text = "Faz 5 gecis karari degistirildi. " + "gerekce yazildi. " + "x" * 300
        out = _clean_sentence_boundary(text, 180)
        self.assertTrue(out.endswith("gerekce yazildi."))
        self.assertNotIn("x", out)

    def test_never_cuts_mid_word(self):
        # Gunluk maddelerinin gercek kirpma noktasi: 180. karakterde
        # yarim kelimeyle bitiyordu.
        text = ("İkinci Beyin otomasyon sistemine 3, 4 ve 5 numaralı yetenekleri "
                "kazandırmak için hazırladığım kapsamlı uygulama planı hazırlandı: "
                "👉 [İkinci Beyin Otomasyon Geliştirme Planı (implementation plan)")
        out = _clean_sentence_boundary(text, 180)
        self.assertTrue(out.endswith("..."))
        self.assertNotIn("(implem", out)
        self.assertEqual(out.count("["), out.count("]"))

    def test_balanced_output_always(self):
        text = "Motor uyarisi: C++ Motoru (engine/src/core/thing.cpp) icinde sorun var. " + "y" * 200
        out = _clean_sentence_boundary(text, 180)
        self.assertEqual(out.count("("), out.count(")"))
        self.assertEqual(out.count("["), out.count("]"))

    def test_no_boundary_returns_empty(self):
        # Ne cumle sonu ne bosluk: yazilacak bir kayit yok.
        self.assertEqual(_clean_sentence_boundary("z" * 300, 180), "")

    def test_no_sentence_end_outside_window_returns_empty(self):
        text = "a" * 200 + " Bu cumle pencere disinda kalir."
        self.assertEqual(_clean_sentence_boundary(text, 180), "")

    def test_budget_never_exceeded(self):
        for text in ("x " * 200, "a" * 400, "Test. " + "b" * 400):
            for budget in (140, 180, 200, 500):
                out = _clean_sentence_boundary(text, budget)
                self.assertLessEqual(len(out), budget, f"{budget} bütçe aşıldı")

    def test_decimal_point_is_not_a_sentence_end(self):
        # "5.5" noktasi cumle sonu sayilmaz; kesim "gecti." den gelir.
        text = "Surum 5.5 ile kurulum yapildi ve butun testler gecti. " + "b" * 300
        expected = text.index("gecti.") + len("gecti.")
        self.assertEqual(_sentence_cut(text, 180), expected)
        self.assertNotEqual(_sentence_cut(text, 180), text.index(".") + 1)

    def test_sentence_cut_needs_minimum_length(self):
        self.assertEqual(_sentence_cut("Tamam. " + "b" * 300, 180), -1)

    def test_unbalanced_opener_is_not_a_sentence_cut(self):
        text = "Onceki paragrafta (acik parantez vardi. Sonrasi uzun metin. " + "c" * 200
        self.assertEqual(_sentence_cut(text, 180), -1)

    def test_balanced_prefix_length(self):
        self.assertEqual(_balanced_prefix_length("abc"), 3)
        self.assertEqual(_balanced_prefix_length("ab(cd"), 2)
        self.assertEqual(_balanced_prefix_length("ab(cd)ef"), 8)
        self.assertEqual(_balanced_prefix_length("ab)cd"), 2)

    def test_offline_summary_skips_uncuttable_lines(self):
        # 600 karakter: butceyi asan, ne boslugu ne cumle sonu olan satir.
        prompt = ("--- BEGIN UNTRUSTED TRANSCRIPT DATA ---\n"
                  "**User:** " + "u" * 600 + "\n"
                  "**Assistant:** " + "v" * 600 + "\n"
                  "--- END UNTRUSTED TRANSCRIPT DATA ---")
        out = _run_offline_summary(prompt)
        self.assertIn("## Bağlam", out)
        # Kesilemeyen satirlar madde olarak yazilmaz.
        self.assertNotIn("u" * 60, out)
        self.assertNotIn("v" * 60, out)
        self.assertIn("Yok.", out)

    def test_offline_summary_keeps_short_line_with_sentence_end(self):
        # Butcenin altinda kalan, cumle sonu olan duz metin oldugu gibi yazilir.
        prompt = ("--- BEGIN UNTRUSTED TRANSCRIPT DATA ---\n"
                  "**User:** kisa bir soru.\n"
                  "--- END UNTRUSTED TRANSCRIPT DATA ---")
        out = _run_offline_summary(prompt)
        self.assertIn("kisa bir soru.", out)

    def test_offline_summary_keeps_short_label(self):
        # Butceye sigan kisa madde etiket sayilir: kirpma artigi olamaz.
        prompt = ("--- BEGIN UNTRUSTED TRANSCRIPT DATA ---\n"
                  "**User:** kisa bir soru\n"
                  "--- END UNTRUSTED TRANSCRIPT DATA ---")
        out = _run_offline_summary(prompt)
        self.assertIn("kisa bir soru", out)


class TestTranscriptParsing(unittest.TestCase):
    """Transcript cozumleme: format dallari, bozuk satir, bos girdi."""

    def test_message_parts_all_formats(self):
        self.assertEqual(
            _message_parts({"type": "USER_INPUT", "content": "merhaba"}),
            ("user", "merhaba"),
        )
        self.assertEqual(
            _message_parts({"type": "PLANNER_RESPONSE", "content": "tamam"}),
            ("assistant", "tamam"),
        )
        self.assertEqual(
            _message_parts({"type": "event_msg", "payload": {"type": "user_message", "message": "soru"}}),
            ("user", "soru"),
        )
        self.assertEqual(
            _message_parts({"type": "event_msg", "payload": {"type": "agent_message", "message": "yanit"}}),
            ("assistant", "yanit"),
        )
        self.assertEqual(
            _message_parts({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "Reasoning"}}}),
            (None, None),
        )
        self.assertEqual(
            _message_parts({"type": "event_msg", "payload": "bozuk"}),
            (None, None),
        )
        self.assertEqual(
            _message_parts({"role": "user", "content": "selam"}),
            ("user", "selam"),
        )

    def test_text_from_content_edges(self):
        self.assertEqual(_text_from_content("duz metin"), "duz metin")
        self.assertEqual(_text_from_content({"type": "text", "text": "blok"}), "blok")
        self.assertEqual(_text_from_content({"type": "TEXT", "text": "buyuk"}), "buyuk")
        self.assertEqual(_text_from_content({"type": "image", "text": "gorsel"}), "")
        self.assertEqual(
            _text_from_content([{"type": "text", "text": "a"}, {"type": "tool", "text": "b"}, {"type": "text", "text": "c"}]),
            "a\nc",
        )
        self.assertEqual(_text_from_content(123), "")
        self.assertEqual(_text_from_content(None), "")

    def test_read_transcript_invalid_empty_and_nondict(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.jsonl"
            empty.write_text("", encoding="utf-8")
            self.assertEqual(read_transcript(empty), [])
            mixed = Path(tmp) / "mixed.jsonl"
            mixed.write_text(
                '{"type": "USER_INPUT", "content": "merhaba dunya"}\n'
                '\n'
                '[1, 2]\n'
                '{"type": "UNKNOWN", "content": "gizli"}\n'
                '{"type": "PLANNER_RESPONSE", "content": "tamamdir"}\n',
                encoding="utf-8",
            )
            self.assertEqual(
                read_transcript(mixed),
                [("user", "merhaba dunya"), ("assistant", "tamamdir")],
            )
            bad = Path(tmp) / "bad.jsonl"
            bad.write_text('{"type": "USER_INPUT", "content": ok}\n', encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                read_transcript(bad)
            self.assertIn("transcript-jsonl-invalid:1", str(ctx.exception))

    def test_format_turns_empty_and_single_huge_turn(self):
        self.assertEqual(format_turns([], max_turns=5, max_chars=100), ("", 0))
        big = "k" * 500
        rendered, count = format_turns([("user", big)], max_turns=5, max_chars=100)
        self.assertEqual(count, 1)
        self.assertLessEqual(len(rendered), 100)
        self.assertTrue(rendered.startswith("**User:** "))

    def test_effective_hour_and_event_now(self):
        now = dt.datetime(2026, 10, 11, 15, 30)
        self.assertEqual(_effective_hour(now), 15)
        with patch.dict("os.environ", {"BEYIN_FAKE_HOUR": "9"}, clear=False):
            self.assertEqual(_effective_hour(now), 9)
        with patch.dict("os.environ", {"BEYIN_FAKE_HOUR": "25"}, clear=False):
            with self.assertRaises(ValueError):
                _effective_hour(now)
        with patch.dict("os.environ", {"BEYIN_FAKE_NOW": "2026-10-01T10:00:00"}, clear=False):
            parsed = _event_now()
            self.assertIsNotNone(parsed.tzinfo)
            self.assertEqual((parsed.year, parsed.month, parsed.day), (2026, 10, 1))
        with patch.dict("os.environ", {"BEYIN_FAKE_NOW": "2026-10-01T10:00:00+03:00"}, clear=False):
            parsed = _event_now()
            self.assertEqual(parsed.utcoffset(), dt.timedelta(hours=3))

    def test_session_paths_deterministic_load_json_and_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            first = _session_state_path(state, "abc")
            second = _session_state_path(state, "abc")
            other = _session_state_path(state, "xyz")
            self.assertEqual(first, second)
            self.assertNotEqual(first, other)
            self.assertEqual(
                _session_lock_path(state, "abc").name,
                first.name.replace(".json", ".lock"),
            )
            self.assertEqual(_load_json_object(state / "yok.json", {"a": 1}), {"a": 1})
            bad = state / "kotu.json"
            bad.write_text("[1]", encoding="utf-8")
            with self.assertRaises(ValueError):
                _load_json_object(bad, {})
        plain = build_flush_prompt("ornek transkript")
        retry = build_flush_prompt("ornek transkript", schema_retry=True)
        self.assertIn("ornek transkript", plain)
        self.assertNotIn("ikinci şema", plain)
        self.assertIn("ikinci şema", retry)


if __name__ == '__main__':
    unittest.main()
