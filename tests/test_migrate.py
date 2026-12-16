import copy

import pytest

from conftest import DEFAULT
from manager.core.migrate import DEFAULT_STATION_PROFILE, migrate
from manager.errors import ConfigError


def v1(doc=DEFAULT, station=None):
    old = copy.deepcopy(doc)
    old["schema_version"] = 1
    old["profiles"]["station"] = {} if station is None else station
    return old


def v0_to_v1(doc):
    doc["active_mode"] = doc.pop("mode")
    return doc


def test_current_version_is_unchanged(config):
    assert migrate(config) == config


def test_v1_document_gets_default_station_profile():
    result = migrate(v1())
    assert result["schema_version"] == 2
    assert result["profiles"]["station"] == DEFAULT["profiles"]["station"]
    assert result["profiles"]["router"] == DEFAULT["profiles"]["router"]


def test_migration_default_matches_default_json():
    assert DEFAULT_STATION_PROFILE == DEFAULT["profiles"]["station"]


def test_v1_to_v2_keeps_existing_station_profile():
    custom = {"uplink": {"ssid": "x"}}
    assert migrate(v1(station=custom))["profiles"]["station"] == custom


def test_old_version_is_migrated_without_touching_the_input():
    old = {"schema_version": 0, "mode": "router"}
    assert migrate(old, {0: v0_to_v1}, current=1) == {"schema_version": 1, "active_mode": "router"}
    assert old == {"schema_version": 0, "mode": "router"}


def test_migrations_are_chained():
    chain = {0: v0_to_v1, 1: lambda d: dict(d, added=True)}
    result = migrate({"schema_version": 0, "mode": "bridge"}, chain, current=2)
    assert result == {"schema_version": 2, "active_mode": "bridge", "added": True}


@pytest.mark.parametrize("doc", [
    {}, {"schema_version": "1"}, {"schema_version": True}, {"schema_version": 3},
    {"schema_version": 0}, [], None,
])
def test_rejected(doc):
    with pytest.raises(ConfigError):
        migrate(doc)
