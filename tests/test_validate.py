import pytest

from conftest import DEFAULT, bridge, iot_router, patched, router, station
from manager.core.channels import Capabilities
from manager.core.derive import derive, wpa_psk
from manager.core.document import merge_patch
from manager.core.validate import prepare, validate
from manager.errors import ConfigError

STATIC_WAN = {"method": "static", "address": "203.0.113.10", "prefix": 24, "gateway": "203.0.113.1"}


def paths(doc, **kwargs):
    return [p.path for p in validate(doc, **kwargs)]


def forward(**changes):
    return dict({"protocol": "tcp", "external_port": 8080, "internal_ip": "192.168.10.20"}, **changes)


def lan(**changes):
    return router(lan=changes)


def wifi(**changes):
    return router(wifi=changes)


def test_defaults_are_valid_in_both_modes():
    assert validate(DEFAULT) == []
    assert validate(bridge()) == []


def test_full_router_profile_is_valid():
    doc = router(
        wan=STATIC_WAN,
        lan={
            "dns": {"upstreams": ["1.1.1.1"]},
            "dhcp": {"reservations": [{"mac": "AA:BB:CC:00:00:01", "ip": "192.168.10.20", "hostname": "nas"}]},
        },
        wan_ssh=True,
        port_forwards=[forward(internal_port=80), forward(protocol="udp", external_port=6000, external_port_end=6010)],
    )
    assert validate(doc) == []


def uplink(**changes):
    """Inactive station profile (router stays active): only the structure is checked."""
    return patched({"profiles": {"station": {"uplink": changes}}})


@pytest.mark.parametrize("doc, path", [
    (uplink(security="wpa2-psk"), "profiles.station.uplink"),
    (uplink(security="wep"), "profiles.station.uplink.security"),
    (uplink(passphrase="short"), "profiles.station.uplink.passphrase"),
    (patched({"profiles": {"station": {"nat": {"enabled": True}}}}), "profiles.station"),
])
def test_station_structure(doc, path):
    assert path in paths(doc)


def test_station_default_is_valid():
    assert validate(station()) == []


@pytest.mark.parametrize("doc, path", [
    (station(uplink={"ssid": "і" * 17}), "profiles.station.uplink.ssid"),
    (station(wan=dict(STATIC_WAN, address="192.168.77.10", gateway="192.168.77.9"),
             lan={"dns": {"upstreams": ["1.1.1.1"]}}), "profiles.station.wan.address"),
    (station(wan=STATIC_WAN), "profiles.station.lan.dns.upstreams"),
    (station(lan={"dhcp": {"range_start": "192.168.77.200"}}), "profiles.station.lan.dhcp.range_start"),
    (station(lan={"address": "192.168.77.0"}), "profiles.station.lan.address"),
])
def test_station_rules(doc, path):
    assert path in paths(doc)


def test_station_cyrillic_ssid_within_32_bytes_is_valid():
    assert validate(station(uplink={"ssid": "і" * 11})) == []


def test_station_ignores_ap_capability():
    assert validate(station(), Capabilities(ap=False)) == []


def test_station_structure_accepts_secured_uplink():
    assert validate(uplink(security="wpa3-sae", passphrase="long-enough")) == []


def test_inactive_profile_is_only_checked_structurally():
    broken_rule = {"profiles": {"bridge": {"wifi": {"channel": 14}}}}
    assert validate(patched(broken_rule)) == []
    assert paths(patched(dict(broken_rule, active_mode="bridge"))) == ["profiles.bridge.wifi.channel"]
    assert paths(patched({"profiles": {"bridge": {"wifi": {"channel": "six"}}}})) == ["profiles.bridge.wifi.channel"]


@pytest.mark.parametrize("doc, path", [
    (lan(address="192.168.10.0"), "profiles.router.lan.address"),
    (lan(address="999.1.1.1"), "profiles.router.lan.address"),
    (lan(address="127.0.0.1"), "profiles.router.lan.address"),
    (lan(dhcp={"range_end": "192.168.11.1"}), "profiles.router.lan.dhcp.range_end"),
    (lan(dhcp={"range_start": "192.168.10.200"}), "profiles.router.lan.dhcp.range_start"),
    (lan(dhcp={"range_start": "192.168.10.1"}), "profiles.router.lan.dhcp.range_start"),
    (lan(dns={"upstreams": ["192.168.10.1"]}), "profiles.router.lan.dns.upstreams.0"),
    (router(wan=STATIC_WAN), "profiles.router.lan.dns.upstreams"),
    (router(wan=dict(STATIC_WAN, gateway="198.51.100.1"), lan={"dns": {"upstreams": ["1.1.1.1"]}}),
     "profiles.router.wan.gateway"),
    (router(wan=dict(STATIC_WAN, address="192.168.10.7", gateway="192.168.10.9"),
            lan={"dns": {"upstreams": ["1.1.1.1"]}}), "profiles.router.wan.address"),
    (router(wan={"method": "static"}), "profiles.router.wan"),
    (router(port_forwards=[forward(internal_ip="192.168.20.5")]), "profiles.router.port_forwards.0.internal_ip"),
    (router(port_forwards=[forward(internal_ip="192.168.10.1")]), "profiles.router.port_forwards.0.internal_ip"),
    (router(port_forwards=[forward(external_port_end=8000)]), "profiles.router.port_forwards.0.external_port_end"),
    (router(port_forwards=[forward(external_port_end=8090, internal_port=80)]),
     "profiles.router.port_forwards.0.internal_port"),
    (router(port_forwards=[forward(external_port_end=8090), forward(external_port=8085)]),
     "profiles.router.port_forwards.1.external_port"),
    (router(port_forwards=[forward(external_port=22)], wan_ssh=True),
     "profiles.router.port_forwards.0.external_port"),
    (router(port_forwards=[forward()], nat={"enabled": False}), "profiles.router.port_forwards"),
    (router(iot={"enabled": True}), "profiles.router.iot"),  # no passphrase
    (iot_router(address="192.168.10.129"), "profiles.router.iot.address"),  # overlaps the LAN
    (iot_router(range_start="192.168.21.50"), "profiles.router.iot.range_start"),  # outside the subnet
    (iot_router(range_start="192.168.20.160"), "profiles.router.iot.range_start"),  # after range_end
    (iot_router(range_start="192.168.20.1"), "profiles.router.iot.range_start"),  # contains the router
    (iot_router(passphrase="rpi-router-setup"), "profiles.router.iot.passphrase"),  # same as the main Wi-Fi
    (wifi(channel=14), "profiles.router.wifi.channel"),
    (wifi(band="5", channel=6), "profiles.router.wifi.channel"),
    (wifi(ssid="і" * 17), "profiles.router.wifi.ssid"),
    (patched({"shared": {"country": "US"}}), "shared.country"),
    (bridge(management={"method": "static", "address": "10.0.0.255", "prefix": 24}),
     "profiles.bridge.management.address"),
])
def test_rejected(doc, path):
    assert path in paths(doc)


def test_duplicate_reservations():
    entries = [{"mac": "aa:bb:cc:00:00:01", "ip": "192.168.10.20"}, {"mac": "AA:BB:CC:00:00:01", "ip": "192.168.10.20"}]
    found = paths(lan(dhcp={"reservations": entries}))
    assert "profiles.router.lan.dhcp.reservations.1.ip" in found
    assert "profiles.router.lan.dhcp.reservations.1.mac" in found


def test_dfs_depends_on_hardware():
    doc = wifi(band="5", channel=52)
    assert paths(doc) == ["profiles.router.wifi.channel"]
    assert validate(doc, Capabilities(dfs=True)) == []


@pytest.mark.parametrize("doc", [
    wifi(ssid="home\nwpa=0"),
    wifi(passphrase="password1\n"),
    lan(dhcp={"lease_time": "12h\n"}),
    patched({"shared": {"hostname": "router\n"}}),
    lan(dns={"upstreams": ["1.1.1.1\n"]}),
])
def test_control_characters_are_rejected(doc):
    assert any("control characters" in p.message for p in validate(doc))


@pytest.mark.parametrize("doc", [
    wifi(passphrase="s3cret"),
    wifi(passphrase="s3cret-пароль"),
    wifi(passphrase=12345),
    patched({"profiles": {"router": {"wifi": ["s3cret"]}}}),
])
def test_errors_never_quote_secrets(doc):
    with pytest.raises(ConfigError) as caught:
        prepare(doc)
    assert "s3cret" not in str(caught.value)
    assert "12345" not in str(caught.value)


def test_old_flat_config_is_rejected():
    assert validate({"schema_version": 1, "mode": "router", "wifi": {}})


def test_iot_enabled_is_valid():
    assert validate(iot_router()) == []


def test_iot_device_to_device_is_optional_and_off_by_default():
    assert validate(iot_router(allow_device_to_device=True)) == []
    assert paths(iot_router(allow_device_to_device="yes")) == ["profiles.router.iot.allow_device_to_device"]
    doc = iot_router()
    doc["profiles"]["router"]["iot"].pop("allow_device_to_device", None)  # saved before the switch existed
    assert validate(doc) == [] and derive(doc)["iot"]["allow_device_to_device"] is False


def test_stored_documents_without_iot_fields_stay_valid():
    doc = patched({})
    doc["profiles"]["router"]["iot"] = {"enabled": False}
    assert validate(doc) == []


def test_iot_overlapping_static_wan():
    doc = merge_patch(iot_router(), {"profiles": {"router": {
        "wan": {"method": "static", "address": "192.168.20.9", "prefix": 24, "gateway": "192.168.20.254"},
        "lan": {"dns": {"upstreams": ["1.1.1.1"]}},
    }}})
    assert paths(doc) == ["profiles.router.iot.address"]


def test_iot_rules_are_skipped_when_off():
    assert validate(iot_router(enabled=False, address="192.168.10.129")) == []


def test_wpa_psk_matches_the_ieee_test_vector():
    assert wpa_psk("password", "IEEE") == "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"


@pytest.mark.parametrize("doc", [DEFAULT, bridge(), station()])
def test_iot_is_none_when_off(doc):
    assert derive(doc)["iot"] is None


def test_iot_render_model():
    doc = iot_router()
    del doc["profiles"]["router"]["iot"]["lease_time"]
    model = derive(doc)
    assert model["lan"]["network"] == "192.168.10.0/24"
    assert model["iot"] == {
        "address": "192.168.20.1",
        "prefix": 24,
        "netmask": "255.255.255.0",
        "network": "192.168.20.0/24",
        "range_start": "192.168.20.50",
        "range_end": "192.168.20.150",
        "lease_time": "12h",
        "psk": wpa_psk("iot-passphrase", "RPi-Router-Setup"),
        "allow_device_to_device": False,
    }
    assert model["wifi"]["psk"] == wpa_psk("rpi-router-setup", "RPi-Router-Setup")
