"""Read only the common rules and explicitly selected task scopes."""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

_DEFAULT_VAULT = Path(__file__).resolve().parents[2]
_TR_MAP = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u"})

_LEGACY_SCOPES = {
    "second-brain": "Second Brain",
    "rowl": "Rowl Engine",
    "linux": "Kontrol Merkezi Linux",
    "infrastructure": "Ajan altyapısı",
}

_BUILTIN_ALIASES = {
    "rowl": "rowl",
    "rowl-engine": "rowl",
    "second-brain": "second-brain",
    "second-brain-system": "second-brain",
    "ikinci-beyin": "second-brain",
    "kontrol-merkezi-linux": "linux",
    "kontrol-merkezi": "linux",
    "kml": "linux",
    "infrastructure": "infrastructure",
    "ajan-altyapisi": "infrastructure",
    "veri-aktarim": "veri-aktarim",
    "veriaktarim": "veri-aktarim",
    "veri-aktrim": "veri-aktarim",
    "ornek-rota": "ornek-rota",
    "rota-kontrol": "ornek-rota",
    "rota-servisi": "ornek-rota",
}

_FALLBACK_PROJECT_TITLES = {
    "veri-aktarim": "VeriAktarim",
    "ornek-rota": "Rota Kontrol",
}


def _norm(value: str | None) -> str:
    text = (value or "").strip().replace("İ", "i").replace("I", "i").casefold()
    text = text.replace("\u0307", "").translate(_TR_MAP)
    return re.sub(r"[\s_]+", "-", text)


def _scoped_headings(vault: Path) -> list[str]:
    scoped = vault / "🔮 850-Companion" / "Scoped-Rules.md"
    if not scoped.is_file():
        return []
    try:
        text = scoped.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        # Import aninda da cagrildigi icin bozuk dosya ortak kurallari dusurmemeli.
        return []
    return [
        line[3:].strip()
        for line in text.splitlines()
        if line.startswith("## ") and line[3:].strip()
    ]


def _load_manifest_projects(vault: Path) -> dict:
    path = vault / ".claude" / "config" / "hybrid-projects.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    projects = data.get("projects") if isinstance(data, dict) else None
    return projects if isinstance(projects, dict) else {}


def _scope_tables(vault: Path) -> tuple[dict[str, str], dict[str, str], dict[str, set[str]]]:
    """Scoped-Rules başlıkları ve hybrid-projects.json'dan kapsam eşlemelerini türet."""
    scopes: dict[str, str] = {}
    aliases: dict[str, str] = dict(_BUILTIN_ALIASES)
    heading_norms: dict[str, set[str]] = {}

    def link(scope_key: str, term_norm: str) -> None:
        if scope_key and term_norm:
            aliases[term_norm] = scope_key
            heading_norms.setdefault(scope_key, set()).add(term_norm)

    for scope_key, heading in _LEGACY_SCOPES.items():
        scopes[scope_key] = heading
        link(scope_key, scope_key)
        link(scope_key, _norm(heading))

    for term, scope_key in _BUILTIN_ALIASES.items():
        link(scope_key, term)
    for scope_key, title in _FALLBACK_PROJECT_TITLES.items():
        scopes.setdefault(scope_key, title)
        link(scope_key, _norm(title))

    # Scoped-Rules.md başlıklarından doğrudan kapsam türet
    headings_by_norm: dict[str, str] = {}
    for heading in _scoped_headings(vault):
        slug = _norm(heading)
        if not slug:
            continue
        headings_by_norm[slug] = heading
        target = aliases.get(slug, slug)
        scopes[slug] = heading
        scopes[target] = heading
        link(target, slug)
        if slug != target:
            heading_norms.setdefault(slug, set()).update(heading_norms.get(target, set()))

    # hybrid-projects.json projelerini ve takma adlarını kapsamlara bağla
    for proj_id, item in _load_manifest_projects(vault).items():
        if not isinstance(proj_id, str) or not isinstance(item, dict):
            continue
        proj_norm = _norm(proj_id)
        target = aliases.get(proj_norm, proj_norm)
        raw_aliases = [proj_id, *(a for a in item.get("aliases", []) if isinstance(a, str))]
        heading = next(
            (headings_by_norm[_norm(name)] for name in raw_aliases if _norm(name) in headings_by_norm),
            None,
        )
        if heading is None:
            heading = scopes.get(target) or next(
                (a for a in item.get("aliases", []) if isinstance(a, str) and a.strip()),
                proj_id,
            )
        scopes[target] = heading
        scopes[proj_norm] = heading
        for name in raw_aliases:
            link(target, _norm(name))
        if proj_norm != target:
            heading_norms.setdefault(proj_norm, set()).update(heading_norms.get(target, set()))

    return scopes, aliases, heading_norms


SCOPES, _, _ = _scope_tables(_DEFAULT_VAULT)


def project_scope(project: str | None, vault: Path | None = None) -> str | None:
    name = _norm(project)
    if not name:
        return None
    _, aliases, _ = _scope_tables(vault or _DEFAULT_VAULT)
    return aliases.get(name)


def read_rules(vault: Path, project: str | None = None,
               scopes: tuple[str, ...] = ()) -> list[str]:
    companion = vault / "🔮 850-Companion"
    common = companion / "Kurallar.md"
    lines = common.read_text(encoding="utf-8").splitlines() if common.is_file() else []
    rules = [line.strip() for line in lines if line.strip().startswith("- **kural:**")]
    vault_scopes, aliases, heading_norms = _scope_tables(vault)
    selected = set(scopes)
    scope = project_scope(project, vault=vault)
    if scope:
        selected.add(scope)
    scoped = companion / "Scoped-Rules.md"
    if selected and scoped.is_file():
        wanted_titles = {vault_scopes[s] for s in selected if s in vault_scopes}
        wanted_norms = set(selected)
        for s in selected:
            wanted_norms.update(heading_norms.get(s, ()))
        active = False
        for line in scoped.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                heading = line[3:].strip()
                heading_norm = _norm(heading)
                active = (
                    heading in wanted_titles
                    or heading_norm in wanted_norms
                    or aliases.get(heading_norm) in selected
                )
            elif active and line.strip().startswith("- **kural:**"):
                rules.append(line.strip())
    return list(dict.fromkeys(rules))


def main() -> None:
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--vault", type=Path, default=_DEFAULT_VAULT)
    known, _ = pre.parse_known_args()
    vault_scopes, _, _ = _scope_tables(known.vault)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=_DEFAULT_VAULT)
    parser.add_argument("--project", default=os.environ.get("AI_PROJECT") or os.environ.get("PROJECT_NAME"))
    parser.add_argument("--scope", action="append", choices=vault_scopes, default=[])
    args = parser.parse_args()
    print("\n".join(read_rules(args.vault, args.project, tuple(args.scope))))


if __name__ == "__main__":
    main()
