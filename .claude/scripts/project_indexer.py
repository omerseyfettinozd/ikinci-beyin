#!/usr/bin/env python3
"""Multi-Project Code & Architecture Indexer for İkinci Beyin Second Brain.

Extracts symbol maps, line counts, SHA-256 hashes, and architecture references
across projects without using local AI or heavy dependencies.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

VAULT = Path(__file__).resolve().parents[2]
PROJECTS_DIR = VAULT / "300-Projects"

MAX_FILE_SIZE = 1_000_000

SUPPORTED_EXTENSIONS = {
    ".cpp", ".hpp", ".h", ".c", ".cc", ".cxx", ".hh", ".hxx", ".inl", ".tpp",
    ".cs", ".axaml",
    ".py",
    ".rs",
    ".go",
    ".js", ".ts", ".jsx", ".tsx", ".svelte",
    ".lua",
    ".java", ".kt", ".kts", ".swift",
    ".rb", ".php", ".scala", ".dart", ".zig", ".sql",
    ".sh", ".bash",
    ".cmake",
}

SKIP_DIRS = {
    ".git", ".vs", "build", "bin", "obj", ".nuget", ".cache",
    "node_modules", "target", "dist", "__pycache__", ".idea",
    ".venv", "venv", "env",
}

SYMBOL_REGEX = {
    "cpp": re.compile(
        r"\b(?:class|struct|enum(?:\s+class)?|namespace)\s+([A-Za-z_][\w:]*)"
        r"|^\s*(?:[A-Z0-9_]+_API\s+)?(?:[\w:*&<>]+\s+)+([A-Za-z_]\w+)\s*\([^;{}]*\)\s*(?:;|{)"
        r"|\btypedef\s+(?:const\s+)?[\w*&<>\s]+\s+([A-Za-z_][\w]*)\s*;",
        re.MULTILINE,
    ),
    "csharp": re.compile(r"\b(?:class|interface|enum|(?:readonly\s+)?struct|record(?:\s+(?:class|struct))?)\s+([A-Za-z_][\w]*)"),
    "python": re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_][\w]*)", re.MULTILINE),
    "rust": re.compile(r"\b(?:(?:async\s+)?fn|struct|enum|trait|impl)\s+([A-Za-z_][\w]*)"),
    "go": re.compile(r"\b(?:type\s+([A-Za-z_][\w]*)|func\s+(?:\([^)]+\)\s+)?([A-Za-z_][\w]*))"),
    "ts": re.compile(
        r"\b(?:class|interface|type|enum)\s+([A-Za-z_][\w]*)"
        r"|(?:\bexport\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_][\w]*)"
        r"|(?:\bexport\s+)?(?:const|let|var)\s+([A-Za-z_][\w]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>"
    ),
    "lua": re.compile(r"\b(?:function|local function)\s+([A-Za-z_][\w.]*)"),
    "java": re.compile(r"\b(?:class|interface|enum|record)\s+([A-Za-z_][\w]*)"),
    "kotlin": re.compile(r"\b(?:class|interface|object|fun|enum\s+class)\s+([A-Za-z_][\w]*)"),
    "swift": re.compile(r"\b(?:class|struct|enum|protocol|actor|func)\s+([A-Za-z_][\w]*)"),
    "ruby": re.compile(r"\b(?:class|module|def)\s+([A-Za-z_][\w]*)"),
    "php": re.compile(r"\b(?:class|interface|trait|enum|function)\s+([A-Za-z_][\w]*)"),
    "scala": re.compile(r"\b(?:class|trait|object|def|enum)\s+([A-Za-z_][\w]*)"),
    "dart": re.compile(r"\b(?:class|mixin|extension|enum)\s+([A-Za-z_][\w]*)"),
    "zig": re.compile(r"\b(?:pub\s+)?fn\s+([A-Za-z_][\w]*)"),
}


def detect_language(ext: str) -> str:
    ext = ext.lower()
    if ext in {".cpp", ".hpp", ".h", ".c", ".cc", ".cxx", ".hh", ".hxx", ".inl", ".tpp"}:
        return "cpp"
    if ext in {".cs", ".axaml"}:
        return "csharp"
    if ext == ".py":
        return "python"
    if ext == ".rs":
        return "rust"
    if ext == ".go":
        return "go"
    if ext in {".ts", ".tsx", ".js", ".jsx", ".svelte"}:
        return "ts"
    if ext == ".lua":
        return "lua"
    if ext == ".java":
        return "java"
    if ext in {".kt", ".kts"}:
        return "kotlin"
    if ext == ".swift":
        return "swift"
    if ext == ".rb":
        return "ruby"
    if ext == ".php":
        return "php"
    if ext == ".scala":
        return "scala"
    if ext == ".dart":
        return "dart"
    if ext == ".zig":
        return "zig"
    return "other"


def extract_symbols(path: Path, max_symbols: int = 10) -> list[str]:
    """Extract symbol names from source file using regex patterns, skipping comments."""
    lang = detect_language(path.suffix)
    pattern = SYMBOL_REGEX.get(lang)
    if not pattern:
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        # Strip C-style and XML block comments
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
        text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
        if lang == "python":
            text = re.sub(r'(""".*?"""|\'\'\'.*?\'\'\')', "", text, flags=re.DOTALL)

        # Strip line comments
        clean_lines = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith(("//", "*", "#", "--")):
                continue
            clean_lines.append(line)
        cleaned_text = "\n".join(clean_lines)

        matches = pattern.findall(cleaned_text)
        raw_tokens: list[str] = []
        for m in matches:
            if isinstance(m, tuple):
                for part in m:
                    if part:
                        raw_tokens.append(part)
                        break
            elif isinstance(m, str):
                raw_tokens.append(m)

        keywords = {
            "if", "for", "while", "switch", "catch", "return", "sizeof",
            "decltype", "defined", "else", "throw", "try", "new", "delete",
        }
        cleaned = [
            t.split(":")[-1].strip()
            for t in raw_tokens
            if len(t.strip()) > 1 and t.strip() not in keywords
        ]
        # Deduplicate preserving order
        seen = set()
        deduped = []
        for s in cleaned:
            if s not in seen:
                seen.add(s)
                deduped.append(s)
                if len(deduped) >= max_symbols:
                    break
        return deduped
    except OSError:
        return []


def scan_repository(root: Path) -> dict[str, Any]:
    """Scan project files, collect metadata, hashes, and symbols."""
    files_data = []
    total_lines = 0
    areas: dict[str, int] = {}

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Filter directories in-place (exact names, dot-dirs, and build variants
        # such as build-benchmarks-local/ or build_debug/, which hold generated
        # CMake/deps output rather than project sources).
        dirnames[:] = [
            d for d in dirnames
            if d not in SKIP_DIRS and not d.startswith(".")
            and not d.startswith("build-") and not d.startswith("build_")
        ]
        for f in sorted(filenames):
            p = Path(dirpath) / f
            if p.suffix.lower() not in SUPPORTED_EXTENSIONS or p.is_symlink():
                continue
            try:
                if p.stat().st_size > MAX_FILE_SIZE:
                    continue
                rel_path = p.relative_to(root)
                content = p.read_bytes()
                lines_count = len(content.split(b"\n"))
                total_lines += lines_count
                digest = hashlib.sha256(content).hexdigest()[:10]
                syms = extract_symbols(p)
                area_name = rel_path.parts[0] if len(rel_path.parts) > 1 else "."
                areas[area_name] = areas.get(area_name, 0) + 1

                files_data.append({
                    "path": str(rel_path),
                    "lines": lines_count,
                    "sha256": digest,
                    "symbols": syms,
                    "area": area_name,
                })
            except (OSError, ValueError):
                continue

    # Git status check
    git_stat = "git unavailable"
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0:
            count = len([l for l in res.stdout.splitlines() if l.strip()])
            git_stat = f"{count} commit edilmemiş değişiklik" if count else "temiz"
    except Exception:
        pass

    return {
        "root": str(root),
        "total_files": len(files_data),
        "total_lines": total_lines,
        "git_status": git_stat,
        "areas": areas,
        "files": files_data,
    }


def render_markdown_index(project_name: str, scan_data: dict[str, Any]) -> str:
    """Format scanned repository index into Obsidian Markdown."""
    today = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    clean_name = project_name.replace("-", " ").title()

    lines = [
        "---",
        f"title: {clean_name} Otomatik Kod İndeksi",
        f"updated: {today[:10]}",
        "type: generated-project-index",
        "status: active",
        f"tags: [{project_name.lower()}, source-index, generated]",
        "---",
        "",
        f"# {clean_name} — Otomatik Kod İndeksi",
        "",
        f"> Bu dosya `.claude/scripts/project_indexer.py` ile otomatik üretilir. "
        "Yapay zeka modellerinin dosya boyutu, hash ve sembol yön bulmasını sağlar.",
        "",
        f"- Üretildi: `{today}`",
        f"- Kaynak Kökü: `{scan_data['root']}`",
        f"- Dosya sayısı: **{scan_data['total_files']}**",
        f"- Toplam satır: **{scan_data['total_lines']:,}**",
        f"- Git durumu: **{scan_data['git_status']}**",
        "",
        "## Proje Alanları (Modüller)",
        "",
    ]

    for area, count in sorted(scan_data["areas"].items()):
        lines.append(f"- `{area}/`: {count} dosya")

    lines.extend([
        "",
        "## Dosya ve Sembol Tablosu",
        "",
        "| Dosya | Satır | SHA-256 | Bulunan Semboller |",
        "| --- | ---: | --- | --- |",
    ])

    for f in scan_data["files"]:
        sym_str = ", ".join(f"`{s}`" for s in f["symbols"]) if f["symbols"] else "—"
        lines.append(f"| `{f['path']}` | {f['lines']} | `{f['sha256']}` | {sym_str} |")

    lines.append("")
    return "\n".join(lines)


def sanitize_project_name(name: str) -> str:
    """Sanitize project identifier to prevent path traversal or filesystem escapes."""
    clean = re.sub(r"[^\w\s-]", "", Path(name).name).strip()
    return clean or "unnamed-project"


def bootstrap_project_note_if_missing(project_name: str, scan_res: dict[str, Any], vault: Path = VAULT) -> Path | None:
    """Ensure every scanned project has an official architecture note in 300-Projects and Dashboard link."""
    safe_name = sanitize_project_name(project_name)
    projects_dir = vault / "300-Projects"
    main_note = projects_dir / f"{safe_name.title()}.md"
    if safe_name.lower() in {"rowl", "rowl-engine"}:
        main_note = projects_dir / "Rowl-Engine.md"

    if main_note.is_file():
        return main_note

    # Detect dominant languages
    ext_counts: dict[str, int] = {}
    for f in scan_res.get("files", []):
        ext = Path(f["path"]).suffix.lower()
        if ext:
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
    top_exts = sorted(ext_counts.items(), key=lambda x: x[1], reverse=True)[:4]
    lang_summary = ", ".join(f"{detect_language(e).title()} (`{e}`)" for e, _ in top_exts) or "Bilinmiyor"

    today = dt.date.today().isoformat()
    clean_title = safe_name.replace("-", " ").title()
    code_index_name = f"{safe_name.title()}-Code-Index"
    if safe_name.lower() in {"rowl", "rowl-engine"}:
        code_index_name = "Rowl-Engine-Code-Index"

    content = [
        "---",
        f"title: {clean_title} Mimari ve Proje Notu",
        f"updated: {today}",
        "type: project",
        "status: active",
        f"tags: [{safe_name.lower()}, project, architecture]",
        "---",
        "",
        f"# {clean_title}",
        "",
        "> Bu proje kartı İkinci Beyin İkinci Beyin tarafından otomatik başlatılmıştır.",
        "",
        "## 📌 Genel Bakış",
        f"- **Kaynak Kökü:** `{scan_res['root']}`",
        f"- **Dosya Sayısı:** {scan_res['total_files']} kaynak dosyası",
        f"- **Toplam Satır:** {scan_res['total_lines']:,} satır",
        f"- **Tespit Edilen Diller:** {lang_summary}",
        f"- **Git Durumu:** {scan_res['git_status']}",
        "",
        "## 🧩 Modüller ve Alanlar",
        "",
    ]
    for area, count in sorted(scan_res.get("areas", {}).items()):
        content.append(f"- `{area}/`: {count} dosya")

    content.extend([
        "",
        "## 🔗 İlgili Kaynaklar",
        f"- [[{code_index_name}|Otomatik Kod İndeksi]]",
        "",
    ])

    main_note.write_text("\n".join(content), encoding="utf-8")

    # Link to Dashboard.md if not present
    dashboard_path = vault / "🎯 100-Command-Center" / "Dashboard.md"
    if dashboard_path.is_file():
        dash_text = dashboard_path.read_text(encoding="utf-8")
        if f"[[{main_note.stem}" not in dash_text:
            marker = "## 🚀 Aktif Projeler"
            if marker in dash_text:
                new_dash = dash_text.replace(
                    marker,
                    f"{marker}\n- [[{main_note.stem}]] — {clean_title} ({lang_summary})",
                    1,
                )
                dashboard_path.write_text(new_dash, encoding="utf-8")

    return main_note


def resolve_project_root(project_name: str, root_arg: Path | None = None, vault: Path = VAULT) -> Path | None:
    """Resolve codebase root safely across arbitrary projects, current working dir, and user directories."""
    if root_arg:
        r = root_arg.resolve()
        return r if r.is_dir() else None

    clean_input = project_name.strip()
    # If project_name is already a valid directory path (relative or absolute)
    p_as_path = Path(clean_input)
    if p_as_path.is_dir():
        return p_as_path.resolve()

    clean = clean_input.lower().replace("_", "-")
    cwd = Path.cwd().resolve()

    # Check cwd and parent directories if matching project_name
    for p in [cwd, *cwd.parents]:
        if p.name.lower() in {clean, clean_input.lower(), clean.replace("-", " ")}:
            return p
        if (p / clean_input).is_dir():
            return (p / clean_input).resolve()
        if (p / clean).is_dir():
            return (p / clean).resolve()

    projects_dir = vault / "300-Projects"
    home = Path.home()
    search_roots = [
        projects_dir,
        vault,
        home / "Belgeler",
        home / "projects",
        home / "Projects",
        home / "src",
        home / "workspace",
        home,
    ]

    name_variations = [
        clean_input,
        clean,
        clean.capitalize(),
        clean_input.title(),
        clean.replace("-", " "),
        clean.replace("-", "_"),
    ]

    candidates: list[Path] = []

    for s_root in search_roots:
        if not s_root.is_dir():
            continue
        for n_var in name_variations:
            cand = s_root / n_var
            candidates.append(cand)

    for c in candidates:
        if c.is_dir():
            return c.resolve()

    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="second-brain", help="Project identifier")
    parser.add_argument("--root", type=Path, help="Root path of codebase to scan")
    parser.add_argument("--output", type=Path, help="Path to output Markdown file")
    parser.add_argument("--json", action="store_true", help="Output raw JSON data")
    args = parser.parse_args(argv)

    root_dir = resolve_project_root(args.project, root_arg=args.root, vault=VAULT)
    if not root_dir or not root_dir.is_dir():
        print(
            f"Error: Could not locate project directory for '{args.project}'. "
            "Please specify the root directory with --root <path>",
            file=sys.stderr,
        )
        return 1

    scan_res = scan_repository(root_dir)

    if args.json:
        print(json.dumps(scan_res, ensure_ascii=False, indent=2))
        return 0

    safe_name = sanitize_project_name(args.project)
    md_text = render_markdown_index(safe_name, scan_res)

    default_out = PROJECTS_DIR / f"{safe_name.title()}-Code-Index.md"
    if safe_name.lower() in {"rowl", "rowl-engine"}:
        default_out = PROJECTS_DIR / "Rowl-Engine-Code-Index.md"

    output_path = args.output.resolve() if args.output else default_out.resolve()
    # Guard against path traversal if using default naming
    if not args.output and not output_path.is_relative_to(VAULT.resolve()):
        output_path = default_out

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(md_text, encoding="utf-8")
    bootstrap_project_note_if_missing(safe_name, scan_res, vault=VAULT)
    print(f"Index successfully written: {output_path} ({scan_res['total_files']} files, {scan_res['total_lines']:,} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
