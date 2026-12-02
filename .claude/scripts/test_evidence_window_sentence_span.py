"""Sentence/line-integral evidence windows: match-span shift, no mid cut.

Synthetic fixtures only; no real task or vault data.
"""
import re
import unittest

import evidence_window as ew
from evidence_window import window, windows


QUERY = "cobalt pulse regulator sleep wake clean install"

PADS = [
    "First routine handling sentence covers storage rotation practice across every unit in the depot inventory.",
    "Second routine handling sentence describes gauge inspection rounds along the assembly line each hour.",
    "Third routine handling sentence notes hourly meter observation duty with steady logging discipline.",
    "Fourth routine handling sentence records depot inventory reconciliation before the nightly shutdown.",
    "Fifth routine handling sentence tracks spare valve stock levels against the monthly usage ledger.",
    "Sixth routine handling sentence confirms crane lift bookings for the upcoming maintenance window.",
]
CRIT_A = ("Cobalt pulse regulator holds pressure below sixty bar and flow above thirty units "
          "during the intake phase with steady instrumentation readings.")
CRIT_B = ("The same regulator must also complete sleep wake cycling and clean install validation "
          "without any operator intervention or manual reset action needed.")
TAILPAD = " ".join(f"Trailing filing remark number {i} records the archival step." for i in range(4))


def shift_body() -> str:
    return "# Device\n\n" + " ".join(PADS + [CRIT_A, CRIT_B, TAILPAD]) + "\n"


def start_is_clean(body: str, offset: int) -> bool:
    if offset <= 0 or offset >= len(body):
        return True
    if body[offset - 1] == "\n":
        return True
    return bool(re.search(r'[.!?]["\')\]]*\s+$', body[max(0, offset - 80):offset]))


def end_is_clean(text: str) -> bool:
    stripped = text.rstrip()
    if not stripped:
        return False
    if text.endswith("\n"):
        return True
    return stripped.endswith((".", "!", "?"))


class MatchSpanShiftTests(unittest.TestCase):
    BUDGET = 700

    def test_shift_preserves_match_tail(self):
        """Kaydirma vakasi: sigan eslesme araliginin kuyrugu dusmemeli."""
        body = shift_body()
        result = window(body, QUERY, max_chars=self.BUDGET)
        self.assertIn(CRIT_A, result["text"])
        self.assertIn(CRIT_B, result["text"])
        self.assertLessEqual(len(result["text"]), self.BUDGET)
        self.assertEqual(result["text"], body[result["start_offset"]:result["end_offset"]])
        self.assertTrue(result["context_omitted"])
        self.assertFalse(result["evidence_sufficient"])

    def test_start_edge_is_sentence_integral(self):
        """Cumle-ortasi kesim vakasi: pencere basi cumle ortasinda acilmamali."""
        body = shift_body()
        result = window(body, QUERY, max_chars=self.BUDGET)
        self.assertTrue(start_is_clean(body, result["start_offset"]),
                        f"mid-sentence start: {result['text'][:60]!r}")
        self.assertTrue(end_is_clean(result["text"]),
                        f"mid-sentence end: {result['text'][-60:]!r}")
        self.assertIn(CRIT_A, result["text"])


class SecondaryAnchoredSentenceTests(unittest.TestCase):
    def test_secondary_preserves_anchored_sentence(self):
        query = "cobalt pulse regulator sleep wake validation"
        line1 = ("Cobalt pulse regulator holds pressure below sixty bar and flow above thirty units "
                 "during intake with steady readings recorded and approval enabled and filed. "
                 "The night log attachment is countersigned.")
        tail_line = "Sleep wake validation review closes the file for the shift."
        limits_block = "\n".join(
            ["Border filler sentence here.", line1, tail_line]
            + [f"Routine filler observation line number {i} without keywords." for i in range(6)])
        overview = "Cobalt pulse regulator sleep wake validation approval overview record here."
        body = ("# Device\n\n" + overview + "\n\n"
                + ("unrelated filler padding words here. " * 60) + "\n\n## Limits\n\n"
                + limits_block + "\n")
        result = windows(body, query, max_chars=700)
        self.assertTrue(result["primary"]["context_omitted"])
        self.assertTrue(result["additional"])
        texts = [result["primary"]["text"], *(a["text"] for a in result["additional"])]
        self.assertTrue(any(line1 in text for text in texts),
                        "anchored sentence lost its head or tail")
        self.assertLessEqual(result["exposed_source_chars"], result["budget_chars"])
        ordered = sorted([result["primary"], *result["additional"]],
                         key=lambda p: p["start_offset"])
        for first, second in zip(ordered, ordered[1:]):
            self.assertLessEqual(first["end_offset"], second["start_offset"])
        for passage in [result["primary"], *result["additional"]]:
            self.assertEqual(passage["text"], body[passage["start_offset"]:passage["end_offset"]])


class SentenceEdgeHelperTests(unittest.TestCase):
    def test_rewind_skips_decimal_point(self):
        text = "Pump version 5.5 stabilizes flow here. Next stage begins here."
        pos = text.index("flow")
        self.assertEqual(ew._rewind_to_sentence_start(text, pos, 0), 0)

    def test_rewind_finds_sentence_start(self):
        text = "Border note here. Cobalt match sentence here."
        pos = text.index("Cobalt")
        self.assertEqual(ew._rewind_to_sentence_start(text, pos, 0),
                         text.index("Cobalt"))

    def test_forward_finds_sentence_end(self):
        text = "Cobalt match sentence here. Trailing note here."
        end = ew._forward_to_sentence_end(text, text.index("match"), len(text))
        self.assertEqual(text[:end], "Cobalt match sentence here.")


if __name__ == "__main__":
    unittest.main()
