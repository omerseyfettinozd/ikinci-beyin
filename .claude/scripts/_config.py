"""Central configuration and shared helpers for the Avenox Beyin engine.

All vault-wide constants live here so scripts import them from one place
instead of redefining ``VAULT = Path(__file__).resolve().parents[2]`` everywhere.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = VAULT / ".claude" / "scripts"
STATE_DIR = SCRIPTS_DIR / ".state"
COMPANION_DIR = VAULT / "🔮 850-Companion"
DAILY_DIR = VAULT / "daily"
PROJECTS_DIR = VAULT / "300-Projects"
KNOWLEDGE_DIR = VAULT / "500-Knowledge"
INBOX_DIR = VAULT / "📥 000-Inbox"
ARCHIVE_DIR = VAULT / "📦 900-Archive"
COMMAND_CENTER_DIR = VAULT / "🎯 100-Command-Center"

# Arsiv canli dokuman degildir. Icerigi degistirilmez, guncellenmez, aramaya
# girmez ve not sayimina girmez. Kural **tek yerde** yazilidir; vault'u tarayan
# her yuzey bunu kullanir, kendi `SKIP_DIRS` kopyasini degil. 2026-09-26'da
# `vault_healer.py` bu kurali bilmedigi icin arsivlenmis notlari
# `lint_frontmatter(fix=True)` ile yeniden yaziyordu.
ARCHIVE_DIR_NAME = ARCHIVE_DIR.name

# Directories to skip when scanning the vault
SKIP_DIRS = frozenset({
    ".git", ".obsidian", ".claude", ".state", "__pycache__",
    "node_modules", ".venv", "venv", ".makine", "Veri-Cek",
})

# Vault taramasinda gecilecek dizinler: SKIP_DIRS + arsiv.
VAULT_SCAN_SKIP_DIRS = SKIP_DIRS | {ARCHIVE_DIR_NAME}


def is_archived(path: Path, vault: Path | None = None) -> bool:
    """Yol arsiv altinda mi.

    Karsilastirma ada degil **yola** bakar: `900-Archive` adiyla baslayan
    baska bir dizin (ornegin `300-Projects/900-Archive-bakim`) yine
    arsiv sayilmaz, ama tam eslesen bir yol her derinlikte yakalanir.
    """
    root = vault or VAULT
    try:
        relative = Path(path).resolve().relative_to(Path(root).resolve())
    except (ValueError, OSError):
        return False
    return ARCHIVE_DIR_NAME in relative.parts


def now_iso(timespec: str = "seconds") -> str:
    """Return the current time as a timezone-aware ISO 8601 string.

    Every script that needs a timestamp should call this instead of
    ``datetime.now().isoformat()`` to guarantee consistent timezone handling.
    """
    return dt.datetime.now().astimezone().isoformat(timespec=timespec)


def make_frontmatter(
    title: str,
    note_type: str = "note",
    *,
    tags: list[str] | None = None,
    created: str | None = None,
    extra: dict[str, str] | None = None,
) -> str:
    """Build a standardised YAML frontmatter block.

    Uses ``created`` and ``modified`` as canonical date fields.
    """
    today = dt.date.today().isoformat()
    created_date = created or today
    safe_title = title.replace('"', '\\"')
    tags_str = "[" + ", ".join(tags or ["note"]) + "]"
    lines = [
        "---",
        f'title: "{safe_title}"',
        f"created: {created_date}",
        f"modified: {today}",
        f"type: {note_type}",
        f"tags: {tags_str}",
    ]
    if extra:
        standard_keys = {"title", "created", "modified", "type", "tags"}
        for k, v in extra.items():
            if k not in standard_keys:
                lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines) + "\n"
