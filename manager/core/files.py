"""Every template under templates/ and what depends on it."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

BOTH = ("router", "bridge")
ROUTER = ("router",)
BRIDGE = ("bridge",)


@dataclass(frozen=True)
class ManagedFile:
    template: str  # path under templates/, also the path on the Pi
    modes: Tuple[str, ...]
    service: str
    perms: int = 0o644
    systemd: bool = False  # needs daemon-reload

    @property
    def path(self) -> str:
        return "/" + self.template


_NM = "etc/NetworkManager/"

FILES = (
    ManagedFile(_NM + "conf.d/99-unmanaged-wlan0.conf", BOTH, "networkmanager"),
    ManagedFile(_NM + "system-connections/router-wan.nmconnection", ROUTER, "networkmanager", 0o600),
    ManagedFile(_NM + "system-connections/bridge-br0.nmconnection", BRIDGE, "networkmanager", 0o600),
    ManagedFile(_NM + "system-connections/bridge-eth0.nmconnection", BRIDGE, "networkmanager", 0o600),
    ManagedFile("etc/hostname", BOTH, "hostname"),
    ManagedFile("etc/sysctl.d/99-router-forward.conf", BOTH, "sysctl"),
    ManagedFile("etc/default/hostapd", BOTH, "hostapd"),
    ManagedFile("etc/hostapd/hostapd.conf", BOTH, "hostapd", 0o600),
    ManagedFile("etc/systemd/system/hostapd.service.d/lan-ip.conf", ROUTER, "hostapd", systemd=True),
    ManagedFile("etc/dnsmasq.d/router.conf", ROUTER, "dnsmasq"),
    ManagedFile("etc/systemd/system/dnsmasq.service.d/after-hostapd.conf", ROUTER, "dnsmasq", systemd=True),
    ManagedFile("etc/nftables.conf", BOTH, "nftables"),
)

BY_PATH = {f.path: f for f in FILES}
