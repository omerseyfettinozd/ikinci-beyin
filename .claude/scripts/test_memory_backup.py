import tempfile
import unittest
import json
import zipfile
import hashlib
from unittest.mock import patch
from pathlib import Path
import memory_backup as backup


class BackupTests(unittest.TestCase):
    def test_verify_rejects_link_that_escapes_after_normalization(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'unsafe.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('manifest.json', json.dumps({'version': 2, 'files': {}, 'links': {'a/link': '../../outside'}}))
            with self.assertRaises(ValueError):
                backup.verify(archive)

    def test_roundtrip_exclusions_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / 'vault'
            vault.mkdir()
            (vault / 'hafıza.md').write_text('Karar: Türkçe', encoding='utf-8')
            (vault / 'hafıza.md').chmod(0o750)
            (vault / '.env').write_text('secret')
            (vault / 'link.md').symlink_to(vault / '.env')
            (vault / 'router.md').symlink_to('hafıza.md')
            archive = backup.snapshot(vault, root / 'backups')
            self.assertEqual(set(backup.verify(archive)['files']), {'hafıza.md'})
            self.assertEqual(backup.restore(archive, root / 'restored'), 1)
            self.assertEqual((root / 'restored/hafıza.md').read_bytes(), (vault / 'hafıza.md').read_bytes())
            self.assertEqual((root / 'restored/hafıza.md').stat().st_mode & 0o777, 0o750)
            self.assertEqual((root / 'restored/router.md').readlink(), Path('hafıza.md'))
            self.assertFalse((root / 'restored/link.md').exists())
            with self.assertRaises(FileExistsError):
                backup.restore(archive, root / 'restored')
            with self.assertRaises(ValueError):
                backup.snapshot(vault, vault / 'backups')

    def test_snapshot_rejects_mutations_and_preserves_previous_archive(self):
        from unittest.mock import patch
        import os
        for mutation in ('content', 'add', 'delete', 'mode', 'link'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                vault = root / 'vault'
                vault.mkdir()
                note = vault / 'a.md'
                note.write_text('original')
                other = vault / 'z.md'
                other.write_text('other')
                (vault / 'router.md').symlink_to('a.md')
                destination = root / 'backups'
                previous = backup.snapshot(vault, destination)
                previous_bytes = previous.read_bytes()
                original_write = zipfile.ZipFile.writestr
                changed = False

                def changing_write(archive, name, data, *args, **kwargs):
                    nonlocal changed
                    result = original_write(archive, name, data, *args, **kwargs)
                    if not changed and name == 'files/a.md':
                        changed = True
                        if mutation == 'content':
                            stamp = note.stat()
                            note.write_text('modified')
                            os.utime(note, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                        elif mutation == 'add':
                            (vault / 'new.md').write_text('new')
                        elif mutation == 'delete':
                            other.unlink()
                        elif mutation == 'mode':
                            note.chmod(0o700)
                        else:
                            (vault / 'router.md').unlink()
                            (vault / 'router.md').symlink_to('z.md')
                    return result

                with patch.object(zipfile.ZipFile, 'writestr', changing_write):
                    with self.assertRaises((ValueError, FileNotFoundError)):
                        backup.snapshot(vault, destination, attempts=1)
                self.assertTrue(changed)
                self.assertEqual(previous.read_bytes(), previous_bytes)
                self.assertEqual(list(destination.iterdir()), [previous])
                self.assertEqual(backup.restore(previous, root / 'restored'), 2)

    def test_snapshot_retries_source_change_then_prunes_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / 'vault'
            vault.mkdir()
            note = vault / 'a.md'
            note.write_text('original')
            destination = root / 'backups'
            original_write = zipfile.ZipFile.writestr
            changes = []

            def changing_write(archive, name, data, *args, **kwargs):
                result = original_write(archive, name, data, *args, **kwargs)
                if name == 'files/a.md' and not changes:
                    note.write_text('updated')
                    changes.append(True)
                return result

            with patch.object(zipfile.ZipFile, 'writestr', changing_write), patch.object(backup.time, 'sleep') as sleep, patch.object(backup, 'prune') as prune:
                archive = backup.snapshot(vault, destination, prune_after=True)
            sleep.assert_called_once_with(0.1)
            prune.assert_called_once_with(destination.resolve())
            self.assertEqual(list(destination.iterdir()), [archive])
            backup.restore(archive, root / 'restored')
            self.assertEqual((root / 'restored/a.md').read_text(), 'updated')

    def test_snapshot_continuous_changes_clean_up_without_prune(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / 'vault'
            vault.mkdir()
            note = vault / 'a.md'
            note.write_text('original')
            destination = root / 'backups'
            previous = backup.snapshot(vault, destination)
            previous_bytes = previous.read_bytes()
            original_write = zipfile.ZipFile.writestr
            changes = []

            def changing_write(archive, name, data, *args, **kwargs):
                result = original_write(archive, name, data, *args, **kwargs)
                if name == 'files/a.md':
                    changes.append(True)
                    note.write_text('updated' + str(len(changes)))
                return result

            with patch.object(zipfile.ZipFile, 'writestr', changing_write), patch.object(backup.time, 'sleep') as sleep, patch.object(backup, 'prune') as prune:
                with self.assertRaisesRegex(ValueError, '^source-changed-during-snapshot$'):
                    backup.snapshot(vault, destination, prune_after=True)
            self.assertEqual(len(changes), 3)
            self.assertEqual(sleep.call_count, 2)
            prune.assert_not_called()
            self.assertEqual(list(destination.iterdir()), [previous])
            self.assertEqual(previous.read_bytes(), previous_bytes)

    def test_snapshot_does_not_retry_other_failures(self):
        for error in (ValueError('hash-mismatch:a.md'), PermissionError('denied'), zipfile.BadZipFile('corrupt')):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                vault = root / 'vault'
                vault.mkdir()
                (vault / 'a.md').write_text('original')
                destination = root / 'backups'
                with patch.object(backup, 'verify', side_effect=error) as verify, patch.object(backup.time, 'sleep') as sleep, patch.object(backup, 'prune') as prune:
                    with self.assertRaises(type(error)):
                        backup.snapshot(vault, destination, prune_after=True)
                verify.assert_called_once()
                sleep.assert_not_called()
                prune.assert_not_called()
                self.assertEqual(list(destination.iterdir()), [])

    def test_dry_run_restore_rejects_archive_replaced_during_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / 'vault'
            vault.mkdir()
            note = vault / 'a.md'
            note.write_text('original')
            destination = root / 'backups'
            archive = backup.snapshot(vault, destination)
            original_sha = hashlib.sha256(archive.read_bytes()).hexdigest()
            note.write_text('replacement')
            replacement = backup.snapshot(vault, root / 'other')
            original_restore = backup.restore

            def replacing_restore(path, restored):
                count = original_restore(path, restored)
                path.write_bytes(replacement.read_bytes())
                return count

            with patch.object(backup, 'restore', replacing_restore):
                result = backup.dry_run_restore(destination, root / 'state')
            self.assertFalse(result['ok'])
            self.assertEqual(result['error'], 'archive-changed-during-restore')
            self.assertEqual(result['archive_sha256'], original_sha)
            self.assertNotEqual(result['archive_sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_prune_gfs_retention_and_dry_run(self):
        import datetime as dt
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / 'backups'
            dest.mkdir()

            now = dt.datetime(2026, 9, 6, 12, 0, 0)
            # Create backups:
            # 1. Today 12:00 (latest)
            # 2. Today 08:00 (intraday earlier, should be pruned because today 12:00 is newer)
            # 3. Yesterday (should be kept by daily)
            # 4. 3 days ago (should be kept by daily)
            # 5. 15 days ago (week 2, should be kept by weekly)
            # 6. 16 days ago (week 2, should be pruned because 15 days ago is newer in same week)
            # 7. 60 days ago (month 2, should be kept by monthly)
            # 8. 65 days ago (month 2, should be pruned because 60 days ago is newer in same month)
            files = [
                "brain-20260906-120000-latest.zip",
                "brain-20260906-080000-todayold.zip",
                "brain-20260905-120000-yesterday.zip",
                "brain-20260903-120000-3daysago.zip",
                "brain-20260822-120000-week2a.zip",
                "brain-20260821-120000-week2b.zip",
                "brain-20260708-120000-month2a.zip",
                "brain-20260703-120000-month2b.zip",
            ]
            for f in files:
                (dest / f).write_text("dummy-content", encoding="utf-8")

            # Test dry-run:
            dry_res = backup.prune(dest, keep_daily=7, keep_weekly=4, keep_monthly=6, dry_run=True, now=now)
            self.assertEqual(len(dry_res['kept']), 5)
            self.assertEqual(len(dry_res['pruned']), 3)
            self.assertTrue((dest / "brain-20260906-080000-todayold.zip").exists())

            # Test actual prune:
            res = backup.prune(dest, keep_daily=7, keep_weekly=4, keep_monthly=6, dry_run=False, now=now)
            self.assertEqual(len(res['kept']), 5)
            self.assertEqual(len(res['pruned']), 3)
            # Ensure pruned files are gone
            self.assertFalse((dest / "brain-20260906-080000-todayold.zip").exists())
            self.assertFalse((dest / "brain-20260821-120000-week2b.zip").exists())
            self.assertFalse((dest / "brain-20260703-120000-month2b.zip").exists())
            # Ensure kept files remain
            self.assertTrue((dest / "brain-20260906-120000-latest.zip").exists())
            self.assertTrue((dest / "brain-20260905-120000-yesterday.zip").exists())
            self.assertTrue((dest / "brain-20260903-120000-3daysago.zip").exists())
            self.assertTrue((dest / "brain-20260822-120000-week2a.zip").exists())
            self.assertTrue((dest / "brain-20260708-120000-month2a.zip").exists())

    def test_disk_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            info = backup.disk_guard(folder)
            self.assertIn('free_mb', info)
            self.assertIn('total_mb', info)
            self.assertIn('low_space', info)
            self.assertGreater(info['total_mb'], 0)

    def test_dry_run_restore_success(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / 'vault'
            vault.mkdir()
            (vault / 'not.md').write_text('icerik', encoding='utf-8')
            backups = root / 'backups'
            archive = backup.snapshot(vault, backups)
            state = root / 'state'
            result = backup.dry_run_restore(backups, state)
            self.assertTrue(result['ok'])
            self.assertEqual(result['files'], 1)
            self.assertEqual(result['archive'], archive.name)
            stored = json.loads((state / 'restore-test.json').read_text(encoding='utf-8'))
            self.assertEqual(stored, result)
            self.assertEqual(result['archive_sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_dry_run_restore_corrupt_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            backups = root / 'backups'
            backups.mkdir()
            (backups / 'brain-20260925-120000-bad.zip').write_bytes(b'bozuk-icerik')
            state = root / 'state'
            result = backup.dry_run_restore(backups, state)
            self.assertFalse(result['ok'])
            self.assertEqual(result['files'], 0)
            self.assertTrue((state / 'restore-test.json').is_file())

    def test_dry_run_restore_no_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = root / 'state'
            result = backup.dry_run_restore(root / 'yok', state)
            self.assertFalse(result['ok'])
            self.assertIsNone(result['archive'])


if __name__ == '__main__':
    unittest.main()
