"""Behavioral checks for scope isolation and on-demand session history."""
import json
import datetime as dt
import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import ai_context
import context_rules
import rule_learner

SCRIPTS = Path(__file__).resolve().parent


def fixture(root):
    comp = root / "🔮 850-Companion"
    comp.mkdir(parents=True)
    (comp / "Kurallar.md").write_text("## Kurallar\n- **kural:** Ortak donanım sınırı.\n", encoding="utf-8")
    (comp / "Scoped-Rules.md").write_text(
        "## Second Brain\n- **kural:** Kilitli not yazımı.\n"
        "## Rowl Engine\n- **kural:** Köprü sözleşmesi.\n"
        "## Kontrol Merkezi Linux\n- **kural:** EC adres sınırı.\n", encoding="utf-8")
    (comp / "Last-Session.md").write_text("## Session: 2026-10-04\nGüncel iş.\n", encoding="utf-8")
    (comp / "Session-Handoff.md").write_text("# Devir\nBAYAT DEVİR\n", encoding="utf-8")
    (comp / "Threads.md").write_text("## Active\n### Thread: Rowl-Engine\n**Status:** açık\n## Closed\n", encoding="utf-8")
    (comp / "Action-Queue.md").write_text("- [ ] GEÇMİŞ GÖREV\n", encoding="utf-8")
    return comp


class ContextRoutingTests(unittest.TestCase):
    def test_scope_isolation_and_aliases(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fixture(root)
            for project, wanted, absent in (
                ("rowl", "Köprü", "EC adres"),
                ("Rowl Engine", "Köprü", "Kilitli"),
                ("kontrol merkezi linux", "EC adres", "Köprü"),
                ("second-brain", "Kilitli", "Köprü"),
            ):
                text = "\n".join(context_rules.read_rules(root, project))
                self.assertIn("Ortak donanım", text)
                self.assertIn(wanted, text)
                self.assertNotIn(absent, text)
            self.assertEqual(len(context_rules.read_rules(root, "../../Rowl")), 1)

    def test_minimal_ignores_stale_history_and_resume_recovers_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fixture(root)
            with patch.dict(os.environ, {}, clear=True), patch("ai_context.Path.cwd", return_value=root):
                minimal = ai_context.build_context_bundle(vault=root)
            self.assertIsNone(minimal["project"])
            self.assertEqual(minimal["threads"], [])
            self.assertEqual(minimal["open_tasks"], [])
            self.assertNotIn("Güncel iş", ai_context.render_markdown(minimal))
            resume = ai_context.build_context_bundle(project="rowl", mode="resume", vault=root)
            # Unattributed global history cannot be borrowed into a project.
            self.assertNotIn("Güncel iş", resume["last_session"])
            import project_registry as pr
            config=root/'.claude/config';config.mkdir(parents=True)
            (config/'hybrid-projects.json').write_text(json.dumps({'version':1,'projects':{'rowl-engine':{'aliases':['rowl'],'note_paths':[]}}}))
            pr.register('rowl',root,vault=root)
            state=root/'.claude/scripts/.state'
            (state/'session-handoff.json').write_text(json.dumps({'project':'rowl-engine','project_path':str(root),'timestamp':'2026-01-01T00:00:00+00:00','summary':'Güncel iş','next_action':'source recheck'}))
            resume=ai_context.build_context_bundle(project='rowl',mode='resume',vault=root)
            self.assertIn('Güncel iş',resume['last_session'])
            self.assertIn('legacy-unverified',resume['last_session'])
            self.assertNotIn("BAYAT DEVİR", resume["last_session"])
            self.assertNotIn("GEÇMİŞ GÖREV", ai_context.render_markdown(resume))
            self.assertIn("unscoped historical tasks are omitted", ai_context.render_markdown(resume))

    def test_real_bash_hook_modes_and_meter(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fixture(root)
            hooks = root / ".claude/hooks"
            scripts = root / ".claude/scripts"
            hooks.mkdir(parents=True)
            scripts.mkdir(parents=True)
            for name in ("lib.sh", "session-start.sh"):
                shutil.copy2(SCRIPTS.parent / "hooks" / name, hooks / name)
            shutil.copy2(SCRIPTS / "context_rules.py", scripts / "context_rules.py")
            # No model/network calls or live-vault maintenance in hook tests.
            for name in ("flush.py", "memory_maintain.py"):
                (scripts / name).write_text("pass\n", encoding="utf-8")
            for name in ("agent_context.py", "project_registry.py", "code_graph.py"):
                (scripts / name).write_text("raise RuntimeError('startup graph execution forbidden')\n")
            results = {}
            for mode in ("minimal", "resume"):
                env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), AI_PROJECT="rowl",
                           BEYIN_CONTEXT_MODE=mode)
                env.pop("BEYIN_INVOKED_BY", None)
                proc = subprocess.run(["bash", str(hooks / "session-start.sh")],
                                      input='{"session_id":"routing-test"}', text=True,
                                      capture_output=True, cwd=root, env=env, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                text = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
                meter = json.loads((scripts / ".state/injection-meter.json").read_text())
                self.assertEqual(meter["total"], len(text))
                stamp = dt.datetime.fromisoformat(meter['generated'])
                self.assertIsNotNone(stamp.tzinfo)
                self.assertLess(abs((dt.datetime.now(dt.timezone.utc)-stamp).total_seconds()),10)
                self.assertIn("Ortak donanım", text)
                self.assertIn("agent_context.py", text)
                self.assertIn("project_registry.py", text)
                self.assertIn("Köprü", text)
                self.assertNotIn("EC adres", text)
                self.assertEqual(bool(meter["sections"]["last_session"]), mode == "resume")
                results[mode] = text
            self.assertNotIn("Güncel iş", results["minimal"])
            self.assertIn("Güncel iş", results["resume"])

    def test_concurrent_rule_writes_keep_both_and_candidates_are_not_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            comp = fixture(root)
            path = comp / "Kurallar.md"
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda text: rule_learner.add_rule(text, path=path),
                                        ["Birinci kalıcı tercih", "İkinci kalıcı tercih"]))
            self.assertEqual(results, [True, True])
            before = path.read_text()
            rule_learner.propose_rule("Sadece aday olarak kalacak", path=comp / "Rule-Candidates.md")
            self.assertEqual(path.read_text(), before)
            self.assertNotIn("Sadece aday", "\n".join(context_rules.read_rules(root)))

    def test_hybrid_projects_and_scoped_rules_derived_scopes(self):
        manifest = json.loads((SCRIPTS.parent / "config" / "hybrid-projects.json").read_text(encoding="utf-8"))
        for project_id in manifest["projects"]:
            self.assertIn(project_id, context_rules.SCOPES)
            self.assertIsNotNone(context_rules.project_scope(project_id))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            comp = fixture(root)
            cfg = root / ".claude" / "config"
            cfg.mkdir(parents=True)
            (cfg / "hybrid-projects.json").write_text(json.dumps(manifest), encoding="utf-8")
            (comp / "Scoped-Rules.md").write_text(
                "## Second Brain\n- **kural:** SB kurali.\n"
                "## Rowl Engine\n- **kural:** Rowl kurali.\n"
                "## Kontrol Merkezi Linux\n- **kural:** KML kurali.\n"
                "## Ajan altyapısı\n- **kural:** Altyapi kurali.\n"
                "## VeriAktarim\n- **kural:** Aktarim kurali.\n"
                "## Rota Kontrol\n- **kural:** Rota kurali.\n"
                "## Özel Kapsam\n- **kural:** Turetilen kapsam kurali.\n",
                encoding="utf-8",
            )
            checks = (
                ("veri-aktarim", "Aktarim kurali."),
                ("VeriAktarim", "Aktarim kurali."),
                ("veri-aktrim", "Aktarim kurali."),
                ("ornek-rota", "Rota kurali."),
                ("rota-kontrol", "Rota kurali."),
                ("Rota Servisi", "Rota kurali."),
                ("ikinci beyin", "SB kurali."),
                ("Kontrol merkezi", "KML kurali."),
                ("infrastructure", "Altyapi kurali."),
                ("Ajan altyapısı", "Altyapi kurali."),
                ("Özel Kapsam", "Turetilen kapsam kurali."),
                ("ozel-kapsam", "Turetilen kapsam kurali."),
            )
            for proj, expected_rule in checks:
                with self.subTest(project=proj):
                    joined = "\n".join(context_rules.read_rules(root, proj))
                    self.assertIn("Ortak donanım", joined)
                    self.assertIn(expected_rule, joined)

            proc = subprocess.run(
                ["python3", str(SCRIPTS / "context_rules.py"), "--vault", str(root),
                 "--scope", "ozel-kapsam", "--scope", "veri-aktarim"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Turetilen kapsam kurali.", proc.stdout)
            self.assertIn("Aktarim kurali.", proc.stdout)
            self.assertEqual(len(context_rules.read_rules(root, "../../Rowl")), 1)




class ScopedHeadingsRobustnessTests(unittest.TestCase):
    def test_invalid_utf8_scoped_rules_does_not_raise(self):
        import context_rules
        with tempfile.TemporaryDirectory() as folder:
            vault = Path(folder)
            comp = vault / "🔮 850-Companion"
            comp.mkdir()
            (comp / "Scoped-Rules.md").write_bytes(b"## Proje\n\xff\xfe bozuk\n")
            self.assertEqual(context_rules._scoped_headings(vault), [])

if __name__ == "__main__":
    unittest.main()
