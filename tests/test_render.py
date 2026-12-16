"""Golden files. Regenerate with UPDATE_GOLDEN=1 and review the diff."""
import os
import shutil

import pytest

from conftest import DEFAULT, ROOT, bridge, iot_router, patched, router, station
from manager.core.channels import Capabilities
from manager.core.derive import derive
from manager.core.files import FILES
from manager.core.render import TEMPLATES, keyfile_string, render, ssid_bytes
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
    "router_iot": iot_router(),
    "bridge_default": bridge(),
    "bridge_static": bridge(management={
        "method": "static", "address": "192.168.1.5", "prefix": 24, "gateway": "192.168.1.1", "dns": ["192.168.1.1"],
    }),
    "station_default": station(),
    "station_wpa3_static": station(
        uplink={"ssid": "Дім;#1", "security": "wpa3-sae", "passphrase": " a\\b;c#d ", "hidden": True},
        wan={"method": "static", "address": "192.168.1.57", "prefix": 24, "gateway": "192.168.1.1"},
        lan={"dns": {"upstreams": ["1.1.1.1"]}},
        wan_ssh=True,
    ),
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


def secret_line(doc):
    """The rendered line that carries the active profile's passphrase, or None for an open network."""
    profile = doc["profiles"][doc["active_mode"]]
    if doc["active_mode"] == "station":
        uplink = profile["uplink"]
        return None if uplink["security"] == "open" else ("psk=" + keyfile_string(uplink["passphrase"])).encode()
    if doc["active_mode"] == "router" and profile["iot"]["enabled"]:
        return b"keyid=main 00:00:00:00:00:00 " + derive(doc)["wifi"]["psk"].encode()
    return b"wpa_passphrase=" + profile["wifi"]["passphrase"].encode()


@pytest.mark.parametrize("name", [n for n in CASES if secret_line(CASES[n])])
def test_files_with_the_passphrase_are_private(name):
    line = secret_line(CASES[name])
    rendered = render(prepare(CASES[name], Capabilities(dfs=True)))
    holders = [f for f in rendered if line in f.content]
    assert holders and all(f.perms == 0o600 for f in holders)


def test_keyfile_escaping():
    assert keyfile_string(" a\\b;c#d ") == "\\sa\\\\b;c#d\\s"
    assert keyfile_string("plain") == "plain"
    assert ssid_bytes("Дім") == "208;148;209;150;208;188;"
    assert ssid_bytes("Hi") == "72;105;"


def test_station_files():
    paths = {f.path for f in render(prepare(station()))}
    assert {
        "/etc/NetworkManager/system-connections/station-uplink.nmconnection",
        "/etc/NetworkManager/system-connections/station-lan.nmconnection",
        "/etc/dnsmasq.d/router.conf",
        "/etc/nftables.conf",
    } <= paths
    assert not any("hostapd" in p for p in paths)
    assert "/etc/NetworkManager/conf.d/99-unmanaged-wlan0.conf" not in paths


def test_open_uplink_has_no_security_section():
    uplink = next(f for f in render(prepare(station())) if f.path.endswith("station-uplink.nmconnection"))
    assert b"[wifi-security]" not in uplink.content and b"psk=" not in uplink.content


def test_order_of_lists_does_not_change_output():
    forwards = CASES["router_full"]["profiles"]["router"]["port_forwards"]
    base = patched({})
    base["profiles"]["router"]["port_forwards"] = list(forwards)
    reordered = patched({})
    reordered["profiles"]["router"]["port_forwards"] = list(reversed(forwards))
    assert tree(base) == tree(reordered)


def files_of(doc):
    return {f.path: f for f in render(prepare(doc))}


def test_iot_files_only_when_enabled():
    extra = {"/etc/hostapd/hostapd.wpa_psk", "/etc/systemd/system/hostapd.service.d/wifi-isolation.conf"}
    assert extra <= set(files_of(iot_router()))
    assert not extra & set(files_of(DEFAULT))


def test_iot_psk_file():
    f = files_of(iot_router())["/etc/hostapd/hostapd.wpa_psk"]
    model = derive(iot_router())
    assert f.perms == 0o600
    assert f.content.decode().splitlines() == [
        "keyid=main 00:00:00:00:00:00 " + model["wifi"]["psk"],
        "keyid=iot 00:00:00:00:00:00 " + model["iot"]["psk"],
    ]


def test_no_plain_passphrase_is_rendered_with_iot():
    blob = b"".join(f.content for f in files_of(iot_router()).values())
    assert b"iot-passphrase" not in blob and b"rpi-router-setup" not in blob


def test_iot_dhcp_does_not_depend_on_the_main_dhcp_server():
    doc = iot_router()
    doc["profiles"]["router"]["lan"]["dhcp"]["enabled"] = False
    text = files_of(doc)["/etc/dnsmasq.d/router.conf"].content.decode()
    assert "dhcp-range=tag:iot," in text and "tag:!iot" not in text


def nft(doc):
    return files_of(doc)["/etc/nftables.conf"].content.decode()


def test_unidentified_devices_are_dropped():
    text = nft(iot_router())
    segment = text[text.index("chain segment"):text.index("chain input")]
    assert "ether saddr != @iot_macs drop" in segment
    assert segment.index("ether saddr @main_macs accept") < segment.index("ether saddr != @iot_macs drop")


def test_iot_rules_come_before_the_general_accepts():
    text = nft(iot_router())
    assert text.index("ether saddr @iot_macs drop") < text.index("ipv6-icmp } accept")
    assert text.index("ip daddr { 10.0.0.0/8") < text.index('iifname "wlan0" oifname "eth0" accept')


IOT_TO_IOT = 'iifname "wlan0" ip saddr 192.168.20.0/24 ip daddr 192.168.20.0/24 '


def forward_chain(doc):
    text = nft(doc)
    return text[text.index("chain forward"):text.index("table ip nat")]


def test_iot_devices_cannot_reach_each_other_by_default():
    chain = forward_chain(iot_router())
    assert IOT_TO_IOT + "accept" not in chain
    # Before the established rule, so that turning the switch off also ends connections that are already open.
    assert chain.index(IOT_TO_IOT + "drop") < chain.index("ct state established")


def test_iot_devices_can_reach_each_other_when_allowed():
    chain = forward_chain(iot_router(allow_device_to_device=True))
    assert IOT_TO_IOT + "drop" not in chain
    # Before the rule that drops private networks, which also contain the IoT subnet.
    assert chain.index(IOT_TO_IOT + "accept") < chain.index("ip daddr { 10.0.0.0/8")


def test_allowing_iot_devices_changes_nothing_else():
    strict, open_ = files_of(iot_router()), files_of(iot_router(allow_device_to_device=True))
    assert [p for p in strict if strict[p].content != open_[p].content] == ["/etc/nftables.conf"]
    changed = set(nft(iot_router()).splitlines()) ^ set(nft(iot_router(allow_device_to_device=True)).splitlines())
    assert {line.strip() for line in changed if not line.strip().startswith("#")} == {
        IOT_TO_IOT + "drop", IOT_TO_IOT + "accept"
    }


def test_no_iot_sets_when_disabled():
    assert "macs" not in nft(DEFAULT) and "table arp" not in nft(DEFAULT)


def test_dhcp_from_an_old_address_reaches_the_router():
    # A device that changed segment asks to renew its old address. dnsmasq must get that to refuse it.
    text = nft(iot_router())
    segment = text[text.index("chain segment"):text.index("chain input")]
    dhcp = "fib daddr type { local, broadcast } udp dport 67 accept"
    assert segment.index("@main_macs " + dhcp) < segment.index("@main_macs ip saddr")
    unidentified = segment.index("ether saddr != @iot_macs drop")
    assert unidentified < segment.index("    " + dhcp) < segment.index("    ip saddr != ")


def test_dnsmasq_comes_back_after_a_crash_only_with_iot():
    path = "/etc/systemd/system/dnsmasq.service.d/keep-running.conf"
    text = {f.path: f.content.decode() for f in render(iot_router())}[path]
    assert "Restart=on-failure" in text
    assert "StartLimitIntervalSec=0" in text  # several new IoT devices in a row each restart it
    assert path not in {f.path for f in render(DEFAULT)}
