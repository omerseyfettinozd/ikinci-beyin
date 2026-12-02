#!/usr/bin/env python3
"""Universal AI Context Generator for İkinci Beyin Second Brain.

Generates compact, zero-loss, high-signal context bundles for AI coding agents
(Antigravity, Claude Code, OpenAI Codex, ChatGPT) without running any local LLMs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any
from context_rules import read_rules

try:
    from _config import now_iso
except ImportError:
    def now_iso() -> str:
        return dt.datetime.now().astimezone().isoformat(timespec="seconds")

VAULT = Path(__file__).resolve().parents[2]
COMPANION = VAULT / "🔮 850-Companion"
PROJECTS_DIR = VAULT / "300-Projects"
DECISIONS_DIR = PROJECTS_DIR / "Decisions"


def get_core_invariants(vault: Path = VAULT, project: str | None = None,
                        scopes: tuple[str, ...] = ()) -> list[str]:
    return read_rules(vault, project, scopes)


def get_active_threads(vault: Path = VAULT) -> list[str]:
    """Get currently active thread names and statuses."""
    threads_path = vault / "🔮 850-Companion" / "Threads.md"
    active = []
    if not threads_path.is_file():
        return active
    content = threads_path.read_text(encoding="utf-8", errors="replace")
    in_active = False
    for line in content.splitlines():
        if re.match(r"^##\s+Active", line, re.IGNORECASE):
            in_active = True
            continue
        if in_active and re.match(r"^##\s+(Closed|Paused|Archived)", line, re.IGNORECASE):
            break
        if in_active:
            if line.startswith("### Thread:") or line.startswith("**Status:**"):
                active.append(line.strip())
    return active


def get_open_tasks(vault: Path = VAULT, limit: int = 5, project: str | None = None) -> list[str]:
    """Get top unresolved action items."""
    if project:
        try:
            import json
            import project_registry as pr
            from hybrid_query import note_scope
            projects = pr.manifest(vault); key = pr.canonical(project, projects)
            records = json.loads((vault / "🔮 850-Companion" / "Memory-Records.json").read_text())['records']
            selected = []
            for record in records.values():
                if record.get('kind') != 'tasks' or record.get('checked') or record.get('retired'): continue
                sources = record.get('sources', [])
                scoped = record.get('project') == key
                for source in sources:
                    relative = source.get('file') if isinstance(source, dict) else ('daily/' + source if isinstance(source, str) and '/' not in source else source)
                    if not isinstance(relative, str): continue
                    path = vault / relative
                    if not path.resolve().is_relative_to(vault.resolve()) or path.is_symlink() or not path.is_file(): continue
                    if note_scope(relative, path.read_text(), key, tuple(projects[key]['note_paths']), tuple(projects[key]['aliases'])):
                        scoped = True; break
                if scoped: selected.append('- [ ] ' + record.get('display_text', record['text']))
            return selected[:limit]
        except (OSError, ValueError, KeyError, TypeError):
            return []
    queue_path = vault / "🔮 850-Companion" / "Action-Queue.md"
    tasks = []
    if not queue_path.is_file():
        return tasks
    for line in queue_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().startswith("- [ ]"):
            tasks.append(line.strip())
            if len(tasks) >= limit:
                break
    return tasks


def detect_active_project(vault: Path = VAULT) -> str:
    """Auto-detect active project dynamically from env, external CWD, active goal, Threads.md, or handoff."""
    # 1. Environment variable override
    env_proj = os.environ.get("PROJECT_NAME") or os.environ.get("AI_PROJECT")
    if env_proj and env_proj.strip():
        return env_proj.strip()

    # 2. Current working directory if working in an external project/repo
    try:
        cwd = Path.cwd().resolve()
        v_res = vault.resolve()
        if cwd != v_res and not cwd.is_relative_to(v_res) and cwd != Path.home() and cwd != Path("/"):
            # Check git root if present
            try:
                import subprocess
                git_check = subprocess.run(
                    ["git", "rev-parse", "--show-toplevel"],
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if git_check.returncode == 0:
                    git_root = Path(git_check.stdout.strip())
                    if git_root != v_res and git_root.name not in {"second-brain", Path.home().name, "tmp"}:
                        return git_root.name
            except Exception:
                pass

            # Check project build/package markers
            project_markers = (
                ".git", "CMakeLists.txt", "package.json", "Cargo.toml",
                "pyproject.toml", "go.mod", "Makefile", "pom.xml", "build.gradle"
            )
            if any((cwd / m).exists() for m in project_markers) and cwd.name not in {"second-brain", Path.home().name, "tmp"}:
                return cwd.name
    except Exception:
        pass

    # Old goals, threads and handoffs do not identify the current task.
    return ""


_SESSION_HEADING_RE = re.compile(
    r"^## (?:Session:|.+ (?:\u2014|\u2013|-) [0-9]{4}-[0-9]{2}-[0-9]{2}(?:$|[^0-9])|[0-9]{4}-[0-9]{2}-[0-9]{2}(?:$|[^0-9]))"
)


def _is_session_heading(line: str) -> bool:
    """Return True for both '## Session: ...' and dated '## <Title> — YYYY-MM-DD' headings."""
    return not line.startswith("## Previous") and bool(_SESSION_HEADING_RE.match(line))


def get_last_session_summary(vault: Path = VAULT, max_lines: int = 25, project: str | None = None, checkout: Path | None = None) -> str:
    """Get recent session handoff summary, cleanly stripped of YAML frontmatter."""
    if project:
        from handoff_select import summary
        return summary(project, vault, max_lines, checkout)
    last_session_path = vault / "🔮 850-Companion" / "Last-Session.md"
    if last_session_path.is_file():
        raw = last_session_path.read_text(encoding="utf-8", errors="replace")
        body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", raw, flags=re.DOTALL).strip()
        lines = []
        capture = False
        for line in body.splitlines():
            if capture and line.startswith("## Previous"):
                break
            if _is_session_heading(line):
                capture = True
            if capture:
                lines.append(line)
                if len(lines) >= max_lines:
                    break
        if lines:
            return "\n".join(lines)
    handoff_path = vault / "🔮 850-Companion" / "Session-Handoff.md"
    if handoff_path.is_file():
        raw = handoff_path.read_text(encoding="utf-8", errors="replace").strip()
        body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", raw, flags=re.DOTALL).strip()
        if body:
            return "\n".join(body.splitlines()[:max_lines])

    return "Önceki oturum kaydı bulunamadı."


def get_project_summary(project_name: str, vault: Path = VAULT) -> dict[str, Any]:
    """Extract architecture summary, active ADRs, module notes, and file pointers for a given project."""
    summary: dict[str, Any] = {
        "name": project_name,
        "doc_file": None,
        "architecture_summary": "",
        "adrs": [],
        "module_notes": [],
        "code_index_pointer": None,
    }

    p_clean = project_name.lower().replace(" ", "-").replace("_", "-")

    # Priority 1: Exact matches in 300-Projects
    # Priority 2: Canonical name mapping (e.g. "rowl" -> "Rowl-Engine.md")
    # Priority 3: Non-index, non-audit candidates
    projects_dir = vault / "300-Projects"
    candidates = sorted(projects_dir.glob("*.md"), key=lambda p: (len(p.stem), p.stem))

    best_match = None
    # Registered context is authoritative. Missing/unsafe notes do not fall back
    # to a similarly named audit. Exact legacy names remain compatible.
    try:
        import project_registry as pr
        projects = pr.manifest(vault)
        key = pr.canonical(project_name, projects)
        p_clean = key
        registered = projects[key].get('context_note')
        if registered:
            candidate = vault / registered
            if candidate.is_file() and not candidate.is_symlink() and candidate.resolve().is_relative_to(vault.resolve()):
                best_match = candidate
            else:
                summary['context_status'] = 'registered-note-unavailable'
        else:
            summary['context_status'] = 'context-note-not-registered'
    except (OSError, ValueError):
        # Exact filename only for older/local fixtures without a registry.
        names = {p_clean}
        exact = [cand for cand in candidates if cand.stem.lower().replace(' ', '-') == p_clean]
        if not exact and p_clean == 'rowl': names.add('rowl-engine')
        if (vault/'.claude/config/hybrid-projects.json').exists(): names = set()
        matches = [cand for cand in candidates if cand.stem.lower().replace(' ', '-') in names
                   and not cand.is_symlink()]
        if len(matches) == 1: best_match = matches[0]
        else: summary['context_status'] = 'unknown' if not matches else 'ambiguous'

    if best_match:
        summary["doc_file"] = str(best_match.relative_to(vault))
        summary['context_status'] = 'selected-exact-note'
        content = best_match.read_text(encoding="utf-8", errors="replace")
        # Strip YAML frontmatter
        body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", content, flags=re.DOTALL)
        lines = []
        for l in body.splitlines():
            l_s = l.strip()
            if not l_s or l_s.startswith("#"):
                continue
            lines.append(l_s)
            if len(lines) >= 6:
                break
        summary["architecture_summary"] = "\n".join(lines).strip()

    if best_match is None:
        summary['architecture_summary'] = 'Project context unavailable; select/register an explicit context note.'

    # Discover related module notes for this project in 300-Projects/
    for cand in candidates:
        if cand == best_match:
            continue
        stem = cand.stem.lower().replace(" ", "-")
        if "code-index" in stem or "audit" in stem or "decisions" in stem:
            continue
        if stem.startswith(f"{p_clean}-") or (p_clean in {"rowl", "rowl-engine"} and stem.startswith("rowl-")):
            summary["module_notes"].append(str(cand.relative_to(vault)))

    # Look for ADRs in 300-Projects/Decisions and project-local decisions matching this project
    adr_search_dirs = [
        vault / "300-Projects" / "Decisions",
        vault / "300-Projects" / project_name / "Decisions",
        vault / "300-Projects" / p_clean / "Decisions",
    ]

    seen_dirs = set()
    deduped_dirs = []
    for dec_dir in adr_search_dirs:
        try:
            resolved = dec_dir.resolve()
        except OSError:
            resolved = dec_dir
        if resolved not in seen_dirs and dec_dir.is_dir():
            seen_dirs.add(resolved)
            deduped_dirs.append(dec_dir)

    seen_adrs = set()
    for dec_dir in deduped_dirs:
        for adr in sorted(dec_dir.glob("ADR-*.md")):
            if "template" in adr.stem.lower() or not re.match(r"^ADR-\d{4}", adr.stem):
                continue
            if adr.stem in seen_adrs:
                continue
            adr_text = adr.read_text(encoding="utf-8", errors="replace")

            is_relevant = False
            if p_clean in {"rowl", "rowl-engine"}:
                is_relevant = True
            elif p_clean in adr_text.lower() or p_clean in adr.stem.lower():
                is_relevant = True

            if is_relevant:
                seen_adrs.add(adr.stem)
                title = adr.stem
                status = "Accepted"
                m_title = re.search(r"^#\s+(.+)$", adr_text, re.MULTILINE)
                if m_title:
                    title = m_title.group(1).strip()
                m_status = re.search(r"Status:\s*([^\n]+)", adr_text, re.IGNORECASE)
                if m_status:
                    status = m_status.group(1).strip()
                summary["adrs"].append(f"[{adr.stem}] {title} ({status})")

    # Look for Code Index matching this specific project
    for candidate in sorted(projects_dir.glob("*Code-Index.md")):
        cand_stem = candidate.stem.lower().replace(" ", "-")
        if p_clean in cand_stem or (p_clean in {"rowl", "rowl-engine"} and "rowl" in cand_stem):
            summary["code_index_pointer"] = str(candidate.relative_to(vault))
            try:
                idx_text = candidate.read_text(encoding="utf-8", errors="replace")
                modules = []
                for line in idx_text.splitlines():
                    if line.startswith("- `") and "dosya" in line:
                        modules.append(line.strip())
                summary["modules_summary"] = modules[:8]

                symbols = []
                in_table = False
                for line in idx_text.splitlines():
                    if "| Dosya |" in line:
                        in_table = True
                        continue
                    if in_table and line.startswith("| `"):
                        cols = [c.strip() for c in line.split("|")[1:-1]]
                        if len(cols) >= 4 and cols[3] not in {"—", "-"}:
                            symbols.append(f"{cols[0]}: {cols[3]}")
                            if len(symbols) >= 12:
                                break
                summary["key_symbols"] = symbols
            except Exception:
                pass
            break

    return summary


def build_context_bundle(
    project: str | None = None,
    agent: str = "general",
    budget_tokens: int = 2000,
    vault: Path = VAULT,
    deep: bool = False,
    mode: str = "minimal",
    scopes: tuple[str, ...] = (),
    checkout: Path | None = None,
) -> dict[str, Any]:
    """Assemble an integrated context dictionary."""
    if mode not in {"minimal", "resume"}:
        raise ValueError("Unknown context mode")
    if not project or project == "auto":
        project = detect_active_project(vault)

    active_goal = None
    try:
        import goal
        active_goal = goal.get_active_goal(vault) if mode == "resume" else None
        if active_goal and project and active_goal.get("project", "").casefold().replace(" ", "-") != project.casefold().replace(" ", "-"):
            active_goal = None
    except Exception:
        pass

    bundle: dict[str, Any] = {
        "timestamp": now_iso(),
        "target_agent": agent,
        "vault_root": str(vault),
        "invariants": get_core_invariants(vault, project, scopes),
        "mode": mode,
        "active_goal": active_goal,
        "threads": get_active_threads(vault) if mode == "resume" and not project else [],
        "queue_scope_notice": "Only explicitly attributed project tasks; unscoped historical tasks are omitted." if project and mode == "resume" else "",
        "open_tasks": get_open_tasks(vault, limit=5 if budget_tokens < 2500 else 10, project=project or None) if mode == "resume" else [],
        "last_session": get_last_session_summary(vault, max_lines=20 if budget_tokens < 2500 else 40, project=project, checkout=checkout) if mode == "resume" else "",
        "project": None,
        "deep": deep,
    }

    if project:
        bundle["project"] = get_project_summary(project, vault)
        if mode == "minimal" and not deep:
            bundle["project"]["module_notes"] = []
            bundle["project"]["adrs"] = []
        if deep:
            # No graph metadata IO or JSON payload in default minimal mode.
            from code_graph import pointers
            bundle['project']['code_graphs'] = pointers(project, vault)

    return bundle


def render_markdown(bundle: dict[str, Any], budget_tokens: int = 2000, deep: bool = False) -> str:
    """Render bundle into clean, high-signal Markdown for prompt priming with strict token budget."""
    is_deep = deep or bundle.get("deep", False)
    lines = [
        "# Avenox AI Memory Engine — Session Context",
        f"> **Generated:** {bundle['timestamp']} | **Agent Target:** {bundle['target_agent']}",
        "",
        "## CRITICAL INVARIANTS & RULES",
        "The following rules are strictly binding. Never break them:",
    ]
    for inv in bundle["invariants"]:
        lines.append(inv)
    lines.append("")

    if bundle.get("active_goal"):
        g = bundle["active_goal"]
        lines.extend([
            f"## ACTIVE GOAL: {g.get('objective', '')}",
            f"- **Project:** {g.get('project', 'General')} | **Started:** {g.get('created_at', '')}",
            f"- **Target Criteria:** {g.get('criteria') or 'Complete all tasks autonomously and verify with tests.'}",
            "- **Stopping Condition:** When completed, run `python3 .claude/scripts/goal.py complete \"<summary>\"`",
            "",
        ])

    if bundle.get("project"):
        p = bundle["project"]
        lines.extend([
            f"## ACTIVE PROJECT: {p['name']}",
            f"- **Main Architecture Doc:** `file://{bundle['vault_root']}/{p['doc_file']}`" if p.get("doc_file") else "- No main doc",
        ])
        if p.get("code_index_pointer"):
            lines.append(f"- **Code Index:** `file://{bundle['vault_root']}/{p['code_index_pointer']}`")
        if p.get("architecture_summary"):
            lines.extend(["", "### Overview", p["architecture_summary"], ""])
        if is_deep and p.get("modules_summary"):
            lines.extend(["### Codebase Module Breakdown", ""])
            for m in p["modules_summary"]:
                lines.append(m)
            lines.append("")
        if is_deep and p.get("key_symbols"):
            lines.extend(["### Deep Symbol Map (Key Architecture Symbols)", ""])
            for s in p["key_symbols"]:
                lines.append(f"- `{s}`")
            lines.append("")
        if is_deep and p.get('code_graphs'):
            lines.extend(['### Code Graph (freshness checked on query)', ''])
            for graph in p['code_graphs'][:3]:
                lines.append(f"- Root: `{graph['root']}`; built: {graph['built_at']}; "
                             f"{graph['node_count']} nodes, {graph['edge_count']} edges. "
                             "Use code_graph.py query with explicit --project and --root.")
            lines.append('')
        if p.get("module_notes"):
            lines.extend(["### Related Module Architecture Documents", ""])
            for mod in p["module_notes"][:6]:
                lines.append(f"- `file://{bundle['vault_root']}/{mod}`")
            lines.append("")
        if p.get("adrs"):
            lines.extend(["### Architectural Decisions (ADR)", ""])
            for adr in p["adrs"]:
                lines.append(f"- {adr}")
            lines.append("")

    if bundle.get("mode") == "resume":
        lines.extend([
            "## LAST SESSION HANDOFF",
            bundle["last_session"],
            "",
            "## ACTIVE THREADS",
        ])
        if bundle["threads"]:
            for th in bundle["threads"]:
                lines.append(f"- {th}")
        else:
            lines.append("- (No active threads)")
        lines.append("")

        lines.append("## IMMEDIATE ACTION QUEUE")
        if bundle.get("queue_scope_notice"): lines.append(bundle["queue_scope_notice"])
        if bundle["open_tasks"]:
            for t in bundle["open_tasks"]:
                lines.append(t)
        else:
            lines.append("- (No open tasks)")
        lines.append("")

    lines.extend([
        "## Kaynak rotası",
        "Görev kuralları: `🔮 850-Companion/Scoped-Rules.md` (ilgili bölüm).",
        "Geçmiş: `memory_search.py` ile kaynak bul; devam için `--mode resume`.",
        "Önemli karar ve doğrulama sonuçlarını ilgili proje/oturum notuna kaydet.",
        "",
    ])

    rendered = "\n".join(lines)
    max_chars = budget_tokens * 4
    if len(rendered) > max_chars:
        # Gracefully clamp output without breaking sections
        rendered = rendered[:max_chars].rsplit("\n", 1)[0] + "\n\n[...context budget reached...]"
    return rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="auto", help="Project identifier (default: auto-detect)")
    parser.add_argument("--root", type=Path, help="Explicit registered checkout for resume")
    parser.add_argument("--agent", default="antigravity", choices=["antigravity", "claude", "codex", "chatgpt", "general"])
    parser.add_argument("--budget", type=int, default=2000, help="Approximate token budget")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    parser.add_argument("--mode", choices=["minimal", "resume"], default="minimal")
    parser.add_argument("--scope", action="append", choices=["second-brain", "rowl", "linux", "infrastructure"], default=[])
    parser.add_argument("--deep", action="store_true", help="Include deeper symbol indexes")
    parser.add_argument("--boost", action="store_true", help="Turbo boost: update code index, refresh status, and prime deep context")
    args = parser.parse_args(argv)

    if args.boost:
        args.budget = max(args.budget, 3500)
        args.deep = True
        try:
            import project_indexer
            p_to_scan = args.project if args.project != "auto" else detect_active_project(VAULT)
            root = project_indexer.resolve_project_root(p_to_scan, vault=VAULT)
            if root and root.is_dir():
                scan_res = project_indexer.scan_repository(root)
                safe_name = project_indexer.sanitize_project_name(p_to_scan)
                md_idx = project_indexer.render_markdown_index(safe_name, scan_res)
                out_path = VAULT / "300-Projects" / f"{safe_name.title()}-Code-Index.md"
                if safe_name.lower() in {"rowl", "rowl-engine"}:
                    out_path = VAULT / "300-Projects" / "Rowl-Engine-Code-Index.md"
                out_path.write_text(md_idx, encoding="utf-8")
                project_indexer.bootstrap_project_note_if_missing(safe_name, scan_res, vault=VAULT)
        except Exception:
            pass

    bundle = build_context_bundle(
        project=args.project,
        agent=args.agent,
        budget_tokens=args.budget,
        vault=VAULT,
        deep=args.deep,
        mode=args.mode,
        scopes=tuple(args.scope),
        checkout=args.root,
    )

    if args.format == "json":
        print(json.dumps(bundle, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(bundle, budget_tokens=args.budget, deep=args.deep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
