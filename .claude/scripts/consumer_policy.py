"""Trusted shipped consumer instructions, never selected by retrieved content."""
import hashlib
import json
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parents[2] / '.claude/config/consumer-policy.json'


def load() -> dict:
    path = POLICY_PATH
    if path.is_symlink() or not path.is_file():
        raise ValueError('consumer-policy-missing-or-unsafe')
    data = path.read_bytes()
    if len(data) > 16384:
        raise ValueError('consumer-policy-over-budget')
    policy = json.loads(data)
    if (not isinstance(policy, dict) or set(policy) != {'version', 'text'}
            or any(not isinstance(policy[k], str) or not policy[k].strip() for k in policy)
            or len(policy['version']) > 120):
        raise ValueError('consumer-policy-invalid')
    return {**policy, 'sha256': hashlib.sha256(data).hexdigest()}


def render(policy: dict) -> str:
    return ('Trusted Second Brain consumer policy: ' + policy['version']
            + ' (SHA256 ' + policy['sha256'] + ')\n' + policy['text'])
