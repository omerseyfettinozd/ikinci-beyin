#!/usr/bin/env python3
import json
import tempfile
import unittest
from pathlib import Path
import rule_learner as learner


class RuleLearnerTests(unittest.TestCase):
    def test_add_rule_and_prevent_duplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            rules_path = Path(folder) / "Kurallar.md"
            rules_path.write_text("# Kurallar\n\n## Kurallar\n", encoding="utf-8")

            # Add first rule
            res = learner.add_rule("C# kodlarında her zaman nullable açık olmalı", "NullReference önleme", rules_path)
            self.assertTrue(res)
            text = rules_path.read_text(encoding="utf-8")
            self.assertIn("C# kodlarında her zaman nullable açık olmalı", text)
            self.assertIn("NullReference önleme", text)

            # Try adding duplicate
            res_dup = learner.add_rule("C# kodlarında her zaman nullable açık olmalı", "Başka neden", rules_path)
            self.assertFalse(res_dup)

    def test_extract_rules_from_text(self):
        sample = (
            "Merhaba asistan.\n"
            "Bundan sonra Rowl Engine kodlarında std::cout yerine Spdlog kullan.\n"
            "[kural] C++20 standardından taviz verme.\n"
            "Bugün hava çok güzel.\n"
        )
        rules = learner.extract_rules_from_text(sample)
        self.assertEqual(len(rules), 2)
        self.assertIn("Rowl Engine kodlarında std::cout yerine Spdlog kullan", rules[0])
        self.assertIn("C++20 standardından taviz verme", rules[1])

    def test_scan_and_learn_from_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rules_path = root / "Kurallar.md"
            rules_path.write_text("# Kurallar\n\n## Kurallar\n", encoding="utf-8")
            transcript_path = root / "transcript.jsonl"

            entries = [
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Selam, nasılsın?"},
                {"type": "PLANNER_RESPONSE", "content": "İyiyim, sana nasıl yardımcı olabilirim?"},
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Bundan sonra testleri hep pytest veya unittest ile yaz."},
            ]
            with transcript_path.open("w", encoding="utf-8") as f:
                for e in entries:
                    f.write(json.dumps(e) + "\n")

            learned = learner.scan_and_learn_from_transcript(transcript_path, rules_path)
            self.assertEqual(len(learned), 1)
            self.assertEqual(rules_path.read_text(encoding="utf-8"), "# Kurallar\n\n## Kurallar\n")
            self.assertIn("testleri hep pytest veya unittest ile yaz", (root / "Rule-Candidates.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
