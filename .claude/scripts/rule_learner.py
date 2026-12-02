#!/usr/bin/env python3
"""Autonomous rule learner and reflex engine for İkinci Beyin."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import tempfile
from pathlib import Path
import _portalock

VAULT = Path(__file__).resolve().parents[2]
RULES_PATH = VAULT / "🔮 850-Companion" / "Kurallar.md"

CUE_PATTERNS = [
    re.compile(r"\[kural\]\s*(.+)", re.IGNORECASE),
    re.compile(r"\[öğrenilen\]\s*(.+)", re.IGNORECASE),
    re.compile(r"\[rule\]\s*(.+)", re.IGNORECASE),
    re.compile(r"\[learned\]\s*(.+)", re.IGNORECASE),
    re.compile(r"^(?:kural|rule)\s*[:：]\s*(.+)", re.IGNORECASE),
    re.compile(r"(?:bundan sonra|artık)\s+(.+)", re.IGNORECASE),
    re.compile(r"(?:her zaman|kesinlikle|daima|hep)\s+(.+)", re.IGNORECASE),
    re.compile(r"(?:asla|kesinlikle yapma|kullanma)\s+(.+)", re.IGNORECASE),
    re.compile(r"(?:şunu yapma|bunu yapma|böyle istemiyorum)\s*[:：,]?\s*(.+)?", re.IGNORECASE),
    re.compile(r"(?:always|never|do not|don't)\s+(.+)", re.IGNORECASE),
]


def load_rules(path: Path = RULES_PATH) -> str:
    if not path.exists():
        return "# Kurallar\n\n## Kurallar\n"
    return path.read_text(encoding="utf-8")


def save_rules(text: str, path: Path = RULES_PATH) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        if path.exists():
            os.chmod(name, path.stat().st_mode & 0o777)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def add_rule(rule_text: str, reason_text: str = "", path: Path = RULES_PATH) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _portalock.lock_path_for(path).open("a+") as lock, _portalock.exclusive(lock):
        return _add_rule_locked(rule_text, reason_text, path)


def _add_rule_locked(rule_text: str, reason_text: str, path: Path) -> bool:
    content = load_rules(path)
    clean_rule = rule_text.strip()
    clean_rule = re.sub(r"^\s*[-*+]\s*", "", clean_rule)
    clean_rule = re.sub(
        r"^(?:\*\*)?(?:kural|rule|öğrenilen|learned)(?::\*\*|:\s*\*\*|\*\*:\s*|[:：]\s*)",
        "",
        clean_rule,
        flags=re.IGNORECASE,
    ).strip().rstrip(".")
    if not clean_rule:
        return False

    # Check if already present
    if clean_rule.casefold() in content.casefold():
        return False

    today = dt.date.today().isoformat()
    reason_part = f" **neden:** {reason_text.strip()}" if reason_text.strip() else ""
    new_entry = f"- **kural:** {clean_rule}.{reason_part} *(otonom öğrenildi: {today})*"

    # Look for ## Kurallar or ## Otonom Öğrenilen Refleksler
    heading_pattern = r"(##\s+(?:Kurallar|Otonom Öğrenilen Refleksler)\s*\n)"
    match = re.search(heading_pattern, content, re.IGNORECASE)
    if match:
        idx = match.end()
        updated = content[:idx] + new_entry + "\n" + content[idx:]
    else:
        updated = content.rstrip() + f"\n\n## Otonom Öğrenilen Refleksler\n\n{new_entry}\n"

    save_rules(updated, path)
    return True


def propose_rule(rule_text: str, reason_text: str = "", path: Path | None = None) -> bool:
    """Automatic extraction is reviewable evidence, never an active instruction."""
    candidate_path = path or RULES_PATH.with_name("Rule-Candidates.md")
    return add_rule(rule_text, reason_text, candidate_path)


def _is_valid_rule_candidate(rule: str) -> bool:
    if len(rule) <= 10 or rule.startswith("http"):
        return False
    lowered = rule.lower()
    if any(tag in lowered for tag in ["<user_request>", "</user_request>", "<additional_metadata>", "<think>", "<thought>", "<antml:thinking>", "http://", "https://"]):
        return False
    disallowed_prefixes = (
        "evet", "hayır", "olur", "burada devam edelim", "harika", "tamam",
        "tabii", "kesinlikle evet", "yemiyor", "diğer modellerden", "300-projects",
        "yalnızca step()", "bir daha asla token", "senin için sadece",
        "yes", "no", "sure", "okay", "alright", "task:"
    )
    if any(lowered.startswith(d) for d in disallowed_prefixes):
        return False
    if rule.endswith("?") or rule.startswith("#"):
        return False
    return True


def extract_rules_from_text(text: str) -> list[str]:
    candidates = []
    for line in text.splitlines():
        line = line.strip()
        for pat in CUE_PATTERNS:
            m = pat.search(line)
            if m and m.group(1):
                rule = m.group(1).strip()
                # Clean any lingering system tags
                rule = re.sub(r"<ADDITIONAL_METADATA>.*?(?:</ADDITIONAL_METADATA>|$)", "", rule, flags=re.DOTALL | re.IGNORECASE)
                rule = re.sub(r"</?USER_REQUEST>", "", rule, flags=re.IGNORECASE).strip()
                if _is_valid_rule_candidate(rule):
                    candidates.append(rule)
                    break
    return candidates


def scan_and_learn_from_transcript(transcript_path: Path, path: Path = RULES_PATH) -> list[str]:
    if not transcript_path.exists():
        return []
    added = []
    try:
        lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
        for raw in lines:
            if not raw.strip():
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            # Look at user explicit input
            if rec.get("type") == "USER_INPUT" or rec.get("source") == "USER_EXPLICIT":
                content = rec.get("content", "")
                for candidate in extract_rules_from_text(content):
                    if propose_rule(candidate, reason_text="Transkript adayı; kapsamı incelenmedi",
                                    path=path.with_name("Rule-Candidates.md")):
                        added.append(candidate)
    except OSError:
        pass
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")

    # learn
    p_learn = subparsers.add_parser("learn", help="Explicitly learn a new rule")
    p_learn.add_argument("--text", required=True, help="Rule description")
    p_learn.add_argument("--reason", default="", help="Rationale for rule")

    # scan
    p_scan = subparsers.add_parser("scan", help="Scan transcript or text file for rule cues")
    p_scan.add_argument("--transcript", type=Path, required=True, help="Path to transcript.jsonl")

    # list
    subparsers.add_parser("list", help="List current rules")

    args = parser.parse_args()
    cmd = args.command or "list"

    if cmd == "learn":
        if add_rule(args.text, args.reason):
            print(f"Learned new rule: {args.text}")
        else:
            print("Rule already exists or is empty.")

    elif cmd == "scan":
        new_rules = scan_and_learn_from_transcript(args.transcript)
        print(f"Scanned transcript. Proposed {len(new_rules)} candidate(s); active rules unchanged:")
        for r in new_rules:
            print(f"  - {r}")

    elif cmd == "list":
        print(load_rules())


if __name__ == "__main__":
    main()
