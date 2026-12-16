import asyncio
import json

from conftest import DEFAULT, iot_router, station
from manager.adapters import FakeAdapter
from manager.core.channels import Capabilities
from manager.paths import Paths
from manager.runtime.boot import boot_recover
from manager.runtime.capabilities import build_capabilities
from manager.runtime.guard import ConfigManager
from manager.runtime.status import (
    merge_clients,
    parse_dnsmasq_leases,
    parse_ip_addr,
    parse_iw_info,
    parse_iw_link,
    parse_iw_stations,
    parse_wan_status,
)
from manager.runtime.wifi_scan import parse_scan
from manager.storage.store import ConfigStore

SAMPLE_IP_ADDR = json.dumps([
    {
        "ifname": "lo",
        "operstate": "UNKNOWN",
        "flags": ["LOOPBACK", "UP"],
        "address": "00:00:00:00:00:00",
        "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8}],
        "stats64": {"rx": {"bytes": 10}, "tx": {"bytes": 10}},
    },
    {
        "ifname": "wlan0",
        "operstate": "UP",
        "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
        "address": "dc:a6:32:aa:bb:02",
        "addr_info": [{"family": "inet", "local": "192.168.10.1", "prefixlen": 24}],
        "stats64": {"rx": {"bytes": 5000}, "tx": {"bytes": 15000}},
    },
    {
        "ifname": "eth0",
        "operstate": "UP",
        "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
        "address": "dc:a6:32:aa:bb:01",
        "addr_info": [{"family": "inet", "local": "192.168.1.42", "prefixlen": 24}],
        "stats64": {"rx": {"bytes": 100000}, "tx": {"bytes": 50000}},
    },
])

SAMPLE_IP_ROUTE = json.dumps([
    {"dst": "default", "gateway": "192.168.1.1", "dev": "eth0", "protocol": "dhcp"}
])

SAMPLE_IW_INFO = """\
Interface wlan0
\tifindex 3
\twdev 0x1
\taddr dc:a6:32:aa:bb:02
\tssid MyHomeWiFi
\ttype AP
\twiphy 0
\tchannel 36 (5180 MHz), width: 20 MHz, center1: 5180 MHz
"""

SAMPLE_IW_STATIONS = """\
Station AA:BB:CC:00:00:01 (on wlan0)
\tinactive time:\t120 ms
\trx bytes:\t123456
\ttx bytes:\t654321
\tsignal:\t\t-52 dBm
\tsignal avg:\t-54 dBm
\tconnected time:\t900 seconds
Station aa:bb:cc:00:00:02 (on wlan0)
\trx bytes:\t100
\ttx bytes:\t200
\tsignal avg:\t-71 dBm
"""

SAMPLE_LEASES = """\
1797109200 aa:bb:cc:00:00:01 192.168.10.55 laptop 01:aa:bb:cc:00:00:01
1797109500 aa:bb:cc:00:00:99 192.168.10.60 * *
"""


def test_parse_ip_addr_and_wan():
    ifaces = parse_ip_addr(SAMPLE_IP_ADDR, lambda n: 1000 if n == "eth0" else None)
    assert [i["name"] for i in ifaces] == ["eth0", "wlan0"]
    assert ifaces[0]["speed_mbps"] == 1000
    assert ifaces[0]["ipv4"] == ["192.168.1.42/24"]
    assert ifaces[1]["rx_bytes"] == 5000

    wan = parse_wan_status(SAMPLE_IP_ROUTE, ifaces, "router")
    assert wan == {
        "interface": "eth0",
        "has_ip": True,
        "address": "192.168.1.42/24",
        "has_default_route": True,
        "gateway": "192.168.1.1",
    }

    no_route = parse_wan_status("[]", ifaces, "router")
    assert no_route["has_default_route"] is False
    assert no_route["has_ip"] is True
    assert no_route["gateway"] is None


def test_parse_iw_leases_and_merge_clients():
    info = parse_iw_info(SAMPLE_IW_INFO)
    assert info == {"ssid": "MyHomeWiFi", "type": "AP", "channel": 36, "frequency_mhz": 5180, "band": "5"}

    stations = parse_iw_stations(SAMPLE_IW_STATIONS)
    assert len(stations) == 2
    assert stations[0] == {
        "mac": "aa:bb:cc:00:00:01",
        "signal_dbm": -52,
        "rx_bytes": 123456,
        "tx_bytes": 654321,
        "connected_seconds": 900,
    }
    assert stations[1]["signal_dbm"] == -71

    leases = parse_dnsmasq_leases(SAMPLE_LEASES)
    assert leases == [
        {"mac": "aa:bb:cc:00:00:01", "ip": "192.168.10.55", "hostname": "laptop", "expires_at": 1797109200},
        {"mac": "aa:bb:cc:00:00:99", "ip": "192.168.10.60", "hostname": None, "expires_at": 1797109500},
    ]

    clients = merge_clients(stations, leases)
    assert len(clients) == 3
    by_mac = {c["mac"]: c for c in clients}
    assert by_mac["aa:bb:cc:00:00:01"]["connected_wifi"] is True
    assert by_mac["aa:bb:cc:00:00:01"]["ip"] == "192.168.10.55"
    assert by_mac["aa:bb:cc:00:00:01"]["signal_dbm"] == -52
    assert by_mac["aa:bb:cc:00:00:02"]["connected_wifi"] is True
    assert by_mac["aa:bb:cc:00:00:02"]["ip"] is None
    assert by_mac["aa:bb:cc:00:00:99"]["connected_wifi"] is False
    assert by_mac["aa:bb:cc:00:00:99"]["ip"] == "192.168.10.60"


def test_capabilities_reports_modes_iot_and_dfs_channels():
    caps_no_dfs = build_capabilities(Capabilities(ap=True, dfs=False), "UA")
    assert caps_no_dfs["modes"]["router"]["supported"] is True
    assert caps_no_dfs["modes"]["bridge"]["supported"] is True
    assert caps_no_dfs["modes"]["station"]["supported"] is True
    assert caps_no_dfs["features"]["iot"] == {"supported": True, "reason": None}
    no_ap = build_capabilities(Capabilities(ap=False), "UA")
    assert no_ap["features"]["iot"] == no_ap["modes"]["router"]
    ch5 = {c["channel"]: c for c in caps_no_dfs["wifi"]["channels"]["5"]}
    assert ch5[36] == {"channel": 36, "dfs": False, "allowed": True}
    assert ch5[52] == {"channel": 52, "dfs": True, "allowed": False}

    caps_dfs = build_capabilities(Capabilities(ap=True, dfs=True), "UA")
    ch5_dfs = {c["channel"]: c for c in caps_dfs["wifi"]["channels"]["5"]}
    assert ch5_dfs[52] == {"channel": 52, "dfs": True, "allowed": True}


def test_parse_scan_escaped_colon_and_hidden():
    raw = "Cafe\\:Bar:6:70:WPA2\n:11:60:WPA2\nCafe\\:Bar:1:40:WPA2\nOpenNet:1:30:\nNew:36:50:WPA3\nMixed:1:20:WPA2 WPA3\n"
    assert parse_scan(raw) == [
        {"ssid": "Cafe:Bar", "channel": 6, "signal": 70, "security": "wpa2-psk"},
        {"ssid": "New", "channel": 36, "signal": 50, "security": "wpa3-sae"},
        {"ssid": "OpenNet", "channel": 1, "signal": 30, "security": "open"},
        {"ssid": "Mixed", "channel": 1, "signal": 20, "security": "wpa2-psk"},
    ]
    assert parse_scan("") == []
    assert parse_scan("Back\\\\slash:1:10:WPA1 WPA2\n") == [
        {"ssid": "Back\\slash", "channel": 1, "signal": 10, "security": "wpa2-psk"},
    ]


def test_parse_iw_link():
    raw = "Connected to 38:32:7a:49:d3:d7 (on wlan0)\n\tSSID: micro2G\n\tfreq: 2412.0\n\tsignal: -41 dBm\n"
    assert parse_iw_link(raw) == {
        "connected": True,
        "bssid": "38:32:7a:49:d3:d7",
        "ssid": "micro2G",
        "frequency_mhz": 2412,
        "signal_dbm": -41,
    }
    assert parse_iw_link("Not connected.\n") == {"connected": False}
    assert parse_iw_link("") == {"connected": False}


def _station_manager(tmp_path, fake):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    boot_recover(store, fake, paths=paths, default_doc=station())
    return store, ConfigManager(store, fake, paths=paths, default_doc=station())


def test_station_status_has_no_wifi_clients(tmp_path):
    fake = FakeAdapter()
    # On a client interface `iw station dump` lists the upstream access point.
    fake.iw_stations_output = "Station 38:32:7a:49:d3:d7 (on wlan0)\n\tsignal:  \t-41 dBm\n"
    fake.dnsmasq_leases_output = "1700000000 aa:bb:cc:00:00:99 192.168.77.60 desktop *\n"
    fake.iw_link_output = "Connected to 38:32:7a:49:d3:d7 (on wlan0)\n\tSSID: Home\n\tfreq: 5180\n\tsignal: -50 dBm\n"
    store, mgr = _station_manager(tmp_path, fake)
    try:
        st = mgr.get_status()
        assert st["mode"] == "station"
        assert st["wifi"]["stations"] == []
        assert [c["mac"] for c in st["clients"]] == ["aa:bb:cc:00:00:99"]
        assert st["uplink"]["ssid"] == "Home" and st["uplink"]["signal_dbm"] == -50
        assert st["wan"]["interface"] == "wlan0"
        assert st["warnings"] == []
    finally:
        store.close()


def test_station_status_warns_on_overlap(tmp_path):
    fake = FakeAdapter()
    store, mgr = _station_manager(tmp_path, fake)
    try:
        fake.interface_ips["wlan0"] = [("192.168.77.20", 24)]
        warnings = mgr.get_status()["warnings"]
        assert len(warnings) == 1 and "192.168.77.0/24" in warnings[0]
    finally:
        store.close()


def test_router_status_has_no_uplink(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    try:
        boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        st = ConfigManager(store, fake, paths=paths, default_doc=DEFAULT).get_status()
        assert st["uplink"] is None and st["warnings"] == []
    finally:
        store.close()


def test_manager_status_includes_pending_token_and_clients(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    fake.iw_stations_output = SAMPLE_IW_STATIONS
    fake.dnsmasq_leases_output = SAMPLE_LEASES
    try:
        boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        mgr = ConfigManager(store, fake, paths=paths, default_doc=DEFAULT)

        st = mgr.get_status()
        assert st["mode"] == "router"
        assert st["needs_setup"] is True
        assert st["using_default_passphrase"] is True
        assert st["pending_confirm"] is None
        assert st["wan"]["has_default_route"] is True
        assert len(st["clients"]) == 3
        assert st["services"]["hostapd"] == "active"

        async def trigger_pending():
            res = await mgr.apply({"active_mode": "bridge"})
            pending_st = mgr.get_status()
            assert pending_st["apply_state"] == "pending_confirm"
            assert pending_st["pending_confirm"]["token"] == res["confirm_token"]
            assert pending_st["pending_confirm"]["risky"] == ["mode"]
            assert pending_st["dhcp_leases"] == []
            await mgr.shutdown()

        asyncio.run(trigger_pending())
    finally:
        store.close()


LAPTOP, PHONE, GONE = "aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02", "aa:bb:cc:00:00:99"


def _iot_manager(tmp_path, fake):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    boot_recover(store, fake, paths=paths, default_doc=iot_router())
    return store, ConfigManager(store, fake, paths=paths, default_doc=iot_router())


def test_status_reports_segments_and_enforcement(tmp_path):
    fake = FakeAdapter()
    fake.iw_stations_output = SAMPLE_IW_STATIONS
    fake.dnsmasq_leases_output = SAMPLE_LEASES
    fake.all_sta_output = f"{LAPTOP}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=iot\n{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    store, mgr = _iot_manager(tmp_path, fake)
    try:
        st = mgr.get_status()
        assert st["iot"] == {"enabled": True, "enforced": True}
        assert {c["mac"]: c["segment"] for c in st["clients"]} == {LAPTOP: "iot", PHONE: "main", GONE: None}
        assert st["warnings"] == []
    finally:
        store.close()


def test_status_reports_isolation_that_is_not_enforced(tmp_path):
    fake = FakeAdapter()
    store, mgr = _iot_manager(tmp_path, fake)
    try:
        fake.fail_health_isolation = True
        st = mgr.get_status()
        assert st["iot"] == {"enabled": True, "enforced": False}
        assert st["warnings"] == ["IoT isolation is enabled but not active"]
    finally:
        store.close()


def test_isolation_without_firewall_sets_is_not_enforced(tmp_path):
    fake = FakeAdapter()
    store, mgr = _iot_manager(tmp_path, fake)
    try:
        fake.segments = None  # someone flushed the ruleset by hand
        assert mgr.get_status()["iot"]["enforced"] is False
    finally:
        store.close()


def test_status_warns_when_the_wan_overlaps_the_iot_subnet(tmp_path):
    fake = FakeAdapter()
    store, mgr = _iot_manager(tmp_path, fake)
    try:
        fake.interface_ips["eth0"] = [("192.168.20.7", 24)]
        warnings = mgr.get_status()["warnings"]
        assert len(warnings) == 1
        assert "192.168.20.0/24" in warnings[0] and "IoT" in warnings[0]
    finally:
        store.close()


def test_status_without_iot(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    fake.iw_stations_output = SAMPLE_IW_STATIONS
    try:
        boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        st = ConfigManager(store, fake, paths=paths, default_doc=DEFAULT).get_status()
        assert st["iot"] == {"enabled": False, "enforced": False}
        assert {c["segment"] for c in st["clients"]} == {None}
    finally:
        store.close()
