from __future__ import annotations

import copy
from typing import Any, Callable, Dict

from ..errors import ConfigError, Problem

CURRENT_VERSION = 1

# N -> function that turns a version N document into version N + 1
MIGRATIONS: Dict[int, Callable[[dict], dict]] = {}


def _fail(message: str) -> ConfigError:
    return ConfigError([Problem("schema_version", message)])


def migrate(doc: Any, migrations=MIGRATIONS, current: int = CURRENT_VERSION) -> dict:
    if not isinstance(doc, dict):
        raise ConfigError([Problem("", "config must be a JSON object")])
    version = doc.get("schema_version")
    if type(version) is not int:
        raise _fail("missing or not an integer")
    if version > current:
        raise _fail("version %d is newer than supported version %d" % (version, current))
    result = copy.deepcopy(doc)
    while version < current:
        if version not in migrations:
            raise _fail("no migration from version %d" % version)
        result = migrations[version](result)
        version += 1
        result["schema_version"] = version
    return result
