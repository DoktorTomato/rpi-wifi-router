"""Cross-field rules for a structurally valid document. Only the active profile is checked."""
from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import List, Optional

from .channels import REGDB, Capabilities, regulatory_channels
from ..errors import Problem

SSH_PORT = 22


class Checker:
    def __init__(self, caps: Capabilities):
        self.caps = caps
        self.problems: List[Problem] = []

    def add(self, path: str, message: str) -> None:
        self.problems.append(Problem(path, message))

    def address(self, text: str, path: str) -> Optional[IPv4Address]:
        try:
            ip = IPv4Address(text)
        except ValueError:
            self.add(path, "is not a valid IPv4 address")
            return None
        if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local or ip.is_reserved:
            self.add(path, "is not a usable host address")
            return None
        return ip

    def host(self, text: str, network: IPv4Network, path: str) -> Optional[IPv4Address]:
        ip = self.address(text, path)
        if ip is None:
            return None
        if ip not in network:
            self.add(path, "must be inside %s" % network)
        elif ip in (network.network_address, network.broadcast_address):
            self.add(path, "must not be the network or broadcast address")
        else:
            return ip
        return None

    def interface(self, settings: dict, path: str) -> Optional[IPv4Network]:
        """Check address + prefix and return the subnet."""
        ip = self.address(settings["address"], path + ".address")
        if ip is None:
            return None
        network = IPv4Network((ip, settings["prefix"]), strict=False)
        self.host(settings["address"], network, path + ".address")
        return network

    def gateway(self, settings: dict, network: Optional[IPv4Network], path: str) -> None:
        if network is None or "gateway" not in settings:
            return
        gateway = self.host(settings["gateway"], network, path + ".gateway")
        if gateway is not None and settings["gateway"] == settings["address"]:
            self.add(path + ".gateway", "must differ from the interface address")

    def ssid_length(self, ssid: str, path: str) -> None:
        if len(ssid.encode("utf-8")) > 32:
            self.add(path, "must be at most 32 bytes in UTF-8")

    def wifi(self, wifi: dict, country: str, path: str) -> None:
        if not self.caps.ap:
            self.add(path, "this hardware cannot run an access point")
        self.ssid_length(wifi["ssid"], path + ".ssid")
        if country not in REGDB:
            self.add("shared.country", "no channel table for this country (supported: %s)" % ", ".join(REGDB))
            return
        channels = regulatory_channels(country, wifi["band"])
        channel = wifi["channel"]
        if channel not in channels:
            self.add(path + ".channel", "is not allowed in %s on %s GHz" % (country, wifi["band"]))
        elif channels[channel] and not self.caps.dfs:
            self.add(path + ".channel", "needs radar detection (DFS), which is not enabled for this hardware")

    def routed(self, profile: dict, base: str) -> Optional[IPv4Network]:
        """WAN, LAN, DNS and DHCP checks shared by router and station; returns the LAN subnet."""
        lan = profile["lan"]
        lan_net = self.interface(lan, base + ".lan")

        wan = profile["wan"]
        if wan["method"] == "static":
            wan_net = self.interface(wan, base + ".wan")
            self.gateway(wan, wan_net, base + ".wan")
            if wan_net and lan_net and wan_net.overlaps(lan_net):
                self.add(base + ".wan.address", "WAN subnet %s overlaps the LAN subnet %s" % (wan_net, lan_net))
            if not lan["dns"]["upstreams"]:
                self.add(base + ".lan.dns.upstreams", "is required with a static WAN")

        for i, server in enumerate(lan["dns"]["upstreams"]):
            path = "%s.lan.dns.upstreams.%d" % (base, i)
            if self.address(server, path) and server == lan["address"]:
                self.add(path, "must not be the router itself")

        if lan_net:
            self.dhcp(lan, lan_net, base + ".lan.dhcp")
        return lan_net

    def router(self, profile: dict, country: str) -> None:
        base = "profiles.router"
        lan_net = self.routed(profile, base)
        if lan_net:
            self.port_forwards(profile, lan_net, base + ".port_forwards")
        self.wifi(profile["wifi"], country, base + ".wifi")
        self.iot(profile, lan_net, base + ".iot")

    def iot(self, profile: dict, lan_net: Optional[IPv4Network], base: str) -> None:
        iot = profile["iot"]
        if not iot["enabled"]:
            return
        if iot["passphrase"] == profile["wifi"]["passphrase"]:
            self.add(base + ".passphrase", "must differ from the main Wi-Fi passphrase")
        network = self.interface(iot, base)
        if network is None:
            return
        if lan_net and network.overlaps(lan_net):
            self.add(base + ".address", "IoT subnet %s overlaps the LAN subnet %s" % (network, lan_net))
        wan = profile["wan"]
        if wan["method"] == "static":
            try:
                wan_net = IPv4Network((wan["address"], wan["prefix"]), strict=False)
            except ValueError:
                wan_net = None  # already reported by routed()
            if wan_net and network.overlaps(wan_net):
                self.add(base + ".address", "IoT subnet %s overlaps the WAN subnet %s" % (network, wan_net))
        self.address_range(iot, IPv4Address(iot["address"]), network, base)

    def station(self, profile: dict) -> None:
        base = "profiles.station"
        self.routed(profile, base)
        self.ssid_length(profile["uplink"]["ssid"], base + ".uplink.ssid")

    def address_range(self, settings: dict, own: IPv4Address, network: IPv4Network, path: str) -> None:
        start = self.host(settings["range_start"], network, path + ".range_start")
        end = self.host(settings["range_end"], network, path + ".range_end")
        if start and end:
            if start > end:
                self.add(path + ".range_start", "must not be after range_end")
            elif start <= own <= end:
                self.add(path + ".range_start", "range must not include the router address %s" % own)

    def dhcp(self, lan: dict, network: IPv4Network, path: str) -> None:
        dhcp = lan["dhcp"]
        if not dhcp["enabled"]:
            return
        own = IPv4Address(lan["address"])
        self.address_range(dhcp, own, network, path)

        macs, ips = set(), set()
        for i, reservation in enumerate(dhcp["reservations"]):
            item = "%s.reservations.%d" % (path, i)
            ip = self.host(reservation["ip"], network, item + ".ip")
            if ip == own:
                self.add(item + ".ip", "must not be the router address")
            if ip in ips:
                self.add(item + ".ip", "is reserved twice")
            if reservation["mac"].lower() in macs:
                self.add(item + ".mac", "is listed twice")
            macs.add(reservation["mac"].lower())
            if ip:
                ips.add(ip)

    def port_forwards(self, profile: dict, network: IPv4Network, path: str) -> None:
        forwards = profile["port_forwards"]
        if forwards and not profile["nat"]["enabled"]:
            self.add(path, "port forwarding needs NAT to be enabled")
        own = IPv4Address(profile["lan"]["address"])
        taken = []
        for i, rule in enumerate(forwards):
            item = "%s.%d" % (path, i)
            if self.host(rule["internal_ip"], network, item + ".internal_ip") == own:
                self.add(item + ".internal_ip", "must not be the router itself")
            first = rule["external_port"]
            last = rule.get("external_port_end", first)
            if "external_port_end" in rule:
                if last <= first:
                    self.add(item + ".external_port_end", "must be greater than external_port")
                if "internal_port" in rule:
                    self.add(item + ".internal_port", "not allowed with a range: ports are kept as they are")
            for protocol, low, high in taken:
                if protocol == rule["protocol"] and first <= high and low <= last:
                    self.add(item + ".external_port", "overlaps another forward")
                    break
            taken.append((rule["protocol"], first, last))
            if profile["wan_ssh"] and rule["protocol"] == "tcp" and first <= SSH_PORT <= last:
                self.add(item + ".external_port", "port %d is used by SSH from WAN (wan_ssh)" % SSH_PORT)

    def bridge(self, profile: dict, country: str) -> None:
        base = "profiles.bridge"
        management = profile["management"]
        if management["method"] == "static":
            network = self.interface(management, base + ".management")
            self.gateway(management, network, base + ".management")
            for i, server in enumerate(management.get("dns", [])):
                self.address(server, "%s.management.dns.%d" % (base, i))
        self.wifi(profile["wifi"], country, base + ".wifi")


def check_rules(doc: dict, caps: Capabilities) -> List[Problem]:
    checker = Checker(caps)
    mode = doc["active_mode"]
    country = doc["shared"]["country"]
    if mode == "router":
        checker.router(doc["profiles"]["router"], country)
    elif mode == "bridge":
        checker.bridge(doc["profiles"]["bridge"], country)
    elif mode == "station":
        checker.station(doc["profiles"]["station"])
    else:
        checker.add("active_mode", "%s mode is not supported yet" % mode)
    return checker.problems
