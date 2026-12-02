#!/usr/bin/env python3
"""Install this vault's Linux user timers using its current absolute path."""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]


def quote(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'


def units(vault, python):
    common = '[Service]\nType=oneshot\nWorkingDirectory={vault}\nExecStart={python} {script}'.format
    maintenance = common(vault=str(vault), python=quote(python),
                         script=quote(vault / '.claude/scripts/memory_maintain.py') + ' --quiet')
    backup = common(vault=str(vault), python=quote(python),
                    script=quote(vault / '.claude/scripts/memory_backup.py') + ' create --prune')
    briefing = common(vault=str(vault), python=quote(python),
                      script=quote(vault / '.claude/scripts/desktop_briefing.py'))
    hardening = '\nTimeoutStartSec={timeout}\nUMask=0077\nNoNewPrivileges=true\n'
    uzak = ('[Service]\nType=oneshot\nWorkingDirectory={vault}\nExecStart=/usr/bin/env bash {script}\n'
            '').format(vault=str(vault), script=quote(vault / '.makine/otomatik-yedek.sh'))
    return {
        'ikinci-beyin-maintenance.service': '[Unit]\nDescription=İkinci Beyin local memory queue maintenance\n\n' + maintenance + hardening.format(timeout=60),
        'ikinci-beyin-maintenance.timer': '[Unit]\nDescription=Refresh İkinci Beyin memory queues every 15 minutes\n\n[Timer]\nOnCalendar=*:0/15\nPersistent=true\nAccuracySec=30s\nUnit=ikinci-beyin-maintenance.service\n\n[Install]\nWantedBy=timers.target\n',
        'ikinci-beyin-backup.service': '[Unit]\nDescription=İkinci Beyin verified local memory backup\n\n' + backup + hardening.format(timeout=120),
        'ikinci-beyin-backup.timer': '[Unit]\nDescription=Daily İkinci Beyin local backup\n\n[Timer]\nOnCalendar=*-*-* 21:00:00\nPersistent=true\nUnit=ikinci-beyin-backup.service\n\n[Install]\nWantedBy=timers.target\n',
        'ikinci-beyin-uzak-yedek.service': '[Unit]\nDescription=İkinci Beyin gizli GitHub yedegi (yedek/otomatik dali)\nAfter=network-online.target\n\n' + uzak + 'TimeoutStartSec=600\nUMask=0077\n',
        'ikinci-beyin-uzak-yedek.timer': '[Unit]\nDescription=Gunluk İkinci Beyin uzak yedek\n\n[Timer]\nOnCalendar=*-*-* 21:30:00\nPersistent=true\nRandomizedDelaySec=10m\nUnit=ikinci-beyin-uzak-yedek.service\n\n[Install]\nWantedBy=timers.target\n',
        'ikinci-beyin-briefing.service': '[Unit]\nDescription=İkinci Beyin morning desktop briefing\n\n' + briefing + '\nEnvironment=DISPLAY=:0\nEnvironment=XDG_RUNTIME_DIR=/run/user/%U\n# Wayland ortami icin: Environment=WAYLAND_DISPLAY=wayland-0\nTimeoutStartSec=30\n',
        'ikinci-beyin-briefing.timer': '[Unit]\nDescription=Daily İkinci Beyin morning briefing\n\n[Timer]\nOnCalendar=*-*-* 09:00:00\nPersistent=true\nUnit=ikinci-beyin-briefing.service\n\n[Install]\nWantedBy=timers.target\n',
    }


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def install(vault=VAULT):
    if os.name != 'posix' or not Path('/run/systemd/system').exists():
        raise RuntimeError('systemd-user-unavailable')
    python = Path(shutil.which('python3') or '')
    if not python.is_file():
        raise RuntimeError('python3-unavailable')
    destination = Path.home() / '.config/systemd/user'
    for name, content in units(vault.resolve(), python.resolve()).items():
        atomic_write(destination / name, content)
    gemini_config = Path.home() / '.gemini/config'
    if gemini_config.is_dir():
        hooks_link = gemini_config / 'hooks.json'
        target = vault.resolve() / '.agents/hooks.json'
        if target.is_file() and (not hooks_link.exists() or hooks_link.is_symlink()):
            hooks_link.unlink(missing_ok=True)
            hooks_link.symlink_to(target)
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', '--user', 'enable', '--now',
                    'ikinci-beyin-maintenance.timer', 'ikinci-beyin-backup.timer', 'ikinci-beyin-briefing.timer',
                    'ikinci-beyin-uzak-yedek.timer'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    args = parser.parse_args()
    if not args.install:
        parser.error('--install is required')
    install()
    print('İkinci Beyin timers installed for:', VAULT)


if __name__ == '__main__':
    main()
