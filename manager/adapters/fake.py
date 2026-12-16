"""In-memory fake SystemAdapter for tests and local development without a Pi."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from ..core.channels import Capabilities
from ..core.render import Rendered
from ..core.segments import Segments
from .base import AdapterError
from .linux import update_etc_hosts


class FakeAdapter:
    """Deterministic fake OS adapter with fault injection and realistic status output."""

    def __init__(self, *, capabilities: Capabilities = Capabilities()):
        self.capabilities = capabilities
        self.files: Dict[str, Tuple[bytes, int]] = {}
        self.etc_hosts: str = "127.0.0.1\tlocalhost\n127.0.1.1\trpi-router\n"
        self.hostname: str = "rpi-router"
        self.service_states: Dict[str, str] = {
            "NetworkManager": "active",
            "hostapd": "inactive",
            "dnsmasq": "inactive",
            "nftables": "inactive",
        }
        self.interface_ips: Dict[str, List[Tuple[str, int]]] = {
            "eth0": [("192.168.1.42", 24)],
            "wlan0": [],
        }
        self.interface_up: Dict[str, bool] = {"eth0": True, "wlan0": True}
        self.carrier: Dict[str, bool] = {"eth0": True, "wlan0": True}
        self.interface_macs: Dict[str, str] = {
            "eth0": "dc:a6:32:00:00:01",
            "wlan0": "dc:a6:32:00:00:02",
            "br0": "dc:a6:32:00:00:03",
        }
        self.link_speeds: Dict[str, Optional[int]] = {"eth0": 1000, "wlan0": None, "br0": None}
        self.wan_gateway: Optional[str] = "192.168.1.1"
        self.wan_interface: str = "eth0"
        self.nftables_loaded: bool = False
        self.dhcp_listening: Set[str] = set()
        self.ap_operational: bool = True
        self.ap_ready_after_checks: int = 0
        self._ap_checks: int = 0
        self.uptime_seconds: float = 1234.5
        self.iw_stations_output: str = ""
        self.iw_link_output: str = "Not connected.\n"
        # Sample `nmcli -t -f SSID,CHAN,SIGNAL,SECURITY dev wifi list` output for local development.
        self.wifi_scan_output: str = "Home-WiFi:6:82:WPA2\nCafe\\:Guest:11:54:\nNeighbour 5G:36:40:WPA2 WPA3\n:1:30:WPA2\n"
        self.dnsmasq_leases_output: str = ""

        self.wifi_isolation: bool = False
        self.arp_offload: bool = True
        self.all_sta_output: str = ""  # `hostapd_cli all_sta`
        self.segments: Optional[Segments] = None  # what the nftables sets hold
        self.iot_hosts: Optional[str] = None
        self.ap_event = threading.Event()

        # Recorded calls
        self.actions: List[Tuple[str, ...]] = []

        # Fault injection hooks (set to an error message string to trigger)
        self.fail_nft_check: Optional[str] = None
        self.fail_dnsmasq_check: Optional[str] = None
        self.fail_on_action: Dict[Tuple[str, str], str] = {}
        self.fail_health_services: Set[str] = set()
        self.fail_health_nft: bool = False
        self.fail_health_dhcp: bool = False
        self.fail_health_ip: bool = False
        self.fail_health_isolation: bool = False

    # --- Files ---
    def write_files(self, files: Iterable[Rendered]) -> None:
        for item in files:
            self.files[item.path] = (item.content, item.perms)
            self.actions.append(("write", item.path))

    def remove_files(self, paths: Iterable[str]) -> None:
        for path in paths:
            self.files.pop(path, None)
            self.actions.append(("remove", path))

    def read_files(self, paths: Iterable[str]) -> Dict[str, Tuple[bytes, int]]:
        return {p: self.files[p] for p in paths if p in self.files}

    # --- Dry checks ---
    def check_nftables(self, staged_path: Path) -> None:
        self.actions.append(("check_nftables", staged_path.name))
        if self.fail_nft_check:
            raise AdapterError(self.fail_nft_check)
        if not staged_path.exists() or b"table inet filter" not in staged_path.read_bytes():
            raise AdapterError("invalid nftables file")

    def check_dnsmasq(self, staged_path: Path) -> None:
        self.actions.append(("check_dnsmasq", staged_path.name))
        if self.fail_dnsmasq_check:
            raise AdapterError(self.fail_dnsmasq_check)
        if not staged_path.exists():
            raise AdapterError("missing dnsmasq config")

    # --- Actions ---
    def _maybe_fail(self, service: str, verb: str) -> None:
        msg = self.fail_on_action.get((service, verb))
        if msg:
            raise AdapterError(msg)

    def systemd_daemon_reload(self) -> None:
        self._maybe_fail("systemd", "daemon-reload")
        self.actions.append(("systemd", "daemon-reload"))

    def reconnect_uplink(self) -> None:
        self.actions.append(("networkmanager", "reconnect-uplink"))

    def networkmanager_reload(self, mode: str) -> None:
        self._maybe_fail("networkmanager", "reload")
        self.actions.append(("networkmanager", "reload", mode))
        if mode == "bridge":
            self.interface_up["br0"] = True
            self.wan_interface = "br0"
            br_file = self.files.get("/etc/NetworkManager/system-connections/bridge-br0.nmconnection")
            if br_file:
                text = br_file[0].decode("utf-8")
                match = re.search(r"address1=([0-9.]+)/(\d+)(?:,([0-9.]+))?", text)
                if match:
                    self.interface_ips["br0"] = [(match.group(1), int(match.group(2)))]
                    self.wan_gateway = match.group(3)
                else:
                    self.interface_ips["br0"] = [("192.168.1.50", 24)]
                    self.wan_gateway = "192.168.1.1"
            self.interface_ips["eth0"] = []
        elif mode == "station":
            self.interface_up.pop("br0", None)
            self.interface_ips.pop("br0", None)
            self.wan_interface = "wlan0"
            lan_file = self.files.get("/etc/NetworkManager/system-connections/station-lan.nmconnection")
            lan = re.search(r"address1=([0-9.]+)/(\d+)", lan_file[0].decode("utf-8")) if lan_file else None
            # NetworkManager only activates the static eth0 address when a cable is plugged in.
            self.interface_ips["eth0"] = [(lan.group(1), int(lan.group(2)))] if lan and self.carrier.get("eth0") else []
            up_file = self.files.get("/etc/NetworkManager/system-connections/station-uplink.nmconnection")
            wan = re.search(r"address1=([0-9.]+)/(\d+),([0-9.]+)", up_file[0].decode("utf-8")) if up_file else None
            if wan:
                self.interface_ips["wlan0"] = [(wan.group(1), int(wan.group(2)))]
                self.wan_gateway = wan.group(3)
            else:
                self.interface_ips["wlan0"] = [("192.168.1.57", 24)]
                self.wan_gateway = "192.168.1.1"
        else:
            self.interface_up.pop("br0", None)
            self.interface_ips.pop("br0", None)
            if self.wan_interface == "wlan0":
                self.interface_ips["wlan0"] = []  # NetworkManager releases wlan0 for hostapd
            self.wan_interface = "eth0"
            wan_file = self.files.get("/etc/NetworkManager/system-connections/router-wan.nmconnection")
            if wan_file:
                text = wan_file[0].decode("utf-8")
                match = re.search(r"address1=([0-9.]+)/(\d+),([0-9.]+)", text)
                if match:
                    self.interface_ips["eth0"] = [(match.group(1), int(match.group(2)))]
                    self.wan_gateway = match.group(3)
                else:
                    self.interface_ips["eth0"] = [("192.168.1.42", 24)]
                    self.wan_gateway = "192.168.1.1"

    def set_hostname(self, hostname: str) -> None:
        self._maybe_fail("hostname", "set")
        self.actions.append(("hostname", "set", hostname))
        self.hostname = hostname
        self.etc_hosts = update_etc_hosts(self.etc_hosts, hostname)

    def sysctl_apply(self) -> None:
        self._maybe_fail("sysctl", "apply")
        self.actions.append(("sysctl", "apply"))

    def flush_ipv4(self, interface: str) -> None:
        self._maybe_fail("lan-address", "flush")
        self.actions.append(("lan-address", "flush", interface))
        self.interface_ips[interface] = []

    def set_wifi_isolation(self, enabled: bool) -> None:
        verb = "on" if enabled else "off"
        self._maybe_fail("wifi-isolation", verb)
        self.actions.append(("wifi-isolation", verb))
        self.wifi_isolation = enabled
        self.arp_offload = not enabled

    def service_action(self, unit: str, verb: str) -> None:
        self._maybe_fail(unit, verb)
        self.actions.append((unit, verb))
        if verb == "disable":
            self.service_states[unit] = "inactive"
            if unit == "dnsmasq":
                self.dhcp_listening.clear()
            return

        if unit == "nftables" and verb == "reload":
            # Reloading rules does not start or enable an inactive nftables.service unit.
            self._load_nftables()
            return

        self.service_states[unit] = "active"
        if unit == "hostapd":
            self._ap_checks = 0
            self.arp_offload = True  # the driver resets it about a second after the AP starts
            # wifi-isolation.conf sets it. Without the file a restart leaves the chip as it was.
            if "/etc/systemd/system/hostapd.service.d/wifi-isolation.conf" in self.files:
                self.wifi_isolation = True
            # Simulate lan-ip.conf ExecStartPost when present
            dropin = self.files.get("/etc/systemd/system/hostapd.service.d/lan-ip.conf")
            if dropin:
                added = re.findall(r"ip addr add ([0-9.]+)/(\d+) dev (\S+)", dropin[0].decode("utf-8"))
                for interface in {name for _, _, name in added}:
                    self.interface_ips[interface] = [(ip, int(prefix)) for ip, prefix, name in added if name == interface]
        elif unit == "dnsmasq":
            self.dhcp_listening.clear()
            cfg = self.files.get("/etc/dnsmasq.d/router.conf")
            if cfg and b"dhcp-range=" in cfg[0]:
                iface = re.search(r"^interface=(\S+)$", cfg[0].decode("utf-8"), re.M)
                for ip in self.interface_ipv4_addresses(iface.group(1) if iface else "wlan0"):
                    self.dhcp_listening.add(ip)
        elif unit == "nftables":
            self._load_nftables()

    def _load_nftables(self) -> None:
        ruleset = self.files.get("/etc/nftables.conf")
        self.nftables_loaded = ruleset is not None
        has_sets = ruleset is not None and b"set iot_macs" in ruleset[0]
        self.segments = Segments(frozenset(), frozenset()) if has_sets else None  # a reload empties them

    # --- Health & DFS probes ---
    def is_service_active(self, unit: str) -> bool:
        if unit in self.fail_health_services:
            return False
        return self.service_states.get(unit) == "active"

    def interface_ipv4_addresses(self, interface: str) -> List[str]:
        if self.fail_health_ip:
            return []
        return [ip for ip, _ in self.interface_ips.get(interface, [])]

    def is_interface_up(self, interface: str) -> bool:
        return bool(self.interface_up.get(interface, False))

    def is_nftables_loaded(self) -> bool:
        if self.fail_health_nft:
            return False
        return self.nftables_loaded

    def is_dhcp_listening(self, address: str) -> bool:
        if self.fail_health_dhcp:
            return False
        return address in self.dhcp_listening

    def is_ap_operational(self, interface: str) -> bool:
        self._ap_checks += 1
        if not self.ap_operational:
            return False
        return self._ap_checks >= self.ap_ready_after_checks

    def is_wifi_isolation_enforced(self) -> bool:
        return self.wifi_isolation and not self.fail_health_isolation

    def is_arp_offload_off(self) -> bool:
        return not self.arp_offload

    def has_carrier(self, interface: str) -> bool:
        return bool(self.carrier.get(interface, False))

    # --- Wi-Fi segments (IoT) ---
    def read_ap_stations(self) -> str:
        return self.all_sta_output

    def read_segments(self) -> Optional[Segments]:
        return self.segments

    def deauthenticate(self, mac: str) -> None:
        self.actions.append(("hostapd", "deauthenticate", mac))

    def read_iot_hosts(self) -> Optional[str]:
        return self.iot_hosts

    def write_iot_hosts(self, content: str, restart: bool = True) -> None:
        if content == self.iot_hosts:
            return
        self.iot_hosts = content
        self.actions.append(("iot-hosts", "restart" if restart else "write"))

    def apply_nft_script(self, script: str) -> None:
        if self.segments is None:
            raise AdapterError("nftables set does not exist")
        self.actions.append(("nft-script", script))
        self.segments = Segments(
            main=frozenset(self._added(script, "inet filter main_macs")),
            iot=frozenset(self._added(script, "inet filter iot_macs")),
        )

    @staticmethod
    def _added(script: str, name: str) -> List[str]:
        match = re.search(r"^add element %s \{ (.+) \}$" % name, script, re.M)
        return match.group(1).split(", ") if match else []

    def wait_ap_event(self, timeout: float) -> None:
        self.ap_event.wait(timeout)
        self.ap_event.clear()

    # --- Status & hardware probes ---
    def read_ip_addr_json(self) -> str:
        entries = []
        for name in ("eth0", "wlan0", "br0"):
            if name not in self.interface_up and name not in self.interface_ips:
                continue
            up = self.interface_up.get(name, False)
            addr_info = [
                {"family": "inet", "local": ip, "prefixlen": prefix}
                for ip, prefix in self.interface_ips.get(name, [])
            ]
            entries.append(
                {
                    "ifname": name,
                    "operstate": "UP" if up else "DOWN",
                    "flags": ["UP", "LOWER_UP"] if up else [],
                    "address": self.interface_macs.get(name, "00:00:00:00:00:00"),
                    "addr_info": addr_info,
                    "stats64": {
                        "rx": {"bytes": 1000},
                        "tx": {"bytes": 2000},
                    },
                }
            )
        return json.dumps(entries)

    def read_ip_route_json(self) -> str:
        if not self.wan_gateway:
            return "[]"
        return json.dumps([{"dst": "default", "gateway": self.wan_gateway, "dev": self.wan_interface}])

    def read_iw_info(self, interface: str) -> str:
        hostapd = self.files.get("/etc/hostapd/hostapd.conf")
        if not hostapd or self.service_states.get("hostapd") != "active":
            return ""
        text = hostapd[0].decode("utf-8")
        ssid = re.search(r"^ssid=(.+)$", text, re.M)
        channel = re.search(r"^channel=(\d+)$", text, re.M)
        ssid_val = ssid.group(1) if ssid else "RPi-Router-Setup"
        ch_val = int(channel.group(1)) if channel else 6
        freq = 2407 + 5 * ch_val if ch_val <= 14 else 5000 + 5 * ch_val
        return (
            f"Interface {interface}\n"
            f"\ttype AP\n"
            f"\tssid {ssid_val}\n"
            f"\tchannel {ch_val} ({freq} MHz), width: 20 MHz\n"
        )

    def read_iw_stations(self, interface: str) -> str:
        return self.iw_stations_output

    def read_iw_link(self, interface: str) -> str:
        return self.iw_link_output

    def scan_wifi_raw(self, *, temporary_interface: bool) -> str:
        self.actions.append(("wifi", "scan", str(temporary_interface)))
        return self.wifi_scan_output

    def read_dnsmasq_leases(self) -> str:
        return self.dnsmasq_leases_output

    def read_service_state(self, unit: str) -> str:
        return self.service_states.get(unit, "inactive")

    def read_link_speed(self, interface: str) -> Optional[int]:
        return self.link_speeds.get(interface)

    def read_uptime_seconds(self) -> float:
        return self.uptime_seconds

    def read_capabilities(self) -> Capabilities:
        return self.capabilities
