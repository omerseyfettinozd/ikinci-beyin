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


if __name__ == "__main__":
    unittest.main()
