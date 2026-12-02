"""Offline integration: validated summary -> real daily writer -> real queues."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import flush
import memory_maintain as memory


class PipelineTests(unittest.TestCase):
    def test_five_section_summary_routes_questions_and_tasks(self):
        summary = ('## Bağlam\nHaftalık çalışma.\n'
                   '## Önemli Konuşmalar\nPlan ele alındı.\n'
                   '## Alınan Kararlar\n- Haftalık değerlendirme yapılacak.\n'
                   '## Öğrenilenler\nYok.\n'
                   '## Yapılacaklar\n- [ ] Taslağı gözden geçir.\n'
                   '- [soru] Hangi gün buluşacağız?\n- Yok.\n')
        self.assertTrue(flush.validate_summary(summary))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            flush._append_daily(root, summary, 'sessionend', dt.datetime(2026, 9, 6, 12))
            companion = root / 'companion'
            with patch.multiple(memory, VAULT=root, DAILY=root / 'daily', COMPANION=companion, DASHBOARD=root / 'status.md'):
                memory.maintain()
                tasks = (companion / 'Action-Queue.md').read_text()
                self.assertIn('Taslağı gözden geçir.', tasks)
                self.assertNotIn('Hangi gün', tasks)
                self.assertNotIn('[ ] Yok', tasks)
                self.assertIn('Hangi gün buluşacağız?', (companion / 'Open-Loops.md').read_text())
                self.assertIn('Haftalık değerlendirme', (companion / 'Decision-Log.md').read_text())
                self.assertIn('Açık görev: **1**', (root / 'status.md').read_text())


    def test_offline_summary_validates_and_suppresses_chatter(self):
        prompt = (
            "--- BEGIN UNTRUSTED TRANSCRIPT DATA ---\n"
            "**User:** ikinci beyin mimarisi için yeni bir plan yapalım mı?\n"
            "**Assistant:** Harika bir vizyon! Kafamdaki resim şu an tam olarak oturdu.\n"
            "**Assistant:** C++20 standardından taviz verilmeyecek ve SDL3 render pipeline offscreen olarak kullanılacak.\n"
            "**Assistant:** Yapılacaklar listesine bir madde ekleyelim.\n"
            "--- END UNTRUSTED TRANSCRIPT DATA ---"
        )
        offline_summary = flush._run_offline_summary(prompt)
        self.assertTrue(flush.validate_summary(offline_summary))
        self.assertNotIn("Kafamdaki resim", offline_summary)
        self.assertNotIn("Harika bir vizyon", offline_summary)
        self.assertIn("C++20 standardından taviz verilmeyecek", offline_summary)


if __name__ == '__main__':
    unittest.main()
