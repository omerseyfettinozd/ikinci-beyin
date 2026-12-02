"""Başsız Claude oturumları (claude -p, Agent SDK) günlüğe/kuyruğa yazılmaz."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import flush

HOOKS = Path(__file__).resolve().parent.parent / "hooks"


class TestHeadlessClaude(unittest.TestCase):
    def test_entrypoints(self):
        self.assertTrue(flush.headless_claude({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}))
        self.assertTrue(flush.headless_claude({"CLAUDE_CODE_ENTRYPOINT": "sdk-ts"}))
        self.assertFalse(flush.headless_claude({"CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}))
        self.assertFalse(flush.headless_claude({"CLAUDE_CODE_ENTRYPOINT": "cli"}))
        self.assertFalse(flush.headless_claude({}))

    def test_opt_in(self):
        env = {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli", "BEYIN_CAPTURE_HEADLESS": "1"}
        self.assertFalse(flush.headless_claude(env))

    def _run_main(self, entrypoint):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            hook_input = state / "hookin-1.json"
            hook_input.write_text('{"session_id":"s","transcript_path":"/yok"}', encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "BEYIN_INVOKED_BY"}
            env["CLAUDE_CODE_ENTRYPOINT"] = entrypoint
            with patch.dict(os.environ, env, clear=True), \
                    patch.object(flush, "STATE_DIR", state), \
                    patch.object(flush, "_flush_once", return_value=0) as once:
                self.assertEqual(flush.main(["--hook-input", str(hook_input)]), 0)
            return once.called, hook_input.exists()

    def test_main_skips_headless_and_cleans_input(self):
        called, input_left = self._run_main("sdk-cli")
        self.assertFalse(called)
        self.assertFalse(input_left)

    def test_main_runs_for_desktop(self):
        called, _ = self._run_main("claude-desktop")
        self.assertTrue(called)


@unittest.skipUnless(shutil.which("bash"), "bash yok")
class TestSessionEndHeadless(unittest.TestCase):
    """session-end.sh başsızken flush.py ve receipt.py başlatmaz."""

    def _run(self, entrypoint):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / ".claude" / "hooks").mkdir(parents=True)
            scripts = proj / ".claude" / "scripts"
            scripts.mkdir()
            for name in ("session-end.sh", "lib.sh"):
                shutil.copy(HOOKS / name, proj / ".claude" / "hooks" / name)
            marker = proj / "calls.txt"
            for name in ("flush.py", "receipt.py"):
                (scripts / name).write_text(
                    f"open({str(marker)!r}, 'a').write({name!r} + '\\n')\n", encoding="utf-8"
                )
            state = scripts / ".state"
            state.mkdir()
            key = "k1"
            (state / f"session_start_time.{key}").write_text(str(int(time.time()) - 60))
            (state / f"prompt_count.{key}").write_text("9")
            env = {k: v for k, v in os.environ.items() if k not in ("BEYIN_INVOKED_BY", "BEYIN_CAPTURE_HEADLESS")}
            env.update(CLAUDE_PROJECT_DIR=str(proj), CLAUDE_CODE_ENTRYPOINT=entrypoint)
            # beyin_session_key yerine sabit anahtar: lib.sh'deki işlev girdiden türetir.
            payload = '{"session_id":"s1","transcript_path":"/yok"}'
            subprocess.run(["bash", str(proj / ".claude" / "hooks" / "session-end.sh")],
                           input=payload, text=True, env=env, timeout=20, check=True)
            deadline = time.time() + 5
            while time.time() < deadline and entrypoint != "sdk-cli" and not marker.exists():
                time.sleep(0.05)
            time.sleep(0.3)
            calls = marker.read_text().split() if marker.exists() else []
            leftovers = sorted(p.name for p in state.glob("hookin-*"))
            reflections = sorted(p.name for p in state.glob("needs_reflection.*"))
            return calls, leftovers, reflections

    def test_headless_spawns_nothing(self):
        calls, leftovers, reflections = self._run("sdk-cli")
        self.assertEqual(calls, [])
        self.assertEqual(leftovers, [])
        self.assertEqual(reflections, [])

    def test_desktop_still_flushes(self):
        calls, _, _ = self._run("claude-desktop")
        self.assertIn("flush.py", calls)


@unittest.skipUnless(shutil.which("bash"), "bash yok")
class TestSessionEndAutoClean(unittest.TestCase):
    def test_clean_runs_once_per_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            hooks = proj / ".claude" / "hooks"
            hooks.mkdir(parents=True)
            (proj / ".claude" / "scripts" / ".state").mkdir(parents=True)
            for name in ("session-end.sh", "lib.sh"):
                shutil.copy(HOOKS / name, hooks / name)
            marker = proj / "clean.txt"
            (proj / "echo.py").write_text(f"open({str(marker)!r}, 'a').write('x')\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "BEYIN_INVOKED_BY"}
            env.update(CLAUDE_PROJECT_DIR=str(proj), CLAUDE_CODE_ENTRYPOINT="sdk-cli")
            for _ in range(2):
                subprocess.run(["bash", str(hooks / "session-end.sh")], input="{}", text=True,
                               env=env, timeout=20, check=True)
                deadline = time.time() + 5
                while time.time() < deadline and not marker.exists():
                    time.sleep(0.05)
            time.sleep(0.3)
            self.assertEqual(marker.read_text(), "x")


@unittest.skipUnless(shutil.which("bash"), "bash yok")
class TestHeadlessNoSessionState(unittest.TestCase):
    def _run(self, entrypoint):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            hooks = proj / ".claude" / "hooks"
            hooks.mkdir(parents=True)
            state = proj / ".claude" / "scripts" / ".state"
            state.mkdir(parents=True)
            for name in ("session-start.sh", "prompt-counter.sh", "lib.sh"):
                shutil.copy(HOOKS / name, hooks / name)
            env = {k: v for k, v in os.environ.items() if k != "BEYIN_INVOKED_BY"}
            env.update(CLAUDE_PROJECT_DIR=str(proj), CLAUDE_CODE_ENTRYPOINT=entrypoint)
            payload = '{"session_id":"s1"}'
            for name in ("session-start.sh", "prompt-counter.sh"):
                subprocess.run(["bash", str(hooks / name)], input=payload, text=True,
                               env=env, timeout=30, capture_output=True)
            return sorted(p.name.split(".")[0] for p in state.iterdir()
                          if p.name.startswith(("session_start", "prompt_count")))

    def test_headless_writes_no_session_files(self):
        self.assertEqual(self._run("sdk-cli"), [])

    def test_desktop_writes_session_files(self):
        self.assertIn("prompt_count", self._run("claude-desktop"))


if __name__ == "__main__":
    unittest.main()
