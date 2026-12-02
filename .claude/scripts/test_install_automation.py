import unittest
from pathlib import Path
import install_automation


class InstallerTests(unittest.TestCase):
    def test_units_follow_relocated_vault_and_quote_spaces(self):
        result = install_automation.units(Path('/tmp/Yeni Beyin'), Path('/usr/bin/python3'))
        service = result['ikinci-beyin-maintenance.service']
        self.assertIn('WorkingDirectory=/tmp/Yeni Beyin', service)
        self.assertIn('"/tmp/Yeni Beyin/.claude/scripts/memory_maintain.py"', service)
        self.assertEqual(set(result), {
            'ikinci-beyin-maintenance.service', 'ikinci-beyin-maintenance.timer',
            'ikinci-beyin-backup.service', 'ikinci-beyin-backup.timer',
            'ikinci-beyin-briefing.service', 'ikinci-beyin-briefing.timer',
        'ikinci-beyin-uzak-yedek.service', 'ikinci-beyin-uzak-yedek.timer'
        })

    def test_atomic_write_utf8_turkish(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "turkish-unit.service"
            content = "[Unit]\nDescription=Örnek Yazar Türkçe Testi şçöğüIİ\n"
            install_automation.atomic_write(target, content)
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_text(encoding="utf-8"), content)


if __name__ == '__main__':
    unittest.main()
