"""Read-only status collection and parsers for Linux networking tools."""
from __future__ import annotations

import json
import re
from ipaddress import IPv4Interface, IPv4Network
from typing import Any, Callable, Dict, List, Optional

from ..adapters.base import SystemAdapter
from ..core.channels import regulatory_channels
from ..core.derive import BRIDGE, ETHERNET, WIRELESS, derive
from .boot import IOT_DISABLED_REASON
from ..storage.secrets import is_using_default_passphrase
from ..storage.store import PendingConfirm, Snapshot

MONITORED_SERVICES = ("hostapd", "dnsmasq", "nftables", "NetworkManager")
_INTERFACE_PRIORITY = {ETHERNET: 0, WIRELESS: 1, BRIDGE: 2}


def parse_ip_addr(raw_json: str, link_speed_fn: Callable[[str], Optional[int]]) -> List[Dict[str, Any]]:
    """Parse `ip -j -s addr` output into normalized interface entries."""
    try:
        entries = json.loads(raw_json) if raw_json.strip() else []
    except ValueError:
        return []
    if not isinstance(entries, list):
        return []

    result: List[Dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = str(item.get("ifname", ""))
        if not name or name == "lo":
            continue
        flags = item.get("flags") or []
        oper = str(item.get("operstate", "UNKNOWN")).upper()
        if oper == "UP" or ("UP" in flags and oper == "UNKNOWN"):
            state = "up"
        elif oper == "DOWN":
            state = "down"
        else:
            state = oper.lower()

        ipv4 = []
        for addr in item.get("addr_info") or []:
            if isinstance(addr, dict) and addr.get("family") == "inet" and addr.get("local"):
                prefix = addr.get("prefixlen")
                cidr = "%s/%s" % (addr["local"], prefix) if prefix is not None else str(addr["local"])
                ipv4.append(cidr)

        stats = item.get("stats64") or item.get("stats") or {}
        rx_bytes = int((stats.get("rx") or {}).get("bytes", 0))
        tx_bytes = int((stats.get("tx") or {}).get("bytes", 0))

        result.append(
            {
                "name": name,
                "state": state,
                "mac": item.get("address"),
                "ipv4": ipv4,
                "speed_mbps": link_speed_fn(name),
                "rx_bytes": rx_bytes,
                "tx_bytes": tx_bytes,
            }
        )

    result.sort(key=lambda iface: (_INTERFACE_PRIORITY.get(iface["name"], 99), iface["name"]))
    return result


def parse_wan_status(raw_route_json: str, interfaces: List[Dict[str, Any]], mode: str) -> Dict[str, Any]:
    """Passively determine WAN interface, IP, and default route (no outbound probes)."""
    try:
        routes = json.loads(raw_route_json) if raw_route_json.strip() else []
    except ValueError:
        routes = []
    if not isinstance(routes, list):
        routes = []

    default_route = None
    for route in routes:
        if isinstance(route, dict) and route.get("dst") in ("default", "0.0.0.0/0", None):
            default_route = route
            break

    by_name = {iface["name"]: iface for iface in interfaces}
    expected_if = {"bridge": BRIDGE, "station": WIRELESS}.get(mode, ETHERNET)
    wan_if = str(default_route.get("dev")) if (default_route and default_route.get("dev")) else expected_if
    iface = by_name.get(wan_if)
    first_ip = iface["ipv4"][0] if (iface and iface["ipv4"]) else None
    gateway = str(default_route["gateway"]) if (default_route and default_route.get("gateway")) else None

    return {
        "interface": wan_if,
        "has_ip": first_ip is not None,
        "address": first_ip,
        "has_default_route": default_route is not None,
        "gateway": gateway,
    }


def parse_iw_info(raw_text: str) -> Dict[str, Any]:
    """Parse `iw dev <if> info` output."""
    info: Dict[str, Any] = {}
    if not raw_text:
        return info
    ssid = re.search(r"^\s*ssid\s+(.+)$", raw_text, re.M)
    if ssid:
        info["ssid"] = ssid.group(1).strip()
    if_type = re.search(r"^\s*type\s+(\S+)", raw_text, re.M)
    if if_type:
        info["type"] = if_type.group(1).strip()
    ch = re.search(r"^\s*channel\s+(\d+)\s+\((\d+)\s+MHz\)", raw_text, re.M)
    if ch:
        channel = int(ch.group(1))
        freq = int(ch.group(2))
        info["channel"] = channel
        info["frequency_mhz"] = freq
        info["band"] = "5" if freq >= 5000 else "2.4"
    return info


def parse_iw_link(raw_text: str) -> Dict[str, Any]:
    """Parse `iw dev <if> link` output of a Wi-Fi client (station mode uplink)."""
    header = re.search(r"^Connected to ([0-9a-fA-F:]{17})", raw_text or "", re.M)
    if not header:
        return {"connected": False}
    info: Dict[str, Any] = {"connected": True, "bssid": header.group(1).lower()}
    ssid = re.search(r"^\s*SSID:\s*(.+)$", raw_text, re.M)
    freq = re.search(r"^\s*freq:\s*(\d+)", raw_text, re.M)
    signal = re.search(r"^\s*signal:\s*(-?\d+)\s*dBm", raw_text, re.M)
    info["ssid"] = ssid.group(1).strip() if ssid else None
    info["frequency_mhz"] = int(freq.group(1)) if freq else None
    info["signal_dbm"] = int(signal.group(1)) if signal else None
    return info


def overlap_warnings(
    interfaces: List[Dict[str, Any]], lan: Dict[str, Any], wan_interface: str, label: str = "LAN"
) -> List[str]:
    """The upstream subnet is only known after DHCP, so an overlap with a local subnet is reported here."""
    lan_net = IPv4Network("%s/%s" % (lan.get("address"), lan.get("prefix")), strict=False)
    warnings = []
    for iface in interfaces:
        if iface["name"] != wan_interface:
            continue
        for cidr in iface["ipv4"]:
            try:
                net = IPv4Interface(cidr).network
            except ValueError:
                continue
            if net.overlaps(lan_net):
                warnings.append(
                    "Upstream network %s overlaps the %s %s; change the %s subnet" % (net, label, lan_net, label)
                )
    return warnings


def parse_iw_stations(raw_text: str) -> List[Dict[str, Any]]:
    """Parse `iw dev <if> station dump` output."""
    if not raw_text:
        return []
    stations: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None

    for line in raw_text.splitlines():
        header = re.match(r"^Station\s+([0-9a-fA-F:]{17})\b", line.strip())
        if header:
            if current is not None:
                stations.append(current)
            current = {
                "mac": header.group(1).lower(),
                "signal_dbm": None,
                "rx_bytes": 0,
                "tx_bytes": 0,
                "connected_seconds": None,
            }
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped.startswith("signal:") or (stripped.startswith("signal avg:") and current["signal_dbm"] is None):
            match = re.search(r"(-?\d+)\s*dBm", stripped)
            if match:
                current["signal_dbm"] = int(match.group(1))
        elif stripped.startswith("rx bytes:"):
            match = re.search(r"(\d+)", stripped)
            if match:
                current["rx_bytes"] = int(match.group(1))
        elif stripped.startswith("tx bytes:"):
            match = re.search(r"(\d+)", stripped)
            if match:
                current["tx_bytes"] = int(match.group(1))
        elif stripped.startswith("connected time:"):
            match = re.search(r"(\d+)", stripped)
            if match:
                current["connected_seconds"] = int(match.group(1))

    if current is not None:
        stations.append(current)
    stations.sort(key=lambda s: s["mac"])
    return stations


def parse_dnsmasq_leases(raw_text: str) -> List[Dict[str, Any]]:
    """Parse `/var/lib/misc/dnsmasq.leases`."""
    leases: List[Dict[str, Any]] = []
    for line in raw_text.splitlines():
        parts = line.strip().split()
        if len(parts) < 4:
            continue
        try:
            expires = int(parts[0])
        except ValueError:
            continue
        mac = parts[1].lower()
        ip = parts[2]
        hostname = None if parts[3] == "*" else parts[3]
        leases.append(
            {
                "mac": mac,
                "ip": ip,
                "hostname": hostname,
                "expires_at": expires,
            }
        )
    leases.sort(key=lambda lease: lease["mac"])
    return leases


def merge_clients(stations: List[Dict[str, Any]], leases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Combine Wi-Fi stations and DHCP leases by MAC address."""
    merged: Dict[str, Dict[str, Any]] = {}
    for lease in leases:
        mac = lease["mac"]
        merged[mac] = {
            "mac": mac,
            "ip": lease["ip"],
            "hostname": lease["hostname"],
            "connected_wifi": False,
            "signal_dbm": None,
            "lease_expires_at": lease["expires_at"],
        }
    for sta in stations:
        mac = sta["mac"]
        entry = merged.setdefault(
            mac,
            {
                "mac": mac,
                "ip": None,
                "hostname": None,
                "connected_wifi": True,
                "signal_dbm": sta["signal_dbm"],
                "lease_expires_at": None,
            },
        )
        entry["connected_wifi"] = True
        entry["signal_dbm"] = sta["signal_dbm"]

    return sorted(merged.values(), key=lambda c: c["mac"])


def collect_status(
    *,
    current: Snapshot,
    default_doc: dict,
    setup_completed: bool,
    apply_state: str,
    pending: Optional[PendingConfirm],
    adapter: SystemAdapter,
) -> Dict[str, Any]:
    """Assemble the complete status.get payload via the SystemAdapter."""
    doc = current.document
    mode = str(doc.get("active_mode", "router"))
    profile = (doc.get("profiles") or {}).get(mode, {})
    country = str((doc.get("shared") or {}).get("country", "UA"))

    interfaces = parse_ip_addr(adapter.read_ip_addr_json(), adapter.read_link_speed)
    wan = parse_wan_status(adapter.read_ip_route_json(), interfaces, mode)

    station_mode = mode == "station"
    iw_info = {} if station_mode else parse_iw_info(adapter.read_iw_info(WIRELESS))
    # On a Wi-Fi client, `iw station dump` lists the upstream access point, not our clients.
    stations = [] if station_mode else parse_iw_stations(adapter.read_iw_stations(WIRELESS))
    leases = parse_dnsmasq_leases(adapter.read_dnsmasq_leases()) if mode in ("router", "station") else []
    clients = merge_clients(stations, leases)
    services = {unit: adapter.read_service_state(unit) for unit in MONITORED_SERVICES}

    cfg_wifi = profile.get("wifi") if isinstance(profile, dict) else {}
    cfg_wifi = cfg_wifi if isinstance(cfg_wifi, dict) else {}
    band = iw_info.get("band") or cfg_wifi.get("band")
    channel = iw_info.get("channel") or cfg_wifi.get("channel")
    dfs = bool(regulatory_channels(country, band).get(channel, False)) if (band and channel) else False

    wlan_iface = next((i for i in interfaces if i["name"] == WIRELESS), None)
    wifi_state = "up" if (services.get("hostapd") == "active" and (not wlan_iface or wlan_iface["state"] == "up")) else "down"

    using_default = is_using_default_passphrase(doc, default_doc)
    uplink = parse_iw_link(adapter.read_iw_link(WIRELESS)) if station_mode else None
    warnings: List[str] = []
    if station_mode and isinstance(profile, dict) and isinstance(profile.get("lan"), dict):
        warnings = overlap_warnings(interfaces, profile["lan"], WIRELESS)

    iot = derive(doc)["iot"]
    segments = adapter.read_segments() if iot else None
    enforced = segments is not None and adapter.is_wifi_isolation_enforced()
    for client in clients:
        client["segment"] = None if segments is None else segments.of(client["mac"])
    if current.reason == IOT_DISABLED_REASON:
        warnings.append("IoT isolation was turned off: %s" % IOT_DISABLED_REASON)
    if iot:
        if not enforced:
            warnings.append("IoT isolation is enabled but not active")
        warnings += overlap_warnings(interfaces, iot, ETHERNET, "IoT network")

    return {
        "mode": mode,
        "config_version": current.id,
        "apply_state": apply_state,
        "pending_confirm": pending.to_public_dict() if pending is not None else None,
        "needs_setup": (not setup_completed) or using_default,
        "setup_completed": setup_completed,
        "using_default_passphrase": using_default,
        "uptime_seconds": int(adapter.read_uptime_seconds()),
        "wan": wan,
        "interfaces": interfaces,
        "wifi": {
            "interface": WIRELESS,
            "ssid": iw_info.get("ssid") or cfg_wifi.get("ssid"),
            "band": band,
            "channel": channel,
            "dfs": dfs,
            "state": wifi_state,
            "stations": stations,
        },
        "uplink": uplink,
        "iot": {"enabled": iot is not None, "enforced": enforced},
        "warnings": warnings,
        "dhcp_leases": leases,
        "clients": clients,
        "services": services,
    }
