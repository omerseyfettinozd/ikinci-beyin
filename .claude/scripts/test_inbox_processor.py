#!/usr/bin/env python3
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from _portalock import lock_path_for
import flush
import inbox_processor as inbox


class InboxProcessorTests(unittest.TestCase):
    def test_inbox_triage_tasks_questions_and_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dump = root / "📥 000-Inbox" / "Dump"
            dump.mkdir(parents=True)
            daily = root / "daily"
            daily.mkdir(parents=True)
            projects = root / "300-Projects"
            projects.mkdir(parents=True)
            knowledge = root / "500-Knowledge"
            knowledge.mkdir(parents=True)
            archive = root / "📦 900-Archive" / "Inbox-Processed"

            # Create a raw thought in Dump
            raw_note = dump / "hizli-fikir.md"
            raw_note.write_text(
                "TODO: Rowl Engine audio buffer boyutunu optimize et\n"
                "- [ ] Arayüz için yeni tema tasarla\n"
                "- [soru] Hangi ses formatı daha az gecikme yaratır?\n"
                "Rowl Engine projesi için yeni ses katmanı geliştirmesi mimari detayları burada yer alıyor.\n"
                "Buffer boyutu 1024 sample yerine 512 sample olmalı.\n",
                encoding="utf-8"
            )

            res = inbox.process_inbox(root)
            self.assertEqual(res["processed"], 1)
            self.assertEqual(res["tasks"], 2)
            self.assertEqual(res["questions"], 1)
            self.assertEqual(res["filed_notes"], 1)

            # Dump should now be empty
            self.assertEqual(len(list(dump.glob("*.md"))), 0)

            # Archive should have the file
            self.assertEqual(len(list(archive.glob("*-hizli-fikir.md"))), 1)

            # Projects directory should have filed note (since it mentions rowl engine)
            filed_notes = list(projects.glob("hizli-fikir*.md"))
            self.assertEqual(len(filed_notes), 1)
            filed_content = filed_notes[0].read_text(encoding="utf-8")
            self.assertIn("type: project-note", filed_content)
            self.assertIn("Buffer boyutu 1024 sample", filed_content)

            # Daily file should have extracted tasks and questions
            daily_files = list(daily.glob("*.md"))
            self.assertEqual(len(daily_files), 1)
            daily_content = daily_files[0].read_text(encoding="utf-8")
            self.assertIn("- Rowl Engine audio buffer boyutunu optimize et", daily_content)
            self.assertIn("- Arayüz için yeni tema tasarla", daily_content)
            self.assertIn("- [soru] Hangi ses formatı daha az gecikme yaratır?", daily_content)

    def test_append_to_daily_section_locking_and_atomic(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / "daily"
            daily.mkdir(parents=True)
            daily_file = daily / "2026-09-08.md"

            # Multiple sequential appends to test locking & atomic replacement
            inbox.append_to_daily_section(daily_file, "Yapılacaklar", ["Görev 1", "Görev 2"])
            inbox.append_to_daily_section(daily_file, "Alınan Kararlar", ["Karar 1"])
            inbox.append_to_daily_section(daily_file, "Yapılacaklar", ["Görev 3"])

            content = daily_file.read_text(encoding="utf-8")
            self.assertIn("- Görev 1", content)
            self.assertIn("- Görev 2", content)
            self.assertIn("- Görev 3", content)
            self.assertIn("- Karar 1", content)
            # Lock file should exist at standard <file>.lock path
            lock_file = lock_path_for(daily_file)
            self.assertEqual(lock_file.name, "2026-09-08.md.lock")
            self.assertTrue(lock_file.exists())
            self.assertFalse(daily_file.with_suffix(".lock").exists())

    def test_inbox_and_flush_share_same_daily_lock_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily_dir = root / "daily"
            daily_dir.mkdir(parents=True)
            now = dt.datetime(2026, 9, 8, 12, 0).astimezone()
            daily_file = daily_dir / "2026-09-08.md"

            inbox.append_to_daily_section(daily_file, "Yapılacaklar", ["Görev A"])
            wrote = flush._append_daily(root, "Oturum özeti.", "sessionend", now, 2, "offline")
            self.assertTrue(wrote)

            lock_files = sorted(p.name for p in daily_dir.glob("*.lock"))
            self.assertEqual(lock_files, ["2026-09-08.md.lock"])

    def test_append_to_daily_section_concurrent_threads(self):
        """Concurrent calls to append_to_daily_section should not lose items due to locking."""
        import concurrent.futures

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily = root / "daily"
            daily.mkdir(parents=True)
            daily_file = daily / "2026-09-08.md"

            num_threads = 10
            items_per_thread = 5

            def worker(thread_idx: int) -> None:
                items = [f"Görev T{thread_idx}-{item_idx}" for item_idx in range(items_per_thread)]
                inbox.append_to_daily_section(daily_file, "Yapılacaklar", items)

            with concurrent.futures.ThreadPoolExecutor(max_workers=num_threads) as executor:
                futures = [executor.submit(worker, i) for i in range(num_threads)]
                for f in concurrent.futures.as_completed(futures):
                    f.result()

            content = daily_file.read_text(encoding="utf-8")
            for thread_idx in range(num_threads):
                for item_idx in range(items_per_thread):
                    self.assertIn(f"- Görev T{thread_idx}-{item_idx}", content)


if __name__ == "__main__":
    unittest.main()
