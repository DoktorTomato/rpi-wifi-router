import copy
from pathlib import Path

import pytest

from manager.core.document import load_json, merge_patch

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = load_json(ROOT / "config" / "default.json")


@pytest.fixture
def config():
    return copy.deepcopy(DEFAULT)


def patched(patch):
    return merge_patch(DEFAULT, patch)


def router(**changes):
    return patched({"profiles": {"router": changes}})


IOT = {
    "enabled": True,
    "passphrase": "iot-passphrase",
    "address": "192.168.20.1",
    "prefix": 24,
    "range_start": "192.168.20.50",
    "range_end": "192.168.20.150",
}


def iot_router(**changes):
    """Router document with the IoT segment on; changes patch the iot section."""
    return router(iot={**IOT, **changes})


def bridge(**changes):
    return patched({"active_mode": "bridge", "profiles": {"bridge": changes}})


def station(**changes):
    return patched({"active_mode": "station", "profiles": {"station": changes}})
