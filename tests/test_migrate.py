import pytest

from manager.core.migrate import migrate
from manager.errors import ConfigError


def v0_to_v1(doc):
    doc["active_mode"] = doc.pop("mode")
    return doc


def test_current_version_is_unchanged(config):
    assert migrate(config) == config


def test_old_version_is_migrated_without_touching_the_input():
    old = {"schema_version": 0, "mode": "router"}
    assert migrate(old, {0: v0_to_v1}) == {"schema_version": 1, "active_mode": "router"}
    assert old == {"schema_version": 0, "mode": "router"}


def test_migrations_are_chained():
    chain = {0: v0_to_v1, 1: lambda d: dict(d, added=True)}
    result = migrate({"schema_version": 0, "mode": "bridge"}, chain, current=2)
    assert result == {"schema_version": 2, "active_mode": "bridge", "added": True}


@pytest.mark.parametrize("doc", [
    {}, {"schema_version": "1"}, {"schema_version": True}, {"schema_version": 2},
    {"schema_version": 0}, [], None,
])
def test_rejected(doc):
    with pytest.raises(ConfigError):
        migrate(doc)
