"""Unit tests for desktop_briefing.py notification chain."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop_briefing as briefing


def _which_map(available):
    def which(name):
        return f"/usr/bin/{name}" if name in available else None
    return which


class BriefingTests(unittest.TestCase):
    def test_notify_send_first_and_short_circuits(self):
        with patch.object(briefing.shutil, "which", side_effect=_which_map({"notify-send"})):
            with patch.object(briefing.subprocess, "run") as run:
                self.assertTrue(briefing.send_notification("T", "B"))
                self.assertEqual(run.call_count, 1)
                self.assertIn("notify-send", run.call_args[0][0][0])

    def test_kdialog_fallback(self):
        with patch.object(briefing.shutil, "which", side_effect=_which_map({"kdialog"})):
            with patch.object(briefing.subprocess, "run") as run:
                self.assertTrue(briefing.send_notification("T", "B"))
                self.assertIn("kdialog", run.call_args[0][0][0])

    def test_zenity_fallback(self):
        with patch.object(briefing.shutil, "which", side_effect=_which_map({"zenity"})):
            with patch.object(briefing.subprocess, "run") as run:
                self.assertTrue(briefing.send_notification("T", "B"))
                self.assertIn("zenity", run.call_args[0][0][0])

    def test_logger_last_resort(self):
        with patch.object(briefing.shutil, "which", side_effect=_which_map({"logger"})):
            with patch.object(briefing.subprocess, "run") as run:
                self.assertTrue(briefing.send_notification("T", "B"))
                self.assertIn("logger", run.call_args[0][0][0])

    def test_no_tool_returns_false(self):
        with patch.object(briefing.shutil, "which", return_value=None):
            with patch.object(briefing.subprocess, "run") as run:
                self.assertFalse(briefing.send_notification("T", "B"))
                run.assert_not_called()

    def test_tool_error_falls_through(self):
        with patch.object(briefing.shutil, "which", side_effect=_which_map({"notify-send", "logger"})):
            with patch.object(briefing.subprocess, "run", side_effect=[OSError("yok"), subprocess.CompletedProcess(args=[], returncode=0)]):
                self.assertTrue(briefing.send_notification("T", "B"))

    def test_mirror_creates_and_appends_without_wiping(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Auto-Status.md"
            with patch.object(briefing, "AUTO_STATUS_PATH", target):
                briefing.mirror_to_auto_status("Baslik", "Govde satiri", True)
                first = target.read_text(encoding="utf-8")
                self.assertIn("## Brifing aynası", first)
                self.assertIn("gosterildi", first)
                briefing.mirror_to_auto_status("Baslik", "Ikinci", False)
                second = target.read_text(encoding="utf-8")
                self.assertIn("Govde satiri", second)
                self.assertIn("Ikinci", second)
                self.assertEqual(second.count("## Brifing aynası"), 1)

    def test_briefing_unit_has_display_env(self):
        import install_automation as install
        content = install.units(Path("/tmp/vault"), Path("/usr/bin/python3"))["ikinci-beyin-briefing.service"]
        self.assertIn("Environment=DISPLAY=:0", content)
        self.assertIn("Environment=XDG_RUNTIME_DIR=/run/user/%U", content)
        maintenance = install.units(Path("/tmp/vault"), Path("/usr/bin/python3"))["ikinci-beyin-maintenance.service"]
        self.assertNotIn("DISPLAY", maintenance)


if __name__ == "__main__":
    unittest.main()
