"""Golden files. Regenerate with UPDATE_GOLDEN=1 and review the diff."""
import os
import shutil

import pytest

from conftest import DEFAULT, ROOT, bridge, patched, router
from manager.core.channels import Capabilities
from manager.core.files import FILES
from manager.core.render import TEMPLATES, render
from manager.core.validate import prepare

GOLDEN = ROOT / "tests" / "golden"

CASES = {
    "router_default": DEFAULT,
    "router_full": router(
        wan={"method": "static", "address": "203.0.113.10", "prefix": 24, "gateway": "203.0.113.1"},
        lan={
            "dns": {"upstreams": ["1.1.1.1", "9.9.9.9"]},
            "dhcp": {"reservations": [
                {"mac": "AA:BB:CC:00:00:02", "ip": "192.168.10.21"},
                {"mac": "AA:BB:CC:00:00:01", "ip": "192.168.10.20", "hostname": "nas"},
            ]},
        },
        wifi={"ssid": "Дім", "passphrase": "test-passphrase", "band": "5", "channel": 52},
        wan_ssh=True,
        port_forwards=[
            {"protocol": "udp", "external_port": 6000, "external_port_end": 6010, "internal_ip": "192.168.10.21"},
            {"protocol": "tcp", "external_port": 8080, "internal_ip": "192.168.10.20", "internal_port": 80},
        ],
    ),
    "bridge_default": bridge(),
    "bridge_static": bridge(management={
        "method": "static", "address": "192.168.1.5", "prefix": 24, "gateway": "192.168.1.1", "dns": ["192.168.1.1"],
    }),
}


def tree(doc):
    return {f.path.lstrip("/"): f.content for f in render(prepare(doc, Capabilities(dfs=True)))}


@pytest.mark.parametrize("name", CASES)
def test_golden(name):
    actual = tree(CASES[name])
    folder = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN"):
        shutil.rmtree(folder, ignore_errors=True)
        for path, content in actual.items():
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    expected = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    assert actual == expected


def test_every_template_is_listed():
    on_disk = {
        p.relative_to(TEMPLATES).as_posix()
        for p in TEMPLATES.rglob("*")
        if p.is_file() and p.name != "desc.md" and not p.name.startswith(".")
    }
    assert on_disk == {f.template for f in FILES}


@pytest.mark.parametrize("name", CASES)
def test_files_with_the_passphrase_are_private(name):
    doc = CASES[name]
    secret = doc["profiles"][doc["active_mode"]]["wifi"]["passphrase"].encode()
    rendered = render(prepare(doc, Capabilities(dfs=True)))
    holders = [f for f in rendered if b"wpa_passphrase=" + secret in f.content]
    assert holders and all(f.perms == 0o600 for f in holders)


def test_order_of_lists_does_not_change_output():
    forwards = CASES["router_full"]["profiles"]["router"]["port_forwards"]
    base = patched({})
    base["profiles"]["router"]["port_forwards"] = list(forwards)
    reordered = patched({})
    reordered["profiles"]["router"]["port_forwards"] = list(reversed(forwards))
    assert tree(base) == tree(reordered)
