from __future__ import annotations

import copy
from typing import Any, Callable, Dict

from ..errors import ConfigError, Problem

CURRENT_VERSION = 2

# Must stay equal to profiles.station in config/default.json (a test checks it).
DEFAULT_STATION_PROFILE = {
    "uplink": {"ssid": "Home-WiFi", "security": "open", "hidden": False},
    "wan": {"method": "dhcp"},
    "lan": {
        "address": "192.168.77.1",
        "prefix": 24,
        "dhcp": {
            "enabled": True,
            "range_start": "192.168.77.50",
            "range_end": "192.168.77.150",
            "lease_time": "12h",
            "reservations": [],
        },
        "dns": {"cache_size": 1000, "upstreams": []},
    },
    "wan_ssh": False,
}


def v1_to_v2(doc: dict) -> dict:
    """Version 1 had an empty placeholder for the station profile."""
    profiles = doc.get("profiles")
    if isinstance(profiles, dict) and profiles.get("station") in ({}, None):
        profiles["station"] = copy.deepcopy(DEFAULT_STATION_PROFILE)
    return doc


# N -> function that turns a version N document into version N + 1
MIGRATIONS: Dict[int, Callable[[dict], dict]] = {1: v1_to_v2}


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
