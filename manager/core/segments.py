"""Main and IoT devices on one Wi-Fi network, told apart by the password they used. Pure functions."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Optional, Set

MAIN = "main"
IOT = "iot"

_MAC_LINE = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$", re.I)


@dataclass(frozen=True)
class Segments:
    """MAC addresses of the connected devices, in lower case."""

    main: FrozenSet[str]
    iot: FrozenSet[str]

    def of(self, mac: str) -> Optional[str]:
        """The segment of a device, or None when it is not connected or not identified yet."""
        if mac in self.main:
            return MAIN
        return IOT if mac in self.iot else None

    def common(self, other: "Segments") -> "Segments":
        """The devices that are in the same segment in both."""
        return Segments(self.main & other.main, self.iot & other.iot)


def parse_all_sta(raw: str) -> Segments:
    """Parse `hostapd_cli all_sta`: a MAC line, then key=value lines. Without a known keyid a device is in neither.

    The keyid only counts for an authorized station. Until the handshake has proved the password, hostapd
    reports the first key of its list.
    """
    found: Dict[str, Set[str]] = {MAIN: set(), IOT: set()}
    mac, authorized = None, False
    for line in raw.splitlines():
        line = line.strip()
        if _MAC_LINE.match(line):
            mac, authorized = line.lower(), False
        elif line.startswith("flags="):
            authorized = "[AUTHORIZED]" in line
        elif mac and authorized and line.startswith("keyid="):
            found.get(line[len("keyid="):], set()).add(mac)
    return Segments(main=frozenset(found[MAIN]), iot=frozenset(found[IOT]))


def parse_nft_set(raw_json: str) -> FrozenSet[str]:
    """Elements of `nft -j list set ...`."""
    for item in json.loads(raw_json)["nftables"]:
        if "set" in item:
            return frozenset(str(mac).lower() for mac in item["set"].get("elem", []))
    return frozenset()


def nft_script(segments: Segments) -> str:
    """Replace the contents of all sets. `nft -f` runs it as one transaction."""
    lines: List[str] = [
        "flush set inet filter main_macs",
        "flush set inet filter iot_macs",
        "flush set arp filter main_macs",
    ]
    for name, macs in (
        ("inet filter main_macs", segments.main),
        ("inet filter iot_macs", segments.iot),
        ("arp filter main_macs", segments.main),
    ):
        if macs:
            lines.append("add element %s { %s }" % (name, ", ".join(sorted(macs))))
    return "\n".join(lines) + "\n"


def hosts_file(macs: Iterable[str]) -> str:
    """dnsmasq dhcp-hostsfile: tag IoT devices, so they get addresses from the IoT range."""
    return "".join("%s,set:iot\n" % mac for mac in sorted(macs))


def parse_hosts_file(text: str) -> FrozenSet[str]:
    return frozenset(line.split(",", 1)[0] for line in text.splitlines() if line)
