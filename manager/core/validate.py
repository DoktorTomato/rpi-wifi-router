from __future__ import annotations

from typing import Any, List

from .channels import Capabilities
from ..errors import ConfigError, Problem
from .migrate import migrate
from .rules import check_rules
from .schema_validator import check_structure


def validate(doc: Any, caps: Capabilities = Capabilities()) -> List[Problem]:
    """Problems of a current-version document; empty means it can be applied."""
    return check_structure(doc) or check_rules(doc, caps)


def prepare(doc: Any, caps: Capabilities = Capabilities()) -> dict:
    """Migrate and validate, or raise ConfigError."""
    migrated = migrate(doc)
    problems = validate(migrated, caps)
    if problems:
        raise ConfigError(problems)
    return migrated
