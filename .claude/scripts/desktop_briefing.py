#!/usr/bin/env python3
"""Send a desktop morning briefing notification to the user."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import subprocess
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]
LAST_SESSION_PATH = VAULT / "🔮 850-Companion" / "Last-Session.md"
ACTION_QUEUE_PATH = VAULT / "🔮 850-Companion" / "Action-Queue.md"
AUTO_STATUS_PATH = VAULT / "🎯 100-Command-Center" / "Auto-Status.md"


def get_last_session_summary() -> str:
    if not LAST_SESSION_PATH.exists():
        return "Önceki oturum kaydı bulunamadı."
    content = LAST_SESSION_PATH.read_text(encoding="utf-8", errors="replace")
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("- **") or line.startswith("1."):
            cleaned = re.sub(r"[*`]", "", line).lstrip("0123456789.- ")
            if len(cleaned) > 15:
                return cleaned[:120]
    return "Sistem sağlıklı ve güncel."


def get_open_tasks_count() -> int:
    if not ACTION_QUEUE_PATH.exists():
        return 0
    count = 0
    for line in ACTION_QUEUE_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().startswith("- [ ]"):
            count += 1
    return count


def build_briefing_message() -> tuple[str, str]:
    now = dt.datetime.now()
    hour = now.hour
    greeting = "Günaydın" if hour < 12 else ("İyi günler" if hour < 18 else "İyi akşamlar")
    last_action = get_last_session_summary()
    open_tasks = get_open_tasks_count()

    title = "🧠 İkinci Beyin İkinci Beyin"
    task_str = f"{open_tasks} açık görev bekliyor." if open_tasks > 0 else "Tüm açık görevler tamamlandı."
    body = f"{greeting}!\nSon durum: {last_action}\nBugün: {task_str}"
    return title, body


def _run_notifier(binary: str, args: list[str]) -> bool:
    if not shutil.which(binary):
        return False
    try:
        subprocess.run([binary, *args], check=False, timeout=5)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def send_notification(title: str, body: str) -> bool:
    if _run_notifier("notify-send", ["-a", "İkinci Beyin", "-u", "normal", "-t", "8000", title, body]):
        return True
    if _run_notifier("kdialog", ["--passivepopup", body, "10", "--title", title]):
        return True
    if _run_notifier("zenity", ["--notification", "--text", f"{title}\n{body}"]):
        return True
    return _run_notifier("logger", ["-t", "ikinci-beyin-briefing", f"{title}: {body}"])


def mirror_to_auto_status(title: str, body: str, delivered: bool) -> None:
    """Brifing kanitini Auto-Status.md sonuna aynala.

    maintain render_status dosyayi bastan yazdiginda bu bolumu korur
    (## Brifing aynasi basligi aranir), boylece ayna kaybolmaz.
    """
    try:
        AUTO_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        flat = " | ".join(body.splitlines())
        sonuc = "gosterildi" if delivered else "yedek-kanal"
        line = f"- {stamp} brifing: {flat[:160]} ({sonuc})"
        if AUTO_STATUS_PATH.exists():
            content = AUTO_STATUS_PATH.read_text(encoding="utf-8", errors="replace")
        else:
            content = ""
        if "## Brifing aynası" not in content:
            if content and not content.endswith("\n"):
                content += "\n"
            content += "\n## Brifing aynası\n\n"
        elif not content.endswith("\n"):
            content += "\n"
        content += line + "\n"
        AUTO_STATUS_PATH.write_text(content, encoding="utf-8")
    except OSError:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print-only", action="store_true", help="Print message to console without desktop notify")
    args = parser.parse_args()

    title, body = build_briefing_message()
    if args.print_only:
        print(f"[{title}]\n{body}")
        return 0

    sent = send_notification(title, body)
    mirror_to_auto_status(title, body, sent)
    if sent:
        print("Desktop briefing sent successfully.")
    else:
        print(f"[{title}]\n{body}\n(Desktop notification tool not available, printed to console)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
