"""Last-Session en yeni 5 girdiyle sinirli; eskiler arsive tasinir."""
import tempfile
import unittest
from pathlib import Path

import memory_maintain as mm

HEAD = "---\ntitle: \"Last Session\"\n---\n\n# Last Session\n\n"


def entries(n, start=0):
    return "".join(f"## Girdi {i} — 2026-12-{i % 28 + 1:02d}\n\nMetin {i}.\n\n" for i in range(start, start + n))


class TestTrim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.comp = root / "c"; self.comp.mkdir()
        self.arch = root / "a"
        self.path = self.comp / "Last-Session.md"

    def tearDown(self):
        self.tmp.cleanup()

    def test_keeps_newest_and_archives_rest(self):
        self.path.write_text(HEAD + entries(8))
        self.assertEqual(mm.trim_last_session(self.comp, self.arch, keep=5), 3)
        text = self.path.read_text()
        self.assertTrue(text.startswith(HEAD))
        self.assertIn("## Girdi 4", text); self.assertNotIn("## Girdi 5", text)
        arch = (self.arch / mm.LAST_SESSION_ARCHIVE).read_text()
        self.assertIn("## Girdi 7", arch); self.assertIn("Metin 5.", arch)
        self.assertLess(arch.index("## Girdi 5"), arch.index("## Girdi 7"))

    def test_second_trim_prepends_and_dedupes(self):
        self.path.write_text(HEAD + entries(6))
        mm.trim_last_session(self.comp, self.arch, keep=5)
        self.path.write_text(HEAD + entries(1, start=100) + self.path.read_text()[len(HEAD):])
        self.assertEqual(mm.trim_last_session(self.comp, self.arch, keep=5), 1)
        arch = (self.arch / mm.LAST_SESSION_ARCHIVE).read_text()
        self.assertEqual(arch.count("## Girdi 5 "), 1)
        self.assertLess(arch.index("## Girdi 4 "), arch.index("## Girdi 5 "))
        # ayni girdi ikinci kez tasinmaz
        self.assertEqual(mm.trim_last_session(self.comp, self.arch, keep=5), 0)

    def test_noop_when_small_or_missing(self):
        self.assertEqual(mm.trim_last_session(self.comp, self.arch), 0)
        self.path.write_text(HEAD + entries(3))
        self.assertEqual(mm.trim_last_session(self.comp, self.arch), 0)
        self.assertFalse(self.arch.exists())


if __name__ == "__main__":
    unittest.main()
