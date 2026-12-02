"""Tag-noise stripping and secret redaction shared by flush and maintain.

flush.strip_tag_noise and memory_maintain.clean converged on the same
substitution list; this module owns the single copy. Both wrappers keep
their exact historical behavior (covered by test_redact parity table).
"""

from __future__ import annotations

import re


# Hizli on-eleme. Yukaridaki zincir 27 regex uygular; bunlarin **hicbiri**
# metinde olmadiginda sonuc degismez. Vault metinlerinin cogu etiket
# veya sifre tasimadigi icin 27 regex'i calistirmak bosuna is; sifir maliyetli
# bir `in` taramasiyla atlanir. Profil: 3750 cagrida 103k `re.sub` (270 ms).
_TRIGGERS = (
    "<!--",
    "<think",
    "<thought",
    "<antml",
    "<ADDITIONAL_METADATA",
    "</ADDITI",
    "<USER_REQUEST",
    "</USER_REQUEST",
    "<original_task",
    "</original_task",
    "<user_information",
    "</user_information",
    "<user_rules",
    "</user_rules",
    "<user_context",
    "</user_context",
    "<instructions",
    "</instructions",
    "<user_assistant",
    "</user_assistant",
    "<prior_attempt",
    "</prior_attempt",
    "<Identity>",
    "</Identity>",
    "<subagent_reminder",
    "</subagent_reminder",
    "ghp_",
    "github_pat_",
    "sk-ant-",
    "AIza",
    "AKIA",
    "discord.com/api/webhooks",
    "hooks.slack.com/services",
    "-----BEGIN",
    "LLM_",
    # `sk-` ve `<` yalnizca kuyruk sonu etiket kalintilari icin gerekli.
    "sk-",
    "<",
)


def _core(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ""
    for trigger in _TRIGGERS:
        if trigger in text:
            break
    else:
        return text
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    text = re.sub(r"<(?:think|thought|antml:thinking)>.*?(?:</(?:think|thought|antml:thinking)>|$)", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(
        r"<ADDITIONAL_METADATA>.*?(?:</ADDITIONAL_METADATA>|</?ADDITI[^>]*>|/?>|$)",
        "",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(r"</?ADDITI[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?USER_REQUEST>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?original_task>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?user_information>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?user_rules>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(?:user_)?context>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?user_assistant>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?instructions>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?prior_attempt>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?Identity>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?subagent_reminder>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"ghp_[A-Za-z0-9_]{20,}", "[REDACTED_TOKEN]", text)
    text = re.sub(r"github_pat_[A-Za-z0-9_]{20,}", "[REDACTED_TOKEN]", text)
    text = re.sub(r"sk-ant-[A-Za-z0-9_-]{10,}", "[REDACTED_TOKEN]", text)
    text = re.sub(r"sk-[A-Za-z0-9_-]{20,}", "[REDACTED_TOKEN]", text)
    text = re.sub(r"AIza[0-9A-Za-z-_]{35}", "[REDACTED_TOKEN]", text)
    text = re.sub(r"AKIA[0-9A-Z]{16}", "[REDACTED_TOKEN]", text)
    text = re.sub(r"https?://discord\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+", "[REDACTED_WEBHOOK]", text)
    text = re.sub(r"https?://hooks\.slack\.com/services/[A-Za-z0-9/]+", "[REDACTED_WEBHOOK]", text)
    text = re.sub(r"-----BEGIN (?:RSA |OPENSSH |EC |DSA |PGP )?PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]", text)
    text = re.sub(r"LLM_[A-Za-z0-9_-]{10,}", "[REDACTED_MUSE_KEY]", text)
    text = re.sub(r"\s*</?[A-Za-z0-9_]*$", "", text)
    return text


def strip_tag_noise(text: str) -> str:
    """Remove agent wrapper tags, XML metadata blocks, sensitive tokens, and system noise."""
    if not isinstance(text, str):
        return ""
    return _core(text).strip()


def clean(value: str) -> str:
    """Maintain-pipeline variant: also strips backticks and collapses whitespace."""
    value = re.sub(r"`+", "", value)
    value = _core(value)
    value = re.sub(r"\s+", " ", value).strip()
    return value
