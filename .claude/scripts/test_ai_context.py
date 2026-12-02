"""Unit tests for ai_context.py."""
import contextlib
import tempfile
import unittest
from pathlib import Path
import ai_context
from unittest.mock import patch


class AIContextTests(unittest.TestCase):
    def test_build_context_bundle_contains_invariants_and_markdown(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            companion.mkdir(parents=True)
            (companion / "Kurallar.md").write_text(
                "## Kurallar\n- **kural:** Test kuralı 1.\n- **kural:** Test kuralı 2.\n",
                encoding="utf-8",
            )
            (companion / "Threads.md").write_text(
                "## Active\n### Thread: Test Active\n**Status:** 🟢 Active\n## Closed\n",
                encoding="utf-8",
            )
            (companion / "Action-Queue.md").write_text(
                "- [ ] Yapılacak acil iş\n- [x] Biten iş\n",
                encoding="utf-8",
            )
            projects = root / "300-Projects"
            projects.mkdir(parents=True)
            (projects / "Test-Project.md").write_text(
                "---\ntitle: Test\n---\n# Test\nTest proje özeti.\n",
                encoding="utf-8",
            )

            bundle = ai_context.build_context_bundle(
                project="Test-Project",
                agent="antigravity",
                budget_tokens=2000,
                vault=root,
                mode="resume",
            )

            self.assertEqual(bundle["target_agent"], "antigravity")
            self.assertEqual(len(bundle["invariants"]), 2)
            self.assertIn("Test kuralı 1.", bundle["invariants"][0])
            self.assertEqual(bundle["threads"], [])
            self.assertEqual(bundle["open_tasks"], [])
            self.assertIn("unscoped", bundle["queue_scope_notice"])

            md = ai_context.render_markdown(bundle)
            self.assertIn("# Avenox AI Memory Engine — Session Context", md)
            self.assertIn("CRITICAL INVARIANTS & RULES", md)
            self.assertIn("Test kuralı 1.", md)
            self.assertIn("Test proje özeti", md)

    def test_project_summary_priority_and_template_exclusion(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            decisions = projects / "Decisions"
            decisions.mkdir(parents=True)

            # Create multiple project docs
            (projects / "Rowl-Engine-Architecture.md").write_text("# Arch\nArch details\n", encoding="utf-8")
            (projects / "Rowl-Engine.md").write_text("# Main\nMain project details\n", encoding="utf-8")
            (projects / "Rowl-Engine-Code-Index.md").write_text("# Index\nIndex details\n", encoding="utf-8")
            (projects / "Other-Code-Index.md").write_text("# Other Index\nOther details\n", encoding="utf-8")

            # Create ADRs including template
            (decisions / "ADR-0001-c-api.md").write_text("# ADR-0001: C API\nStatus: Accepted\nRowl engine decision\n", encoding="utf-8")
            (decisions / "ADR-Template.md").write_text("# ADR-XXXX: Template\nStatus: Proposed\nTemplate doc\n", encoding="utf-8")

            # Test Rowl summary
            rowl_sum = ai_context.get_project_summary("rowl", vault=root)
            self.assertEqual(rowl_sum["doc_file"], "300-Projects/Rowl-Engine.md")
            self.assertIn("Main project details", rowl_sum["architecture_summary"])
            self.assertEqual(rowl_sum["code_index_pointer"], "300-Projects/Rowl-Engine-Code-Index.md")
            self.assertEqual(len(rowl_sum["adrs"]), 1)
            self.assertIn("ADR-0001: C API", rowl_sum["adrs"][0])
            self.assertNotIn("ADR-Template", str(rowl_sum["adrs"]))

            # Test Other project isolation (should NOT leak Rowl ADRs or Rowl code index)
            other_sum = ai_context.get_project_summary("other", vault=root)
            self.assertNotIn("ADR-0001", str(other_sum["adrs"]))
            self.assertEqual(other_sum["code_index_pointer"], "300-Projects/Other-Code-Index.md")

    def test_last_session_summary_strips_yaml_frontmatter(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            companion.mkdir(parents=True)
            (companion / "Session-Handoff.md").write_text(
                "---\ntitle: Handoff\ntags: [a, b]\n---\n# Real Handoff\nContent line 1\n",
                encoding="utf-8",
            )
            summary = ai_context.get_last_session_summary(vault=root)
            self.assertNotIn("title: Handoff", summary)
            self.assertNotIn("tags:", summary)
            self.assertIn("# Real Handoff", summary)
            self.assertIn("Content line 1", summary)

    def test_active_goal_injection_and_dynamic_project_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            companion.mkdir(parents=True)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            (companion / "Kurallar.md").write_text("- **kural:** Test.\n", encoding="utf-8")
            (companion / "Threads.md").write_text(
                "## Active\n### Thread: Payment-Service\n**Status:** 🟢 Active\n## Closed\n",
                encoding="utf-8",
            )
            # Test dynamic detection from Threads.md
            with patch.dict("os.environ", {}, clear=True), patch("ai_context.Path.cwd", return_value=root):
                detected = ai_context.detect_active_project(vault=root)
            self.assertEqual(detected, "")

            # Test active goal rendering in bundle and markdown
            import goal
            goal.set_active_goal("Deploy Payment Gateway v1", target_criteria="100% tests green", project="Payment-Service", vault=root)

            bundle = ai_context.build_context_bundle(project="Payment-Service", vault=root, mode="resume")
            self.assertIsNotNone(bundle.get("active_goal"))
            self.assertEqual(bundle["active_goal"]["objective"], "Deploy Payment Gateway v1")

            md = ai_context.render_markdown(bundle)
            self.assertIn("## ACTIVE GOAL: Deploy Payment Gateway v1", md)
            self.assertIn("100% tests green", md)
            self.assertIn("goal.py complete", md)

    def test_module_notes_discovery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir(parents=True)
            (projects / "My-App.md").write_text("# Main\nMy App Architecture\n", encoding="utf-8")
            (projects / "My-App-Core.md").write_text("# Core\nCore module\n", encoding="utf-8")
            (projects / "My-App-Network.md").write_text("# Network\nNetwork module\n", encoding="utf-8")
            (projects / "Unrelated.md").write_text("# Unrelated\nUnrelated doc\n", encoding="utf-8")

            summary = ai_context.get_project_summary("My-App", vault=root)
            self.assertEqual(summary["doc_file"], "300-Projects/My-App.md")
            self.assertEqual(len(summary["module_notes"]), 2)
            self.assertIn("300-Projects/My-App-Core.md", summary["module_notes"])
            self.assertIn("300-Projects/My-App-Network.md", summary["module_notes"])
            self.assertNotIn("300-Projects/Unrelated.md", summary["module_notes"])

    def test_deep_symbol_injection_in_context_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir(parents=True)
            (projects / "Payment-Code-Index.md").write_text(
                "# Payment Code Index\n\n"
                "## Proje Alanları\n"
                "- `gateway/`: 5 dosya\n"
                "- `models/`: 3 dosya\n\n"
                "## Dosya ve Sembol Tablosu\n\n"
                "| Dosya | Satır | SHA-256 | Bulunan Semboller |\n"
                "| --- | ---: | --- | --- |\n"
                "| `gateway/stripe.py` | 100 | `abc1234567` | `StripeClient`, `charge_card` |\n"
                "| `models/order.py` | 50 | `def1234567` | `Order`, `PaymentStatus` |\n",
                encoding="utf-8",
            )

            bundle = ai_context.build_context_bundle(project="Payment", vault=root, deep=True)
            self.assertIsNotNone(bundle.get("project"))
            proj = bundle["project"]
            self.assertEqual(len(proj.get("modules_summary", [])), 2)
            self.assertEqual(len(proj.get("key_symbols", [])), 2)

            md = ai_context.render_markdown(bundle, deep=True)
            self.assertIn("### Codebase Module Breakdown", md)
            self.assertIn("- `gateway/`: 5 dosya", md)
            self.assertIn("### Deep Symbol Map (Key Architecture Symbols)", md)
            self.assertIn("`gateway/stripe.py`: `StripeClient`, `charge_card`", md)

    def test_project_matching_scoring_prevents_contamination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            projects = root / "300-Projects"
            projects.mkdir(parents=True)

            # Create specific matching and weak match documents
            (projects / "Rowl.md").write_text("# Rowl Simple\nSimple rowl doc\n", encoding="utf-8")
            (projects / "Rowl-Engine.md").write_text("# Rowl Engine\nExact engine doc\n", encoding="utf-8")
            (projects / "Rowl-Engine-Very-Long-Subsystem-Description.md").write_text("# Subsystem\nSub doc\n", encoding="utf-8")
            (projects / "Caterpillar-System-Architecture.md").write_text("# Cat\nLong doc\n", encoding="utf-8")

            # 1. Exact match prefers Rowl-Engine over longer names
            res_engine = ai_context.get_project_summary("rowl-engine", vault=root)
            self.assertEqual(res_engine["doc_file"], "300-Projects/Rowl-Engine.md")

            # 2. Exact match prefers Rowl over Rowl-Engine
            res_rowl = ai_context.get_project_summary("rowl", vault=root)
            self.assertEqual(res_rowl["doc_file"], "300-Projects/Rowl.md")

            # 3. Weak match (under 50% overlap, e.g. "cat" in "caterpillar-system-architecture")
            # should NOT match and avoid contamination
            res_cat = ai_context.get_project_summary("cat", vault=root)
            self.assertIsNone(res_cat.get("doc_file"))


    def test_build_context_bundle_rejects_unknown_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(ValueError):
                ai_context.build_context_bundle(vault=root, mode="bogus")

    def test_get_active_threads_missing_file_and_no_active_section(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "🔮 850-Companion").mkdir(parents=True)
            self.assertEqual(ai_context.get_active_threads(vault=root), [])
            (root / "🔮 850-Companion" / "Threads.md").write_text(
                "## Closed\n### Thread: Old\n**Status:** ⬛ Closed\n",
                encoding="utf-8",
            )
            self.assertEqual(ai_context.get_active_threads(vault=root), [])

    def test_get_open_tasks_missing_queue_and_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "🔮 850-Companion").mkdir(parents=True)
            self.assertEqual(ai_context.get_open_tasks(vault=root), [])
            (root / "🔮 850-Companion" / "Action-Queue.md").write_text(
                "".join(f"- [ ] Is {i}\n- [x] Bitti {i}\n" for i in range(7)),
                encoding="utf-8",
            )
            self.assertEqual(len(ai_context.get_open_tasks(vault=root, limit=3)), 3)
            self.assertEqual(len(ai_context.get_open_tasks(vault=root)), 5)
            for task in ai_context.get_open_tasks(vault=root, limit=3):
                self.assertTrue(task.startswith("- [ ]"))

    def test_detect_active_project_env_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.dict("os.environ", {"PROJECT_NAME": "  MyProj  "}, clear=True):
                self.assertEqual(ai_context.detect_active_project(vault=root), "MyProj")
            with patch.dict("os.environ", {"AI_PROJECT": "FallbackProj"}, clear=True):
                self.assertEqual(ai_context.detect_active_project(vault=root), "FallbackProj")

    def test_get_last_session_summary_missing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "🔮 850-Companion").mkdir(parents=True)
            self.assertEqual(
                ai_context.get_last_session_summary(vault=root),
                "Önceki oturum kaydı bulunamadı.",
            )

    def test_render_markdown_budget_clamp_and_minimal_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "🔮 850-Companion").mkdir(parents=True)
            with patch.dict("os.environ", {}, clear=True), contextlib.chdir(root):
                bundle = ai_context.build_context_bundle(vault=root, mode="minimal")
            self.assertIsNone(bundle["project"])
            self.assertEqual(bundle["open_tasks"], [])
            clamped = ai_context.render_markdown(bundle, budget_tokens=10)
            self.assertIn("[...context budget reached...]", clamped)
            full = ai_context.render_markdown(bundle, budget_tokens=2000)
            self.assertNotIn("[...context budget reached...]", full)
            self.assertNotIn("LAST SESSION HANDOFF", full)

    def test_last_session_summary_prefers_newest_dated_heading_over_legacy_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            companion.mkdir(parents=True)
            (companion / "Kurallar.md").write_text("- **kural:** Test kuralı.\n", encoding="utf-8")
            (companion / "Last-Session.md").write_text(
                "---\n"
                'title: "Last Session"\n'
                "created: 2026-09-08\n"
                "modified: 2026-11-25\n"
                "---\n\n"
                "# Last Session\n\n"
                "## Açıklama\n"
                "Bu ön bilgilendirme oturum sayılmamalı.\n\n"
                "## Telefon optimizasyonu: Honor bitti — 2026-11-25\n"
                "En yeni oturum satırı 1.\n"
                "En yeni oturum satırı 2.\n"
                "En yeni oturum satırı 3.\n\n"
                "## Session: 2026-10-07 — Eski kayıt\n"
                "Eski 2026-10-07 içeriği.\n",
                encoding="utf-8",
            )

            bounded = ai_context.get_last_session_summary(vault=root, max_lines=4)
            self.assertTrue(bounded.startswith("## Telefon optimizasyonu: Honor bitti — 2026-11-25"))
            self.assertIn("En yeni oturum satırı 1.", bounded)
            self.assertNotIn("Açıklama", bounded)
            self.assertNotIn("ön bilgilendirme", bounded)
            self.assertNotIn("2026-10-07", bounded)

            with patch.dict("os.environ", {}, clear=True), contextlib.chdir(root):
                bundle = ai_context.build_context_bundle(vault=root, mode="resume")
            self.assertTrue(bundle["last_session"].startswith("## Telefon optimizasyonu: Honor bitti — 2026-11-25"))
            md = ai_context.render_markdown(bundle)
            self.assertIn("En yeni oturum satırı 1.", md)
            self.assertNotIn("ön bilgilendirme", md)

    def test_last_session_summary_supports_legacy_session_and_previous_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            companion.mkdir(parents=True)
            (companion / "Last-Session.md").write_text(
                "---\n"
                'title: "Last Session"\n'
                "---\n\n"
                "# Last Session\n\n"
                "## Genel Notlar\n"
                "Oturum dışı üst bölüm.\n\n"
                "## Session: 2026-10-07 — Eski biçim\n"
                "Eski biçim en yeni içerik.\n\n"
                "## Previous — 2026-09-01\n"
                "Arşivlenmiş eski içerik.\n",
                encoding="utf-8",
            )

            summary = ai_context.get_last_session_summary(vault=root)
            self.assertTrue(summary.startswith("## Session: 2026-10-07 — Eski biçim"))
            self.assertIn("Eski biçim en yeni içerik.", summary)
            self.assertNotIn("Genel Notlar", summary)
            self.assertNotIn("Arşivlenmiş eski içerik.", summary)
            self.assertNotIn("## Previous", summary)

    def test_last_session_summary_date_first_and_ignores_non_session_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            companion = root / "🔮 850-Companion"
            companion.mkdir(parents=True)
            (companion / "Last-Session.md").write_text(
                "# Last Session\n\n## Açıklama\nYalnız açıklama var.\n",
                encoding="utf-8",
            )
            self.assertEqual(
                ai_context.get_last_session_summary(vault=root),
                "Önceki oturum kaydı bulunamadı.",
            )

            (companion / "Last-Session.md").write_text(
                "## Açıklama\nÜst not.\n\n"
                "## 2026-11-25 — Tarih önde başlık\n"
                "Tarih önde içerik.\n",
                encoding="utf-8",
            )
            summary = ai_context.get_last_session_summary(vault=root)
            self.assertTrue(summary.startswith("## 2026-11-25 — Tarih önde başlık"))
            self.assertIn("Tarih önde içerik.", summary)
            self.assertNotIn("Üst not.", summary)


if __name__ == "__main__":
    unittest.main()
