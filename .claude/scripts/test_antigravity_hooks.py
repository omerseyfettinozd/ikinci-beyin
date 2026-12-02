"""Unit tests for antigravity_hooks.py."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import antigravity_hooks as hooks


class AntigravityHooksTests(unittest.TestCase):
    def setUp(self):
        # Testler bir agy -p oturumunda kosulsa da kullanici oturumu gibi davransin.
        patcher = patch.object(hooks, "headless_agent", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_is_subagent_transcript_detection(self):
        # Subagent markers should be detected
        subagent_turns = [
            ("user", "Here is your instructions: <subagent_reminder>Don't fail</subagent_reminder>"),
            ("assistant", "Working on it"),
        ]
        self.assertTrue(hooks._is_subagent_transcript(subagent_turns))

        task_turns = [
            ("user", "**Task**: Run tests"),
            ("assistant", "Running"),
        ]
        self.assertTrue(hooks._is_subagent_transcript(task_turns))

        # Regular user conversation should NOT be flagged as subagent
        user_turns = [
            ("user", "Bugün toplantıda mimari kararlar alındı."),
            ("assistant", "Anlaşıldı, notları kaydediyorum."),
        ]
        self.assertFalse(hooks._is_subagent_transcript(user_turns))

    def test_latest_exchange_extraction(self):
        turns = [
            ("user", "İlk mesaj"),
            ("assistant", "İlk yanıt"),
            ("user", "İkinci mesaj"),
            ("assistant", "İkinci yanıt"),
        ]
        latest = hooks._latest_exchange(turns)
        self.assertEqual(len(latest), 2)
        self.assertEqual(latest[0], ("user", "İkinci mesaj"))
        self.assertEqual(latest[1], ("assistant", "İkinci yanıt"))

        # When no user message exists
        no_user = [("assistant", "Selam")]
        self.assertEqual(hooks._latest_exchange(no_user), [])

    def test_turn_digest_deterministic_and_unique(self):
        turns1 = [("user", "Hello"), ("assistant", "World")]
        turns2 = [("user", "Hello"), ("assistant", "World")]
        turns3 = [("user", "Different"), ("assistant", "World")]

        d1 = hooks._turn_digest(turns1)
        d2 = hooks._turn_digest(turns2)
        d3 = hooks._turn_digest(turns3)

        self.assertEqual(d1, d2)
        self.assertNotEqual(d1, d3)
        self.assertEqual(len(d1), 64)

    def test_read_payload_valid_and_invalid(self):
        # Valid dictionary payload
        stream = io.StringIO('{"conversationId": "conv-123", "invocationNum": 0}')
        payload = hooks._read_payload(stream)
        self.assertEqual(payload["conversationId"], "conv-123")

        # Invalid non-dict payload
        stream_array = io.StringIO('[1, 2, 3]')
        with self.assertRaises(ValueError):
            hooks._read_payload(stream_array)

    def test_atomic_write_json(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "sub" / "data.json"
            payload = {"status": "ok", "count": 42}
            hooks._atomic_write_json(target, payload)

            self.assertTrue(target.is_file())
            loaded = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(loaded, payload)

    def test_pre_invocation_skips_internal_or_non_zero_turn(self):
        # BEYIN_INVOKED_BY skips
        with patch.dict(os.environ, {"BEYIN_INVOKED_BY": "cron"}):
            res = hooks.pre_invocation({"conversationId": "c1", "invocationNum": 0})
            self.assertEqual(res, {})

        # invocationNum > 0 skips
        with patch.dict(os.environ, {}, clear=True):
            res = hooks.pre_invocation({"conversationId": "c1", "invocationNum": 1})
            self.assertEqual(res, {})

        # Missing conversationId skips
        res = hooks.pre_invocation({"invocationNum": 0})
        self.assertEqual(res, {})

    def test_pre_invocation_handles_subprocess_failure_cleanly(self):
        mock_runner = MagicMock(return_value=subprocess.CompletedProcess(
            args=["session-start.sh"],
            returncode=1,
            stdout="",
            stderr="Hook failed",
        ))
        payload = {"conversationId": "conv-test-fail", "invocationNum": 0}
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(hooks, "STATE_DIR", Path(folder)):
                with patch.dict(os.environ, {}, clear=True):
                    with self.assertLogs(level="ERROR") as log:
                        res = hooks.pre_invocation(payload, runner=mock_runner)
                        self.assertEqual(res, {})
                        self.assertTrue(any("Hook IPC command failed" in m for m in log.output))

    def test_pre_invocation_successful_injection(self):
        hook_output = {
            "hookSpecificOutput": {
                "additionalContext": "## Important session context here"
            }
        }
        mock_runner = MagicMock(return_value=subprocess.CompletedProcess(
            args=["session-start.sh"],
            returncode=0,
            stdout=json.dumps(hook_output),
            stderr="",
        ))
        payload = {"conversationId": "conv-test-success", "invocationNum": 0}
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(hooks, "STATE_DIR", Path(folder)):
                with patch.dict(os.environ, {}, clear=True):
                    res = hooks.pre_invocation(payload, runner=mock_runner)
                    self.assertIn("injectSteps", res)
                    self.assertEqual(
                        res["injectSteps"][0]["ephemeralMessage"],
                        "## Important session context here",
                    )

    def test_run_worker_uses_subprocess_result_without_name_error(self):
        turns = [("user", "Merhaba"), ("assistant", "Selam")]
        mock_run = MagicMock(return_value=subprocess.CompletedProcess(
            args=["flush.py"],
            returncode=1,
            stdout=None,
            stderr=b"boom",
        ))
        payload = {"conversationId": "conv-worker-fail", "transcriptPath": "/tmp/fake.jsonl"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            transcript = root / "t.jsonl"
            transcript.write_text("{}\n", encoding="utf-8")
            payload["transcriptPath"] = str(transcript)
            state_dir = root / "state"
            with patch.object(hooks, "STATE_DIR", state_dir):
                with patch.object(hooks.flush, "read_transcript", return_value=turns):
                    with patch("subprocess.run", mock_run):
                        with self.assertLogs(level="ERROR") as log:
                            try:
                                hooks._run_worker(payload)
                            except NameError as exc:
                                self.fail(f"_run_worker raised NameError: {exc}")
                    self.assertTrue(any("Flush worker failed" in m for m in log.output))
                    leftovers = list(state_dir.glob("hookin-antigravity-*.json")) + list(state_dir.glob("antigravity-turn-*.jsonl"))
                    self.assertEqual(leftovers, [])


class HeadlessAgentTests(unittest.TestCase):
    def _proc(self, root: Path, pid: int, ppid: int, argv: list[str]) -> None:
        d = root / str(pid)
        d.mkdir(parents=True)
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (d / "status").write_text(f"Name:\tx\nPPid:\t{ppid}\n", encoding="utf-8")

    def test_detects_agy_print_ancestor(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._proc(root, 100, 1, ["/home/u/.local/bin/agy", "-p", "gorev", "--model", "m"])
            self._proc(root, 200, 100, ["/usr/bin/python3", "antigravity_hooks.py", "stop"])
            self.assertTrue(hooks.headless_agent(200, root))

    def test_interactive_agy_and_unrelated_tree_are_user_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._proc(root, 100, 1, ["/usr/bin/antigravity", "--folder", "/kasa"])
            self._proc(root, 200, 100, ["/usr/bin/python3", "antigravity_hooks.py", "stop"])
            self.assertFalse(hooks.headless_agent(200, root))
            self._proc(root, 300, 1, ["/usr/bin/zsh", "-p"])
            self.assertFalse(hooks.headless_agent(300, root))
            self.assertFalse(hooks.headless_agent(999, root))  # yok

    def test_stop_skips_worker_for_headless_agent(self):
        with patch.object(hooks, "headless_agent", return_value=True), \
             patch.dict(os.environ, {}, clear=True), \
             patch.object(hooks, "_spawn_worker") as spawn:
            self.assertEqual(hooks.stop({"fullyIdle": True}), {"decision": "stop"})
            spawn.assert_not_called()
            self.assertEqual(hooks.pre_invocation({"conversationId": "c", "invocationNum": 0}), {})


class AntigravityParityAndReceiptTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(hooks, "headless_agent", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pre_invocation_passes_workspace_project_or_default_pref_and_records_head(self):
        env_git = dict(
            os.environ,
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@t",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@t",
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / "vault"
            (vault / ".claude" / "hooks").mkdir(parents=True)
            (vault / ".claude" / "hooks" / "session-start.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (vault / ".claude" / "config").mkdir(parents=True)
            (vault / ".claude" / "config" / "hybrid-projects.json").write_text(
                json.dumps({"version": 1, "projects": {"rowl-engine": {"aliases": ["rowl"], "note_paths": []}}}),
                encoding="utf-8",
            )
            (vault / "🔮 850-Companion").mkdir()
            (vault / "🔮 850-Companion" / "Scoped-Rules.md").write_text("## Rowl Engine\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(vault), "init", "-q"], check=True, env=env_git)
            (vault / "README.md").write_text("hi\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(vault), "add", "-A"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(vault), "commit", "-qm", "init"], check=True, env=env_git)
            head_sha = subprocess.run(
                ["git", "-C", str(vault), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            state_dir = vault / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            (state_dir / "preferences.json").write_text(
                json.dumps({"mode": "normal", "default_project": "second-brain"}), encoding="utf-8"
            )

            captured_envs = []

            def fake_runner(*args, **kwargs):
                captured_envs.append((args[0], kwargs.get("env", {})))
                return subprocess.CompletedProcess(
                    args=args[0],
                    returncode=0,
                    stdout=json.dumps({"hookSpecificOutput": {"additionalContext": "ok"}}),
                    stderr="",
                )

            with patch.object(hooks, "VAULT_ROOT", vault), patch.object(hooks, "STATE_DIR", state_dir):
                with patch.dict(os.environ, {}, clear=True):
                    # Workspace ipucu yoksa preferences.json default_project gelir
                    res1 = hooks.pre_invocation({"conversationId": "conv-pref", "invocationNum": 0}, runner=fake_runner)
                    self.assertIn("injectSteps", res1)
                    self.assertEqual(captured_envs[-1][1].get("AI_PROJECT"), "second-brain")
                    self.assertEqual(captured_envs[-1][1].get("CLAUDE_PROJECT_DIR"), str(vault))
                    key1 = hooks._conversation_key("conv-pref")
                    self.assertEqual((state_dir / f"session_start_head.{key1}").read_text(encoding="utf-8").strip(), head_sha)

                    # Kayitli checkout workspace ipucu gelirse oncelikle o proje secilir
                    checkout = root / "Rowl-Engine"
                    checkout.mkdir()
                    import project_registry
                    project_registry.register("rowl-engine", checkout, vault=vault)
                    res2 = hooks.pre_invocation(
                        {"conversationId": "conv-ws", "invocationNum": 0, "workspacePath": str(checkout)},
                        runner=fake_runner,
                    )
                    self.assertIn("injectSteps", res2)
                    self.assertEqual(captured_envs[-1][1].get("AI_PROJECT"), "rowl-engine")

                    # Manuel modda bos stdout hata loglamadan {} doner
                    def empty_runner(*args, **kwargs):
                        return subprocess.CompletedProcess(args=args[0], returncode=0, stdout="", stderr="")

                    res3 = hooks.pre_invocation({"conversationId": "conv-manual", "invocationNum": 0}, runner=empty_runner)
                    self.assertEqual(res3, {})

    def test_sweep_stale_states_uses_3_days_for_json_and_sweeps_unlocked_locks(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            import time as _time
            now = _time.time()
            old_ag = state / "antigravity-old.json"
            old_start = state / "antigravity-start-old.json"
            fresh_ag = state / "antigravity-fresh.json"
            stale_lock = state / "abandoned.lock"
            for p, age in ((old_ag, 4 * 86400), (old_start, 4 * 86400), (fresh_ag, 2 * 86400), (stale_lock, 7200)):
                p.write_bytes(b"")
                os.utime(p, (now - age, now - age))
            with patch.object(hooks, "STATE_DIR", state):
                hooks._sweep_stale_states(now=now)
            self.assertFalse(old_ag.exists())
            self.assertFalse(old_start.exists())
            self.assertTrue(fresh_ag.exists())
            self.assertFalse(stale_lock.exists())

    def test_run_worker_records_receipt_and_handoff_warning_when_flush_succeeds(self):
        import time as _time
        env_git = dict(
            os.environ,
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@t",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@t",
        )
        with tempfile.TemporaryDirectory() as folder:
            vault = Path(folder)
            state_dir = vault / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            (vault / "300-Projects").mkdir()
            subprocess.run(["git", "-C", str(vault), "init", "-q"], check=True, env=env_git)
            (vault / "base.txt").write_text("1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(vault), "add", "-A"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(vault), "commit", "-qm", "init"], check=True, env=env_git)

            start_ts = _time.time() - 10
            conv_id = "conv-receipt-1"
            key = hooks._conversation_key(conv_id)
            (state_dir / f"antigravity-start-{key}.json").write_text(json.dumps({"ts": start_ts}), encoding="utf-8")

            # Proje notu degisti ama Last-Session yazilmadi -> makbuz + devir uyarisi
            (vault / "300-Projects" / "Demo.md").write_text("# Demo\n", encoding="utf-8")
            transcript = vault / "t.jsonl"
            transcript.write_text("{}\n", encoding="utf-8")
            turns = [("user", "Proje notunu guncelle"), ("assistant", "Guncelledim")]

            def fake_flush(*args, **kwargs):
                return subprocess.CompletedProcess(args=args[0], returncode=0, stdout=None, stderr=b"")

            with patch.object(hooks, "VAULT_ROOT", vault), \
                 patch.object(hooks, "STATE_DIR", state_dir), \
                 patch.object(hooks.flush, "read_transcript", return_value=turns), \
                 patch("subprocess.run", side_effect=fake_flush):
                hooks._run_worker({"conversationId": conv_id, "transcriptPath": str(transcript)})

            receipts = list((state_dir / "receipts").glob("*/*.json"))
            self.assertEqual(len(receipts), 1)
            warnings = list(state_dir.glob("needs_reflection.makbuz-*"))
            self.assertEqual(len(warnings), 1)
            self.assertIn("Demo", warnings[0].read_text(encoding="utf-8"))

    def test_record_receipt_advances_session_head_across_multi_turn_commits(self):
        import time as _time
        env_git = dict(
            os.environ,
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@t",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@t",
        )
        with tempfile.TemporaryDirectory() as folder:
            vault = Path(folder)
            state_dir = vault / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            subprocess.run(["git", "-C", str(vault), "init", "-q"], check=True, env=env_git)
            (vault / "base.txt").write_text("1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(vault), "add", "-A"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(vault), "commit", "-qm", "init"], check=True, env=env_git)
            head_0 = subprocess.run(
                ["git", "-C", str(vault), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            conv_id = "conv-multiturn-1"
            key = hooks._conversation_key(conv_id)
            start_ts = _time.time() - 20
            (state_dir / f"session_start_head.{key}").write_text(head_0 + "\n", encoding="utf-8")
            (state_dir / f"antigravity-start-{key}.json").write_text(
                json.dumps({"ts": start_ts, "head": head_0}), encoding="utf-8"
            )

            # 1. turda bir commit yapilir
            (vault / "a.txt").write_text("a\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(vault), "add", "-A"], check=True, env=env_git)
            subprocess.run(["git", "-C", str(vault), "commit", "-qm", "turn1-commit"], check=True, env=env_git)
            head_1 = subprocess.run(
                ["git", "-C", str(vault), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            now = _time.time()
            t1 = now - 5.0
            t2 = now + 2.0
            with patch.object(hooks, "VAULT_ROOT", vault), \
                 patch.object(hooks, "STATE_DIR", state_dir), \
                 patch.object(hooks.time, "time", side_effect=[t1, t2]):
                ts1 = hooks._record_receipt(conv_id, {})
                self.assertEqual(ts1, t1)
                self.assertEqual((state_dir / f"session_start_head.{key}").read_text(encoding="utf-8").strip(), head_1)
                start_data = json.loads((state_dir / f"antigravity-start-{key}.json").read_text(encoding="utf-8"))
                self.assertEqual(start_data["head"], head_1)

                # 2. turda yeni dosya degisikligi (yeni commit yok) -> 1. tur commiti tekrar makbuza girmemeli
                (vault / "b.txt").write_text("b\n", encoding="utf-8")
                ts2 = hooks._record_receipt(conv_id, {"last_receipt_ts": ts1 + 0.01})
                self.assertEqual(ts2, t2)

            receipts = sorted((state_dir / "receipts").glob("*/*.json"))
            self.assertEqual(len(receipts), 2)
            r1 = json.loads(receipts[0].read_text(encoding="utf-8"))
            r2 = json.loads(receipts[1].read_text(encoding="utf-8"))
            self.assertEqual([c["mesaj"] for c in r1["commitler"]], ["turn1-commit"])
            self.assertEqual(r2["commitler"], [])


if __name__ == "__main__":
    unittest.main()
