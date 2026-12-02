#!/usr/bin/env python3
"""Heal and refactor Obsidian vault wikilinks and YAML frontmatter."""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import os
import posixpath
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from _config import ARCHIVE_DIR_NAME
from _portalock import exclusive, lock_path_for

VAULT = Path(__file__).resolve().parents[2]
# Arsiv canli dokuman degildir ve **degistirilmez**. Kural `_config.py`de
# tek yerde yazilidir; burada kopya degil, o kaynak kullanilir. 2026-09-26'da
# bu dosya `lint_frontmatter(fix=True)` ve `refactor_link` ile arsivlenmis
# notlari yeniden yaziyordu: kaldirilan kavramin govdesi, emekliye ayrildigi
# andaki haliyle degil, sonradan normalize edilmis haliyle duruyordu.
SKIP_DIRS = {
    ".git",
    ".claude",
    ".obsidian",
    "node_modules",
    ".state",
    "__pycache__",
    "bin",
    "obj",
    "build",
} | {ARCHIVE_DIR_NAME}
SKIP_FILES = {
    "CLAUDE.md",
    "README.md",
    "AGENTS.md",
    "GEMINI.md",
    "MUSE.md",
    "MEMORY.md",
    "SETUP.md",
    "SETUP-WINDOWS.md",
    "SETUP-ANTIGRAVITY.md",
}

WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def normalize_key(value: str) -> str:
    value = unquote(value).replace("\\", "/").strip().lstrip("/")
    value = unicodedata.normalize("NFC", value)
    if value.lower().endswith(".md"):
        value = value[:-3]
    return value.casefold()


def get_markdown_files(vault: Path) -> list[Path]:
    notes: list[Path] = []
    for root, dirs, files in os.walk(vault, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (Path(root) / d).is_symlink()]
        for f in sorted(files):
            if f.endswith(".md"):
                path = Path(root) / f
                if not path.is_symlink():
                    notes.append(path)
    return notes


def atomic_write(path: Path, text: str) -> None:
    if path.is_symlink():
        raise ValueError(f"unsafe-output-symlink:{path.name}")
    if path.exists() and path.read_text(encoding="utf-8", errors="replace") == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            os.chmod(name, mode)
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def refactor_link_in_text(text: str, old_target: str, new_target: str) -> tuple[str, int]:
    old_norm = normalize_key(old_target)
    clean_new = new_target[:-3] if new_target.lower().endswith(".md") else new_target
    lines = text.splitlines(keepends=True)
    out_lines = []
    fence_char = None
    count = 0

    for line in lines:
        m = FENCE_RE.match(line)
        if m:
            token = m.group(1)[0]
            if fence_char is None:
                fence_char = token
            elif token == fence_char:
                fence_char = None
            out_lines.append(line)
            continue

        if fence_char is not None:
            out_lines.append(line)
            continue

        def repl(match: re.Match) -> str:
            nonlocal count
            raw = match.group(1)
            parts = raw.split("|", 1)
            target_full = parts[0]
            alias_part = ("|" + parts[1]) if len(parts) > 1 else ""

            anchor_match = re.search(r"([#^].*)$", target_full)
            anchor = anchor_match.group(1) if anchor_match else ""
            base_target = target_full[:len(target_full) - len(anchor)].strip()

            if normalize_key(base_target) == old_norm:
                count += 1
                return f"[[{clean_new}{anchor}{alias_part}]]"
            return match.group(0)

        out_lines.append(WIKILINK_RE.sub(repl, line))

    return "".join(out_lines), count


def refactor_link(vault: Path, old_target: str, new_target: str, dry_run: bool = False) -> list[tuple[Path, int]]:
    vault = vault.resolve()
    results = []
    for note in get_markdown_files(vault):
        try:
            content = note.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        new_content, count = refactor_link_in_text(content, old_target, new_target)
        if count > 0:
            rel = note.relative_to(vault)
            results.append((rel, count))
            if not dry_run:
                atomic_write(note, new_content)
    return results


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def parse_simple_yaml(yaml_text: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    current_key = None
    for line in yaml_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Detect a list item belonging to the current key
        if stripped.startswith("-") and current_key is not None:
            val = _strip_quotes(stripped[1:].strip())
            existing = fields.get(current_key)
            if isinstance(existing, list):
                fields[current_key].append(val)
            elif existing:
                # Scalar was set but now we see list items — convert
                fields[current_key] = [existing, val]
            else:
                fields[current_key] = [val]
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            current_key = k.strip().casefold()
            val = v.strip()
            if val:
                # Handle inline bracket lists like [a, b, c]
                if val.startswith("[") and val.endswith("]"):
                    inner = val[1:-1]
                    items = [_strip_quotes(item) for item in inner.split(",") if item.strip()]
                    fields[current_key] = items
                else:
                    fields[current_key] = _strip_quotes(val)
            else:
                # Empty value after colon — expect list items on next lines
                fields[current_key] = []
        else:
            # Line with no colon and not a list item — reset context
            current_key = None
    return fields


def infer_note_type(rel_path: Path) -> str:
    parts = rel_path.parts
    first = parts[0] if parts else ""
    if "daily" in first.casefold():
        return "daily-log"
    if "300-projects" in first.casefold():
        return "project-note"
    if "500-knowledge" in first.casefold():
        return "knowledge-note"
    if "850-companion" in first.casefold():
        return "companion-note"
    if "100-command-center" in first.casefold():
        return "dashboard"
    return "note"


def infer_tags(rel_path: Path) -> list[str]:
    parts = rel_path.parts
    first = parts[0] if parts else ""
    first_clean = re.sub(r"^[^\w]+", "", first).replace(" ", "-").casefold()
    if first_clean:
        return [first_clean]
    return ["note"]


def extract_title_from_body(body: str, fallback: str) -> str:
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("# "):
            title = line[2:].strip()
            title = re.sub(r"^[^\w]+", "", title).strip()
            if title:
                return title
    return fallback.replace("-", " ").title()


def lint_frontmatter(vault: Path, fix: bool = False) -> dict:
    vault = vault.resolve()
    issues = []
    fixed = []
    concurrent_skipped = []

    for note in get_markdown_files(vault):
        rel = note.relative_to(vault)
        # Skip templates, knowledge internal notes, and root system documents
        if "📋 Templates" in rel.parts or rel.as_posix() in SKIP_FILES or note.name in SKIP_FILES or rel.parts[0] in {"knowledge"}:
            continue
        try:
            content = note.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        fm_match = FRONTMATTER_RE.match(content)
        missing_keys = []
        if not fm_match:
            missing_keys = ["(no-frontmatter)"]
        else:
            from note_schema import validate
            fields, parse_errors = validate(content, 'daily' if 'daily' in rel.parts else 'hand')
            if 'invalid-yaml' in parse_errors or 'frontmatter-not-mapping' in parse_errors or 'yaml-parser-unavailable' in parse_errors:
                issues.append((rel, parse_errors))
                continue  # Do not rewrite malformed data with the legacy lossy parser.
            missing_keys.extend(e for e in parse_errors if not e.startswith('missing-or-invalid-'))
            for req in ["title", "type"]:
                if req not in fields:
                    missing_keys.append(req)

        if missing_keys:
            issues.append((rel, missing_keys))
            if fix:
                file_stem = note.stem
                if not fm_match:
                    title = extract_title_from_body(content, file_stem)
                    note_type = infer_note_type(rel)
                    tags = infer_tags(rel)
                    # Sema onarimi bilgi dogrulamasi degildir. Eski notlara
                    # bugunun created/modified tarihini uydurma; govdeyi koru.
                    new_fm = ("---\ntitle: " + json.dumps(title, ensure_ascii=False)
                              + f"\ntype: {note_type}\ntags: "
                              + json.dumps(tags, ensure_ascii=False) + "\n---\n\n")
                    new_content = new_fm + content
                else:
                    raw_fm = fm_match.group(1)
                    fields = parse_simple_yaml(raw_fm)
                    body = content[fm_match.end():]
                    lines = [line for line in raw_fm.splitlines() if line.strip()]
                    if "title" not in fields:
                        t = extract_title_from_body(body, file_stem)
                        lines.insert(0, 'title: ' + json.dumps(t, ensure_ascii=False))
                    if "type" not in fields:
                        lines.append(f"type: {infer_note_type(rel)}")
                    new_fm = "---\n" + "\n".join(lines) + "\n---\n"
                    new_content = new_fm + body
                with lock_path_for(note).open('a+') as handle, exclusive(handle):
                    if note.is_symlink() or note.read_text(encoding='utf-8') != content:
                        concurrent_skipped.append(rel)
                        continue
                    atomic_write(note, new_content)
                    fixed.append(rel)

    return {
        "issues": issues,
        "fixed": fixed,
        "concurrent_skipped": concurrent_skipped,
        "total_scanned": len(get_markdown_files(vault)),
    }


def heal_broken_links(vault: Path, apply: bool = False) -> list[dict]:
    sys.path.insert(0, str(vault / ".claude/scripts"))
    try:
        import graf_kontrol
    except ImportError:
        return []

    total, broken, orphans = graf_kontrol.tara(vault)
    all_files = [f.relative_to(vault) for f in get_markdown_files(vault)]
    candidates_by_stem = {f.stem.casefold(): f for f in all_files}
    candidate_names = list(candidates_by_stem.keys())

    repairs = []
    for source_rel, target in broken:
        clean_target = normalize_key(target)
        target_stem = posixpath.basename(clean_target)
        if target_stem.endswith(".md"):
            target_stem = target_stem[:-3]

        matches = difflib.get_close_matches(target_stem, candidate_names, n=1, cutoff=0.6)
        if matches:
            best_stem = matches[0]
            best_rel = candidates_by_stem[best_stem]
            # Recommend using the stem or relative path without .md
            suggested_new = best_rel.as_posix()
            if suggested_new.endswith(".md"):
                suggested_new = suggested_new[:-3]

            repairs.append({
                "source": source_rel,
                "broken": target,
                "suggested": suggested_new,
                "similarity": difflib.SequenceMatcher(None, target_stem, best_stem).ratio(),
            })

            if apply:
                refactor_link(vault, target, suggested_new, dry_run=False)

    return repairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    # refactor-link
    p_refactor = subparsers.add_parser("refactor-link", help="Rename a wikilink target across all notes")
    p_refactor.add_argument("--old", required=True, help="Old wikilink target")
    p_refactor.add_argument("--new", required=True, help="New wikilink target")
    p_refactor.add_argument("--dry-run", action="store_true", help="Simulate changes without saving")

    # lint-frontmatter
    p_lint = subparsers.add_parser("lint-frontmatter", help="Scan notes for missing YAML frontmatter")
    p_lint.add_argument("--fix", action="store_true", help="Automatically add/fix missing frontmatter")

    # heal-broken
    p_heal = subparsers.add_parser("heal-broken", help="Fuzzy match and fix broken wikilinks")
    p_heal.add_argument("--apply", action="store_true", help="Apply suggested link repairs")

    args = parser.parse_args()

    if args.command == "refactor-link":
        results = refactor_link(VAULT, args.old, args.new, dry_run=args.dry_run)
        prefix = "[DRY-RUN] " if args.dry_run else ""
        print(f"{prefix}Refactored [[{args.old}]] -> [[{args.new}]] in {len(results)} file(s):")
        for path, count in results:
            print(f"  - {path}: {count} instance(s)")

    elif args.command == "lint-frontmatter":
        res = lint_frontmatter(VAULT, fix=args.fix)
        print(f"Scanned {res['total_scanned']} notes. Issues found: {len(res['issues'])}.")
        for path, keys in res["issues"]:
            print(f"  - {path}: missing {', '.join(keys)}")
        if args.fix:
            print(f"Fixed {len(res['fixed'])} note(s).")

    elif args.command == "heal-broken":
        repairs = heal_broken_links(VAULT, apply=args.apply)
        action_str = "Applied repair for" if args.apply else "Suggested repairs for"
        print(f"{action_str} {len(repairs)} broken link(s):")
        for r in repairs:
            print(f"  - in {r['source']}: [[{r['broken']}]] -> [[{r['suggested']}]] (match: %{int(r['similarity']*100)})")


if __name__ == "__main__":
    main()
