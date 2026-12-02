#!/usr/bin/env python3
"""Goal Lifecycle & Objective Tracker for İkinci Beyin Second Brain.

Allows AI agents and users to set active goals (/goal), track progress,
and mark goals completed (/goal complete) to ensure zero context loss
and clear stopping conditions.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
import _portalock

VAULT = Path(__file__).resolve().parents[2]
STATE_DIR = VAULT / ".claude" / "scripts" / ".state"
ACTIVE_GOAL_JSON = STATE_DIR / "active-goal.json"
GOAL_HISTORY_JSON = STATE_DIR / "goal-history.json"
GOALS_MD = VAULT / "🎯 100-Command-Center" / "Goals.md"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


try:
    from _config import now_iso
except ImportError:
    def now_iso() -> str:
        return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _load_history(history_file: Path) -> list[dict[str, Any]]:
    """Load goal history from JSON, backing up corrupted files with .corrupt.json."""
    if not history_file.is_file():
        return []
    try:
        data = json.loads(history_file.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        logging.error("goal-history.json is not a list: %r", type(data))
    except Exception as e:
        logging.error("Failed to read goal history: %s", e, exc_info=True)
    try:
        corrupt_backup = history_file.with_suffix(".corrupt.json")
        shutil.copy(history_file, corrupt_backup)
        _atomic_write(history_file, "[]\n")
        logging.warning("goal-history.json okunamadı, .corrupt.json olarak yedeklendi.")
    except Exception:
        logging.error("Failed to backup corrupt goal history file", exc_info=True)
    return []


def archive_goal_record(goal_data: dict[str, Any], vault: Path = VAULT) -> Path:
    """Kapanan hedefi dosya arsivine yazar, history.json degismez."""
    goal_id = str(goal_data.get("id") or "hedef")
    archive_dir = vault / "📦 900-Archive" / "goals"
    archive_dir.mkdir(parents=True, exist_ok=True)
    path = archive_dir / f"{goal_id}.md"
    created = goal_data.get("created_at") or ""
    completed = goal_data.get("completed_at") or ""
    content = "\n".join([
        "---",
        f"title: {goal_data.get('objective', 'Hedef')}",
        f"id: {goal_id}",
        f"status: {goal_data.get('status', '')}",
        f"project: {goal_data.get('project', 'General')}",
        f"created: {created}",
        f"completed: {completed}",
        "type: archived-goal",
        "tags: [goals, archive]",
        "---",
        "",
        f"# {goal_data.get('objective', 'Hedef')}",
        "",
        f"- Proje: {goal_data.get('project', 'General')}",
        f"- Olcut: {goal_data.get('criteria') or 'Belirtilmemis.'}",
        f"- Sonuc: {goal_data.get('summary') or 'Ozet yok.'}",
        "",
    ])
    _atomic_write(path, content)
    return path


def get_active_goal(vault: Path = VAULT) -> dict[str, Any] | None:
    """Read currently active goal if any."""
    active_path = vault / ".claude" / "scripts" / ".state" / "active-goal.json"
    if active_path.is_file():
        try:
            data = json.loads(active_path.read_text(encoding="utf-8"))
            if data and data.get("status") in {"ACTIVE", "IN_PROGRESS"}:
                return data
        except Exception:
            logging.error("Failed to read active goal file", exc_info=True)
    return None


def set_active_goal(
    objective: str,
    target_criteria: str = "",
    project: str = "General",
    vault: Path = VAULT,
) -> dict[str, Any]:
    """Register a new active goal, safely archiving any previous active goal as SUPERSEDED."""
    clean_obj = objective.strip()
    if not clean_obj:
        raise ValueError("Goal objective cannot be empty.")

    state_dir = vault / ".claude" / "scripts" / ".state"
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_file = state_dir / "goal.lock"

    now = now_iso()
    goal_id = hashlib.sha256(f"{clean_obj}:{now}".encode()).hexdigest()[:12]

    # Auto-detect project if default General
    resolved_proj = project.strip() if project and project.strip() != "General" else "General"
    if resolved_proj == "General":
        try:
            import ai_context
            detected = ai_context.detect_active_project(vault)
            if detected and detected not in {"General", "Second Brain", "İkinci Beyin"}:
                resolved_proj = detected
        except Exception:
            logging.error("Failed to auto-detect active project", exc_info=True)

    goal_data = {
        "id": goal_id,
        "objective": clean_obj,
        "criteria": target_criteria.strip(),
        "project": resolved_proj,
        "status": "IN_PROGRESS",
        "created_at": now,
        "completed_at": None,
        "summary": "",
    }

    with lock_file.open("a+b") as lock_handle:
        with _portalock.exclusive(lock_handle):
            active_file = state_dir / "active-goal.json"
            history_file = state_dir / "goal-history.json"

            # Archive existing active goal if present so context is never lost
            if active_file.is_file():
                try:
                    old_goal = json.loads(active_file.read_text(encoding="utf-8"))
                    if old_goal and old_goal.get("status") in {"ACTIVE", "IN_PROGRESS"}:
                        old_goal["status"] = "SUPERSEDED"
                        old_goal["completed_at"] = now
                        old_goal["summary"] = f"Yeni hedef [{goal_id}] tarafından devralındı."
                        history = _load_history(history_file)
                        history.insert(0, old_goal)
                        _atomic_write(history_file, json.dumps(history[:50], ensure_ascii=False, indent=2) + "\n")
                        try:
                            archive_goal_record(old_goal, vault)
                        except Exception:
                            logging.error("Failed to write goal archive file", exc_info=True)
                except Exception:
                    logging.error("Failed to archive previous active goal", exc_info=True)

            _atomic_write(active_file, json.dumps(goal_data, ensure_ascii=False, indent=2) + "\n")
            render_goals_markdown(vault)

    return goal_data


def complete_active_goal(summary: str = "Görev başarıyla tamamlandı.", vault: Path = VAULT) -> dict[str, Any] | None:
    """Complete and archive active goal."""
    state_dir = vault / ".claude" / "scripts" / ".state"
    active_file = state_dir / "active-goal.json"
    history_file = state_dir / "goal-history.json"
    lock_file = state_dir / "goal.lock"

    if not active_file.is_file():
        return None

    clean_summary = summary.strip() if summary and summary.strip() else "Görev başarıyla tamamlandı."

    with lock_file.open("a+b") as lock_handle:
        with _portalock.exclusive(lock_handle):
            try:
                goal_data = json.loads(active_file.read_text(encoding="utf-8"))
            except Exception:
                logging.error("Failed to parse active goal file", exc_info=True)
                return None

            now = now_iso()
            goal_data["status"] = "COMPLETED"
            goal_data["completed_at"] = now
            goal_data["summary"] = clean_summary

            # Load history
            history = _load_history(history_file)
            history.insert(0, goal_data)
            # Keep last 50 goals
            history = history[:50]

            _atomic_write(history_file, json.dumps(history, ensure_ascii=False, indent=2) + "\n")
            try:
                archive_goal_record(goal_data, vault)
            except Exception:
                logging.error("Failed to write goal archive file", exc_info=True)
            # Clear active goal file
            try:
                active_file.unlink()
            except FileNotFoundError:
                pass

            render_goals_markdown(vault)

    return goal_data


def clear_active_goal(reason: str = "İptal edildi.", vault: Path = VAULT) -> bool:
    """Archive and clear active goal as CANCELLED to preserve history."""
    state_dir = vault / ".claude" / "scripts" / ".state"
    active_file = state_dir / "active-goal.json"
    history_file = state_dir / "goal-history.json"
    lock_file = state_dir / "goal.lock"

    if not active_file.is_file():
        return False

    with lock_file.open("a+b") as lock_handle:
        with _portalock.exclusive(lock_handle):
            try:
                goal_data = json.loads(active_file.read_text(encoding="utf-8"))
                now = now_iso()
                goal_data["status"] = "CANCELLED"
                goal_data["completed_at"] = now
                goal_data["summary"] = reason.strip() or "İptal edildi."

                history = _load_history(history_file)
                history.insert(0, goal_data)
                _atomic_write(history_file, json.dumps(history[:50], ensure_ascii=False, indent=2) + "\n")
                try:
                    archive_goal_record(goal_data, vault)
                except Exception:
                    logging.error("Failed to write goal archive file", exc_info=True)
            except Exception:
                logging.error("Failed to archive cancelled goal", exc_info=True)

            try:
                active_file.unlink()
            except FileNotFoundError:
                pass
            render_goals_markdown(vault)
    return True


def render_goals_markdown(vault: Path = VAULT) -> str:
    """Render goals dashboard in 100-Command-Center/Goals.md."""
    state_dir = vault / ".claude" / "scripts" / ".state"
    active = get_active_goal(vault)
    history_file = state_dir / "goal-history.json"
    history = _load_history(history_file)

    today = dt.date.today().isoformat()
    lines = [
        "---",
        "title: Hedef ve Görev Takibi (Goals)",
        f"updated: {today}",
        "type: generated-dashboard",
        "status: active",
        "tags: [command-center, goals, status]",
        "---",
        "",
        "# 🎯 Hedef ve Görev Takibi (Goals)",
        "",
        "> Bu sayfa `.claude/scripts/goal.py` ve `/goal` komutları ile otonom yönetilir.",
        "",
        "## 🟢 Aktif Hedef (Active Goal)",
        "",
    ]

    if active:
        lines.extend([
            f"- **Hedef:** `{active['objective']}`",
            f"- **Proje:** `{active.get('project', 'General')}`",
            f"- **Başlangıç:** `{active['created_at']}`",
            f"- **Hedef Kriteri:** {active.get('criteria') or 'Tamamlanana kadar devam et.'}",
            "",
            "> ⚡ *Ajan talimatı: Oturumdaki tüm aksiyonlar bu hedefi tamamlamaya yöneliktir.*",
            "> *Tamamlandığında `python3 .claude/scripts/goal.py complete \"özet\"` çalıştırın.*",
            "",
        ])
    else:
        lines.extend([
            "- Şu anda tanımlanmış aktif hedef bulunmuyor.",
            "- Yeni hedef başlatmak için: `python3 .claude/scripts/goal.py set \"Hedef tanımı\"`",
            "",
        ])

    lines.extend([
        "## 🏁 Son Tamamlanan ve Arşivlenen Hedefler",
        "",
    ])

    if history:
        for g in history[:10]:
            status_tag = "[x]" if g.get("status") == "COMPLETED" else "[-]"
            note = g.get("summary", "Tamamlandı.")
            lines.append(
                f"- {status_tag} **[{g.get('completed_at', '')[:10]}]** `{g['objective']}` ({g.get('project', 'General')})  \n"
                f"  *Durum:* {g.get('status', 'COMPLETED')} | *Sonuç:* {note}"
            )
    else:
        lines.append("- Henüz tamamlanmış hedef kaydı yok.")

    lines.append("")
    md_content = "\n".join(lines)
    goals_md_path = vault / "🎯 100-Command-Center" / "Goals.md"
    _atomic_write(goals_md_path, md_content)
    return md_content


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")

    # set
    p_set = subparsers.add_parser("set", help="Set active goal")
    p_set.add_argument("objective", help="Goal objective")
    p_set.add_argument("--criteria", default="", help="Success criteria")
    p_set.add_argument("--project", default="General", help="Associated project")

    # complete
    p_complete = subparsers.add_parser("complete", help="Complete active goal")
    p_complete.add_argument("summary", nargs="?", default="Görev başarıyla tamamlandı.", help="Summary of achievements")

    # status
    subparsers.add_parser("status", help="Print current active goal")

    # clear
    p_clear = subparsers.add_parser("clear", help="Clear active goal")
    p_clear.add_argument("--reason", default="İptal edildi.", help="Reason for cancellation")

    # list
    subparsers.add_parser("list", help="List recent goals")

    args = parser.parse_args(argv)

    # Default to status if no command given
    cmd = args.command or "status"

    if cmd == "set":
        g = set_active_goal(args.objective, args.criteria, args.project)
        print(f"Active goal set [{g['id']}]: {g['objective']} (Project: {g['project']})")

    elif cmd == "complete":
        res = complete_active_goal(args.summary)
        if res:
            print(f"Completed goal [{res['id']}]: {res['objective']}")
            print(f"Summary: {res['summary']}")
        else:
            print("No active goal to complete.")

    elif cmd == "status":
        active = get_active_goal()
        if active:
            print(f"ACTIVE GOAL [{active['id']}]: {active['objective']}")
            print(f"Project: {active.get('project', 'General')}")
            print(f"Started: {active['created_at']}")
            if active.get("criteria"):
                print(f"Criteria: {active['criteria']}")
        else:
            print("No active goal.")

    elif cmd == "clear":
        if clear_active_goal(reason=getattr(args, "reason", "İptal edildi.")):
            print("Active goal cleared and archived as CANCELLED.")
        else:
            print("No active goal was present.")

    elif cmd == "list":
        active = get_active_goal()
        print("=== ACTIVE GOAL ===")
        print(active["objective"] if active else "None")
        print("\n=== GOALS DASHBOARD ===")
        print(render_goals_markdown())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
