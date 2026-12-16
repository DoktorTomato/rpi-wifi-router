import pytest

from conftest import DEFAULT, bridge, iot_router, patched, router, station
from manager.core.plan import Action, hashes, make_plan
from manager.core.render import render

STATIC_WAN = {"method": "static", "address": "203.0.113.10", "prefix": 24, "gateway": "203.0.113.1"}
STATIC = router(wan=STATIC_WAN, lan={"dns": {"upstreams": ["1.1.1.1"]}})


def change(new, old=DEFAULT):
    return make_plan(new, hashes(render(old)), old)


def actions(plan):
    return [(a.service, a.verb) for a in plan.actions]


def test_nothing_changed():
    plan = change(DEFAULT)
    assert plan.empty and plan.actions == () and plan.risky == ()


def test_editing_an_inactive_profile_does_nothing():
    plan = change(patched({"profiles": {"bridge": {"wifi": {"channel": 11}}}}))
    assert plan.empty and plan.risky == ()


@pytest.mark.parametrize("new, service, verb, risky", [
    (router(port_forwards=[{"protocol": "tcp", "external_port": 80, "internal_ip": "192.168.10.20"}]),
     "nftables", "reload", ()),
    (router(wan_ssh=True), "nftables", "reload", ("wan_ssh",)),
    (router(lan={"dhcp": {"lease_time": "1h"}}), "dnsmasq", "restart", ()),
    (router(lan={"dns": {"upstreams": ["9.9.9.9"]}}), "dnsmasq", "restart", ()),
    (router(wifi={"ssid": "other"}), "hostapd", "restart", ("wifi",)),
])
def test_only_the_affected_service_is_touched(new, service, verb, risky):
    plan = change(new)
    assert actions(plan) == [(service, verb)]
    assert plan.risky == risky


def test_lan_address_change():
    new = router(lan={
        "address": "192.168.20.1",
        "dhcp": {"range_start": "192.168.20.50", "range_end": "192.168.20.150"},
    })
    plan = change(new)
    assert actions(plan) == [("systemd", "daemon-reload"), ("hostapd", "restart"), ("dnsmasq", "restart")]
    assert plan.risky == ("lan",)


def test_wan_change_is_risky():
    plan = change(STATIC)
    assert Action("networkmanager", "reload") in plan.actions
    assert plan.risky == ("wan",)


def test_dns_upstreams_are_not_risky_with_a_static_wan():
    new = router(wan=STATIC_WAN, lan={"dns": {"upstreams": ["9.9.9.9"]}})
    assert change(new, STATIC).risky == ()


def test_switching_to_bridge():
    plan = change(bridge())
    assert plan.risky == ("mode",)
    assert "/etc/dnsmasq.d/router.conf" in plan.remove
    assert "/etc/NetworkManager/system-connections/router-wan.nmconnection" in plan.remove
    # Teardown first: the old LAN address and services that go away, then the new setup.
    assert actions(plan) == [
        ("systemd", "daemon-reload"),
        ("lan-address", "flush"),
        ("dnsmasq", "disable"),
        ("networkmanager", "reload"),
        ("sysctl", "apply"),
        ("hostapd", "restart"),
        ("nftables", "reload"),
    ]


def test_switching_router_to_station_order():
    plan = change(station())
    assert plan.risky == ("mode",)
    # hostapd must release wlan0 and the old LAN address must be gone before NetworkManager takes wlan0;
    # flushing afterwards would delete the address NetworkManager just got from the upstream DHCP.
    assert actions(plan) == [
        ("systemd", "daemon-reload"),
        ("lan-address", "flush"),
        ("hostapd", "disable"),
        ("networkmanager", "reload"),
        ("dnsmasq", "restart"),
        ("nftables", "reload"),
    ]
    assert "/etc/NetworkManager/conf.d/99-unmanaged-wlan0.conf" in plan.remove


def test_switching_station_to_router_enables_hostapd():
    plan = change(DEFAULT, station())
    assert ("hostapd", "enable") in actions(plan)
    assert plan.risky == ("mode",)


def test_station_uplink_change_is_not_risky():
    old = station()
    plan = change(station(uplink={"ssid": "Other"}), old)
    assert actions(plan) == [("networkmanager", "reload")]
    assert plan.risky == ()


def test_station_lan_change_is_risky():
    old = station()
    new = station(lan={"address": "192.168.78.1", "dhcp": {"range_start": "192.168.78.50", "range_end": "192.168.78.150"}})
    assert "lan" in change(new, old).risky


def test_switching_back_to_router_enables_dnsmasq():
    assert ("dnsmasq", "enable") in actions(change(DEFAULT, bridge()))


def test_hostname_is_risky_only_in_bridge_mode():
    rename = {"shared": {"hostname": "other"}}
    assert change(patched(rename)).risky == ()
    old = bridge()
    new = dict(old, shared=dict(old["shared"], hostname="other"))
    assert change(new, old).risky == ("hostname",)


def test_first_apply():
    plan = make_plan(DEFAULT, {})
    assert len(plan.write) == len(render(DEFAULT))
    assert plan.risky == ("no previous configuration",)
    for unit in ("hostapd", "dnsmasq", "nftables"):
        assert (unit, "enable") in actions(plan)


def test_unknown_installed_file_is_removed_without_actions():
    applied = dict(hashes(render(DEFAULT)), **{"/etc/old.conf": "0"})
    plan = make_plan(DEFAULT, applied, DEFAULT)
    assert plan.remove == ("/etc/old.conf",) and plan.actions == ()


def test_dfs_channel_delays_the_confirm_timer():
    assert change(router(wifi={"band": "5", "channel": 52})).waits_for_dfs
    assert not change(router(wifi={"band": "5", "channel": 36})).waits_for_dfs


def test_first_boot_with_preexisting_package_files_still_enables_units():
    # Fresh Raspberry Pi OS images already ship /etc/nftables.conf and /etc/default/hostapd
    # even though nftables.service is disabled.
    stale_on_disk = {
        "/etc/nftables.conf": "",
        "/etc/default/hostapd": "",
    }
    plan = make_plan(DEFAULT, stale_on_disk, None)
    for unit in ("hostapd", "dnsmasq", "nftables"):
        assert (unit, "enable") in actions(plan)

    forced = make_plan(DEFAULT, hashes(render(DEFAULT)), DEFAULT, force_enable=True)
    # Even when previous is provided, force_enable upgrades touched units to enable
    assert forced.empty
    partial = dict(hashes(render(DEFAULT)))
    partial["/etc/nftables.conf"] = "stale"
    forced_nft = make_plan(DEFAULT, partial, DEFAULT, force_enable=True)
    assert ("nftables", "enable") in actions(forced_nft)


def test_enabling_iot():
    plan = change(iot_router())
    assert actions(plan) == [
        ("systemd", "daemon-reload"),
        ("sysctl", "apply"),
        ("hostapd", "restart"),
        ("dnsmasq", "restart"),
        ("nftables", "reload"),
    ]
    assert plan.risky == ("iot",)


def test_allowing_iot_devices_only_reloads_the_firewall():
    plan = change(iot_router(allow_device_to_device=True), old=iot_router())
    assert actions(plan) == [("nftables", "reload")]


@pytest.mark.parametrize("new", [DEFAULT, bridge(), station()])
def test_disabling_iot_turns_isolation_off(new):
    done = actions(change(new, old=iot_router()))
    assert ("wifi-isolation", "off") in done
    for later in (("hostapd", "restart"), ("hostapd", "disable")):
        if later in done:
            assert done.index(("wifi-isolation", "off")) < done.index(later)
