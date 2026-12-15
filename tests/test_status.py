import asyncio
import json

from conftest import DEFAULT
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
    parse_iw_stations,
    parse_wan_status,
)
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
    assert caps_no_dfs["modes"]["station"]["supported"] is False
    assert caps_no_dfs["features"]["iot"]["supported"] is False
    ch5 = {c["channel"]: c for c in caps_no_dfs["wifi"]["channels"]["5"]}
    assert ch5[36] == {"channel": 36, "dfs": False, "allowed": True}
    assert ch5[52] == {"channel": 52, "dfs": True, "allowed": False}

    caps_dfs = build_capabilities(Capabilities(ap=True, dfs=True), "UA")
    ch5_dfs = {c["channel"]: c for c in caps_dfs["wifi"]["channels"]["5"]}
    assert ch5_dfs[52] == {"channel": 52, "dfs": True, "allowed": True}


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
