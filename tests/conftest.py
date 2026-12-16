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


def bridge(**changes):
    return patched({"active_mode": "bridge", "profiles": {"bridge": changes}})


def station(**changes):
    return patched({"active_mode": "station", "profiles": {"station": changes}})
