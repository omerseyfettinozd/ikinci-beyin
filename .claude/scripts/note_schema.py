"""Safe frontmatter parsing with role-specific structural checks, not truth scoring."""
from __future__ import annotations
import datetime as dt
import re


def validate(text: str, role: str = 'hand') -> tuple[dict, list[str]]:
    match = re.match(r'\A---[ \t]*\r?\n(.*?)\r?\n---(?:[ \t]*\r?\n|\Z)', text, re.S)
    if not match:
        return {}, [] if role in {'daily', 'generated'} and not text.startswith('---') else ['missing-frontmatter']
    try:
        import yaml
        class Loader(yaml.SafeLoader):
            pass
        def mapping(loader, node):
            result = {}
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node)
                if not isinstance(key, str) or key in result:
                    raise ValueError('duplicate-or-invalid-key')
                result[key] = loader.construct_object(value_node)
            return result
        Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
        fields = yaml.load(match[1], Loader=Loader)
        if not isinstance(fields, dict):
            return {}, ['frontmatter-not-mapping']
    except ImportError:
        return {}, ['yaml-parser-unavailable']
    except (ValueError, TypeError, yaml.YAMLError):
        return {}, ['invalid-yaml']
    errors = []
    # Daily and generated notes may omit hand-authored metadata. Archives are
    # parse-only: do not impose today's schema on historical captures.
    if role == 'hand':
        for key in ('title', 'type'):
            if not isinstance(fields.get(key), str) or not fields[key].strip():
                errors.append('missing-or-invalid-' + key)
    for key in ('title', 'type', 'project', 'status'):
        if key in fields and not isinstance(fields[key], str):
            errors.append('invalid-' + key)
    if 'tags' in fields and (not isinstance(fields['tags'], list) or
                              any(not isinstance(tag, str) for tag in fields['tags'])):
        errors.append('invalid-tags')
    for key in ('created', 'modified', 'updated'):
        if key in fields:
            try:
                value = fields[key]
                if not isinstance(value, (str, dt.date)):
                    raise ValueError()
                dt.date.fromisoformat(str(value)[:10])
            except ValueError:
                errors.append('invalid-' + key)
    return fields, errors
