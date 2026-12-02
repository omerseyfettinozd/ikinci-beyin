#!/usr/bin/env python3
"""Auto-triage and process raw notes dropped into 📥 000-Inbox/Dump/."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]
INBOX_DUMP = VAULT / "📥 000-Inbox" / "Dump"
ARCHIVE_DIR = VAULT / "📦 900-Archive" / "Inbox-Processed"
DAILY_DIR = VAULT / "daily"
PROJECTS_DIR = VAULT / "300-Projects"
KNOWLEDGE_DIR = VAULT / "500-Knowledge"

TASK_RE = re.compile(r"^\s*[-*+]\s+\[\s*\]\s*(.+?)$", re.IGNORECASE)
QUESTION_RE = re.compile(r"^\s*[-*+]\s+\[soru\]\s*(.+?)$", re.IGNORECASE)
TODO_PREFIX_RE = re.compile(r"^\s*(?:TODO|YAPILACAK)\s*[:：]\s*(.+?)$", re.IGNORECASE)
QUESTION_PREFIX_RE = re.compile(r"^\s*(?:SORU|QUESTION)\s*[:：]\s*(.+?)$", re.IGNORECASE)


import tempfile
from _portalock import exclusive, lock_path_for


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


def ensure_daily_headings(daily_path: Path) -> str:
    if not daily_path.exists():
        today = dt.date.today().isoformat()
        try:
            from _config import make_frontmatter
            fm = make_frontmatter(today, "daily-log", tags=["daily"]).strip()
        except ImportError:
            fm = f"---\ntitle: \"{today}\"\ncreated: {today}\ntype: daily-log\n---"
        return (
            f"{fm}\n\n"
            f"# Günlük: {today}\n\n## Alınan Kararlar\n\n## Yapılacaklar\n\n## Açık Sorular\n"
        )
    return daily_path.read_text(encoding="utf-8")


def append_to_daily_section(daily_path: Path, section_name: str, items: list[str]) -> None:
    if not items:
        return

    lock_file = lock_path_for(daily_path)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("a+b") as lock_handle:
        with exclusive(lock_handle):
            content = ensure_daily_headings(daily_path)
            pattern = rf"(##\s+{re.escape(section_name)}\s*\n)"
            match = re.search(pattern, content, re.IGNORECASE)
            lines_to_add = "\n".join(f"- {item}" for item in items) + "\n"
            if match:
                idx = match.end()
                new_content = content[:idx] + lines_to_add + content[idx:]
            else:
                new_content = content.rstrip() + f"\n\n## {section_name}\n" + lines_to_add
            _atomic_write(daily_path, new_content)


def process_inbox(vault: Path = VAULT) -> dict:
    dump_dir = vault / "📥 000-Inbox" / "Dump"
    archive_dir = vault / "📦 900-Archive" / "Inbox-Processed"
    daily_dir = vault / "daily"
    projects_dir = vault / "300-Projects"
    knowledge_dir = vault / "500-Knowledge"

    today_str = dt.date.today().isoformat()
    daily_file = daily_dir / f"{today_str}.md"

    if not dump_dir.is_dir():
        return {"processed": 0, "tasks": 0, "questions": 0, "filed_notes": 0}

    files = [f for f in sorted(dump_dir.iterdir()) if f.is_file() and not f.name.startswith(".") and f.name != ".gitkeep"]
    if not files:
        return {"processed": 0, "tasks": 0, "questions": 0, "filed_notes": 0}

    archive_dir.mkdir(parents=True, exist_ok=True)
    total_tasks = 0
    total_questions = 0
    total_filed = 0

    for file_path in files:
        try:
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        tasks = []
        questions = []
        remaining_lines = []

        for line in raw_text.splitlines():
            stripped = line.strip()
            q_match = QUESTION_RE.match(stripped) or QUESTION_PREFIX_RE.match(stripped)
            if q_match:
                questions.append(q_match.group(1).strip())
                continue

            t_match = TASK_RE.match(stripped) or TODO_PREFIX_RE.match(stripped)
            if t_match:
                tasks.append(t_match.group(1).strip())
                continue

            if stripped.endswith("?") and (stripped.startswith("- ") or stripped.startswith("* ")):
                questions.append(stripped.lstrip("-* ").strip())
                continue

            remaining_lines.append(line)

        # Route extracted tasks and questions into today's daily log
        if tasks:
            append_to_daily_section(daily_file, "Yapılacaklar", tasks)
            total_tasks += len(tasks)

        if questions:
            append_to_daily_section(daily_file, "Açık Sorular", [f"[soru] {q}" for q in questions])
            total_questions += len(questions)

        body_text = "\n".join(remaining_lines).strip()
        # If there is substantive body content left (> 30 characters), file it into Knowledge or Projects
        if len(body_text) > 30:
            target_dir = projects_dir if any(k in body_text.casefold() for k in ["rowl", "engine", "proje", "project"]) else knowledge_dir
            title = file_path.stem.replace("-", " ").replace("_", " ").title()
            target_name = file_path.stem + ".md" if not file_path.name.endswith(".md") else file_path.name
            target_file = target_dir / target_name

            # Ensure unique filename
            counter = 1
            while target_file.exists():
                target_file = target_dir / f"{file_path.stem}-{counter}.md"
                counter += 1

            try:
                from _config import make_frontmatter
                fm = make_frontmatter(
                    title,
                    "project-note" if target_dir == projects_dir else "knowledge-note",
                    tags=["inbox-processed"],
                )
                note_content = f"{fm}\n# {title}\n\n{body_text}\n"
            except ImportError:
                note_content = (
                    f"---\ntitle: \"{title}\"\ncreated: {today_str}\nmodified: {today_str}\n"
                    f"type: {'project-note' if target_dir == projects_dir else 'knowledge-note'}\n"
                    f"tags: [inbox-processed]\n---\n\n"
                    f"# {title}\n\n{body_text}\n"
                )
            _atomic_write(target_file, note_content)
            total_filed += 1

        # Move processed file to archive with timestamp
        timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        archived_name = f"{timestamp}-{file_path.name}"
        shutil.move(str(file_path), str(archive_dir / archived_name))

    return {
        "processed": len(files),
        "tasks": total_tasks,
        "questions": total_questions,
        "filed_notes": total_filed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    res = process_inbox(VAULT)
    if not args.quiet:
        print(f"Inbox triage completed: {res['processed']} files processed, {res['tasks']} tasks, {res['questions']} questions, {res['filed_notes']} notes filed.")


if __name__ == "__main__":
    main()
