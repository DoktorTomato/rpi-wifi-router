from __future__ import annotations

from pathlib import Path
from typing import Any, List

import jsonschema

from .document import load_json
from ..errors import Problem

SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "schema.json"


def _join(parts) -> str:
    return ".".join(str(p) for p in parts)


def _describe(err) -> str:
    # Never quote the rejected value: it may be a passphrase.
    rule, expected = err.validator, err.validator_value
    if rule == "required":
        missing = [name for name in expected if name not in err.instance]
        return "missing field: %s" % ", ".join(missing)
    if rule == "additionalProperties":
        unknown = sorted(set(err.instance) - set(err.schema.get("properties", {})))
        return "unknown field: %s" % ", ".join(unknown)
    templates = {
        "type": "must be of type %s",
        "enum": "must be one of %s",
        "const": "must be %s",
        "minimum": "must be at least %s",
        "maximum": "must be at most %s",
        "minLength": "must have at least %s characters",
        "maxLength": "must have at most %s characters",
        "maxItems": "must have at most %s items",
    }
    if rule in templates:
        return templates[rule] % (expected,)
    return "has an invalid format"


def _control_characters(value: Any, path: List[Any]) -> List[Problem]:
    # Schema patterns allow a trailing newline, and every string ends up in a line-based file.
    if isinstance(value, str):
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            return [Problem(_join(path), "must not contain control characters")]
        return []
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    else:
        return []
    return [p for key, child in items for p in _control_characters(child, path + [key])]


def check_structure(doc: Any) -> List[Problem]:
    validator = jsonschema.Draft7Validator(load_json(SCHEMA_PATH))
    errors = sorted(validator.iter_errors(doc), key=lambda e: _join(e.absolute_path))
    problems = [Problem(_join(e.absolute_path), _describe(e)) for e in errors]
    return problems + _control_characters(doc, [])
