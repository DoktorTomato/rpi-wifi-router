"""Every template under templates/ and what depends on it."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

ALL = ("router", "bridge", "station")
AP = ("router", "bridge")  # hostapd runs the Wi-Fi access point
ROUTED = ("router", "station")  # NAT, DHCP and DNS for a LAN behind the Pi
ROUTER = ("router",)
BRIDGE = ("bridge",)
STATION = ("station",)

# MAC addresses of connected IoT devices, for dnsmasq. Written at run time, so it lives in /run.
IOT_HOSTS_PATH = "/run/rpi-router-iot-hosts"


@dataclass(frozen=True)
class ManagedFile:
    template: str  # path under templates/, also the path on the Pi
    modes: Tuple[str, ...]
    service: str
    perms: int = 0o644
    systemd: bool = False  # needs daemon-reload
    when: str = ""  # model key that must be set, for files of an optional feature

    @property
    def path(self) -> str:
        return "/" + self.template


_NM = "etc/NetworkManager/"

FILES = (
    # In station mode NetworkManager must manage wlan0, so this file has to be absent.
    ManagedFile(_NM + "conf.d/99-unmanaged-wlan0.conf", AP, "networkmanager"),
    ManagedFile(_NM + "system-connections/router-wan.nmconnection", ROUTER, "networkmanager", 0o600),
    ManagedFile(_NM + "system-connections/bridge-br0.nmconnection", BRIDGE, "networkmanager", 0o600),
    ManagedFile(_NM + "system-connections/bridge-eth0.nmconnection", BRIDGE, "networkmanager", 0o600),
    ManagedFile(_NM + "system-connections/station-uplink.nmconnection", STATION, "networkmanager", 0o600),
    ManagedFile(_NM + "system-connections/station-lan.nmconnection", STATION, "networkmanager", 0o600),
    ManagedFile("etc/hostname", ALL, "hostname"),
    ManagedFile("etc/sysctl.d/99-router-forward.conf", ALL, "sysctl"),
    ManagedFile("etc/default/hostapd", AP, "hostapd"),
    ManagedFile("etc/hostapd/hostapd.conf", AP, "hostapd", 0o600),
    ManagedFile("etc/hostapd/hostapd.wpa_psk", ROUTER, "hostapd", 0o600, when="iot"),
    ManagedFile("etc/systemd/system/hostapd.service.d/lan-ip.conf", ROUTER, "hostapd", systemd=True),
    ManagedFile(
        "etc/systemd/system/hostapd.service.d/wifi-isolation.conf", ROUTER, "hostapd", systemd=True, when="iot"
    ),
    ManagedFile("etc/dnsmasq.d/router.conf", ROUTED, "dnsmasq"),
    ManagedFile("etc/systemd/system/dnsmasq.service.d/after-hostapd.conf", ROUTER, "dnsmasq", systemd=True),
    ManagedFile(
        "etc/systemd/system/dnsmasq.service.d/keep-running.conf", ROUTER, "dnsmasq", systemd=True, when="iot"
    ),
    ManagedFile("etc/nftables.conf", ALL, "nftables"),
)

BY_PATH = {f.path: f for f in FILES}
