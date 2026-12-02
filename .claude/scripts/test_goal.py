"""Unit tests for goal.py."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
import goal


class GoalTests(unittest.TestCase):
    def test_goal_lifecycle_and_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            cmd_center = root / "🎯 100-Command-Center"
            cmd_center.mkdir(parents=True)

            # 1. No active goal initially
            self.assertIsNone(goal.get_active_goal(vault=root))

            # 2. Set active goal
            g = goal.set_active_goal(
                "Build new subsystem",
                target_criteria="Must pass 10 tests",
                project="NewSubsystem",
                vault=root,
            )
            self.assertEqual(g["objective"], "Build new subsystem")
            self.assertEqual(g["project"], "NewSubsystem")
            self.assertEqual(g["status"], "IN_PROGRESS")

            # 3. Retrieve active goal
            active = goal.get_active_goal(vault=root)
            self.assertIsNotNone(active)
            self.assertEqual(active["id"], g["id"])
            self.assertEqual(active["objective"], "Build new subsystem")

            # 4. Markdown output generated
            goals_md = root / "🎯 100-Command-Center" / "Goals.md"
            self.assertTrue(goals_md.is_file())
            content = goals_md.read_text(encoding="utf-8")
            self.assertIn("Build new subsystem", content)
            self.assertIn("NewSubsystem", content)

            # 5. Complete active goal
            completed = goal.complete_active_goal("Subsystem built and 10 tests passed", vault=root)
            self.assertIsNotNone(completed)
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(completed["summary"], "Subsystem built and 10 tests passed")

            # 6. Active goal should now be None
            self.assertIsNone(goal.get_active_goal(vault=root))

            # 7. Goals markdown should show in completed section
            content2 = goals_md.read_text(encoding="utf-8")
            self.assertIn("Subsystem built and 10 tests passed", content2)
            self.assertIn("Şu anda tanımlanmış aktif hedef bulunmuyor", content2)

    def test_clear_active_goal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            cmd_center = root / "🎯 100-Command-Center"
            cmd_center.mkdir(parents=True)

            goal.set_active_goal("Temporary goal", vault=root)
            self.assertIsNotNone(goal.get_active_goal(vault=root))

            self.assertTrue(goal.clear_active_goal(vault=root))
            self.assertIsNone(goal.get_active_goal(vault=root))

    def test_superseding_active_goal_preserves_history_zero_knowledge_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            cmd_center = root / "🎯 100-Command-Center"
            cmd_center.mkdir(parents=True)

            # Set initial goal
            g1 = goal.set_active_goal("Goal 1: Design protocol", vault=root)
            self.assertEqual(g1["objective"], "Goal 1: Design protocol")

            # Set replacement goal without completing goal 1
            g2 = goal.set_active_goal("Goal 2: Implement protocol", vault=root)
            self.assertEqual(g2["objective"], "Goal 2: Implement protocol")

            # Active goal must now be Goal 2
            active = goal.get_active_goal(vault=root)
            self.assertEqual(active["objective"], "Goal 2: Implement protocol")

            # Goal 1 MUST NOT be lost - verify it's archived in history as SUPERSEDED
            history_file = state_dir / "goal-history.json"
            self.assertTrue(history_file.is_file())
            import json
            history = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["objective"], "Goal 1: Design protocol")
            self.assertEqual(history[0]["status"], "SUPERSEDED")

    def test_empty_objective_rejected(self):
        with self.assertRaises(ValueError):
            goal.set_active_goal("   ")

    def test_complete_without_summary_uses_default(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cmd_center = root / "🎯 100-Command-Center"
            cmd_center.mkdir(parents=True)
            goal.set_active_goal("Test task", vault=root)
            comp = goal.complete_active_goal("", vault=root)
            self.assertIsNotNone(comp)
            self.assertEqual(comp["status"], "COMPLETED")
            self.assertEqual(comp["summary"], "Görev başarıyla tamamlandı.")

    def test_corrupt_goal_history_backed_up(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)
            cmd_center = root / "🎯 100-Command-Center"
            cmd_center.mkdir(parents=True)

            history_file = state_dir / "goal-history.json"
            corrupt_content = '{"broken": json['
            history_file.write_text(corrupt_content, encoding="utf-8")

            # Setting a goal should handle the corrupt history, back it up to .corrupt.json, and succeed
            with self.assertLogs(level="WARNING") as log:
                goal.set_active_goal("First valid goal", vault=root)
                self.assertTrue(any("okunamadı" in m for m in log.output))

            corrupt_backup = history_file.with_suffix(".corrupt.json")
            self.assertTrue(corrupt_backup.is_file())
            self.assertEqual(corrupt_backup.read_text(encoding="utf-8"), corrupt_content)

            # Completing the goal should work normally and write valid history
            comp = goal.complete_active_goal("Completed cleanly", vault=root)
            self.assertIsNotNone(comp)
            import json
            new_history = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(new_history), 1)
            self.assertEqual(new_history[0]["objective"], "First valid goal")

    def test_corrupt_goal_history_dict_root_backed_up(self):
        """When goal-history.json is a dict instead of a list, it should be backed up and reset."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)

            history_file = state_dir / "goal-history.json"
            dict_content = '{"key": "not a list"}'
            history_file.write_text(dict_content, encoding="utf-8")

            with self.assertLogs(level="ERROR") as log:
                loaded = goal._load_history(history_file)
                self.assertEqual(loaded, [])
                self.assertTrue(any("not a list" in m for m in log.output))

            corrupt_backup = history_file.with_suffix(".corrupt.json")
            self.assertTrue(corrupt_backup.is_file())
            self.assertEqual(corrupt_backup.read_text(encoding="utf-8"), dict_content)

            # After reset, subsequent load should be clean and not log errors
            loaded_second = goal._load_history(history_file)
            self.assertEqual(loaded_second, [])

    def test_corrupt_goal_history_empty_file_backed_up(self):
        """When goal-history.json is 0 bytes, it should be backed up and reset."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state_dir = root / ".claude" / "scripts" / ".state"
            state_dir.mkdir(parents=True)

            history_file = state_dir / "goal-history.json"
            history_file.write_text("", encoding="utf-8")

            with self.assertLogs(level="ERROR") as log:
                loaded = goal._load_history(history_file)
                self.assertEqual(loaded, [])
                self.assertTrue(any("Failed to read goal history" in m for m in log.output))

            corrupt_backup = history_file.with_suffix(".corrupt.json")
            self.assertTrue(corrupt_backup.is_file())
            self.assertEqual(corrupt_backup.read_text(encoding="utf-8"), "")

    def test_archive_file_written_on_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            created = goal.set_active_goal("Arsivlenecek hedef", vault=root)
            completed = goal.complete_active_goal("Bitti", vault=root)
            self.assertIsNotNone(completed)
            archive = root / "📦 900-Archive" / "goals" / f"{completed['id']}.md"
            self.assertTrue(archive.is_file())
            content = archive.read_text(encoding="utf-8")
            self.assertIn("status: COMPLETED", content)
            self.assertIn("Arsivlenecek hedef", content)
            self.assertIn(f"id: {completed['id']}", content)
            self.assertEqual(created["id"], completed["id"])

    def test_archive_file_written_on_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            created = goal.set_active_goal("Iptal edilecek hedef", vault=root)
            self.assertTrue(goal.clear_active_goal(reason="Vazgecildi", vault=root))
            archive = root / "📦 900-Archive" / "goals" / f"{created['id']}.md"
            self.assertTrue(archive.is_file())
            content = archive.read_text(encoding="utf-8")
            self.assertIn("status: CANCELLED", content)
            self.assertIn("Iptal edilecek hedef", content)

    def test_archive_file_written_on_supersede(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            g1 = goal.set_active_goal("Eski hedef", vault=root)
            g2 = goal.set_active_goal("Yeni hedef", vault=root)
            archive = root / "📦 900-Archive" / "goals" / f"{g1['id']}.md"
            self.assertTrue(archive.is_file())
            content = archive.read_text(encoding="utf-8")
            self.assertIn("status: SUPERSEDED", content)
            self.assertIn("Eski hedef", content)
            history = json.loads((root / ".claude/scripts/.state/goal-history.json").read_text(encoding="utf-8"))
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["objective"], "Eski hedef")
            self.assertEqual(goal.get_active_goal(vault=root)["id"], g2["id"])


if __name__ == "__main__":
    unittest.main()
