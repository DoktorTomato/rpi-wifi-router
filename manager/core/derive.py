"""Turn a valid document into the render model. Only effective settings are kept."""
from __future__ import annotations

import hashlib
from functools import lru_cache
from ipaddress import IPv4Interface
from typing import Optional

from .channels import regulatory_channels
from .files import IOT_HOSTS_PATH

# Interface roles are fixed by the hardware.
ETHERNET = "eth0"
WIRELESS = "wlan0"
BRIDGE = "br0"

SSH_PORT = 22
UI_PORT = 80


@lru_cache(maxsize=16)
def wpa_psk(passphrase: str, ssid: str) -> str:
    """The WPA2 key as 64 hex digits (IEEE 802.11 passphrase mapping), so files need no escaping."""
    return hashlib.pbkdf2_hmac("sha1", passphrase.encode("utf-8"), ssid.encode("utf-8"), 4096, 32).hex()


def _wifi(wifi: dict, country: str) -> dict:
    return {
        "ssid": wifi["ssid"],
        "passphrase": wifi["passphrase"],
        "psk": wpa_psk(wifi["passphrase"], wifi["ssid"]),
        "band": wifi["band"],
        "channel": wifi["channel"],
        "hw_mode": "a" if wifi["band"] == "5" else "g",
        "dfs": regulatory_channels(country, wifi["band"])[wifi["channel"]],
    }


def _addressing(settings: dict) -> dict:
    if settings["method"] == "dhcp":
        return {"method": "dhcp"}
    return {
        "method": "static",
        "address": settings["address"],
        "prefix": settings["prefix"],
        "gateway": settings.get("gateway"),
        "dns": list(settings.get("dns", [])),
    }


def _forward(rule: dict) -> dict:
    first = rule["external_port"]
    if "external_port_end" in rule:
        # no target port: nftables keeps the original one
        ports, target = "%d-%d" % (first, rule["external_port_end"]), rule["internal_ip"]
    else:
        ports, target = str(first), "%s:%d" % (rule["internal_ip"], rule.get("internal_port", first))
    return {"protocol": rule["protocol"], "ports": ports, "target": target}


def _routed(profile: dict) -> dict:
    """WAN, LAN, DHCP and DNS settings shared by router and station mode."""
    lan = profile["lan"]
    dhcp = lan["dhcp"]
    lan_if = IPv4Interface("%s/%d" % (lan["address"], lan["prefix"]))
    upstreams = list(lan["dns"]["upstreams"])
    wan = _addressing(profile["wan"])
    if wan["method"] == "static":
        wan["dns"] = upstreams
    reservations = []
    if dhcp["enabled"]:
        reservations = sorted(
            ({"mac": r["mac"].lower(), "ip": r["ip"], "hostname": r.get("hostname")} for r in dhcp["reservations"]),
            key=lambda r: r["mac"],
        )
    return {
        "wan": wan,
        "lan": {
            "address": lan["address"],
            "prefix": lan["prefix"],
            "netmask": str(lan_if.netmask),
            "network": str(lan_if.network),
        },
        "dhcp": {
            "enabled": dhcp["enabled"],
            "range_start": dhcp["range_start"],
            "range_end": dhcp["range_end"],
            "lease_time": dhcp["lease_time"],
            "reservations": reservations,
        },
        "dns": {"cache_size": lan["dns"]["cache_size"], "upstreams": upstreams},
        "wan_ssh": profile["wan_ssh"],
    }


def _iot(profile: dict) -> Optional[dict]:
    """The IoT segment: a second password on the same SSID with its own subnet. None when off."""
    iot = profile["iot"]
    if not iot["enabled"]:
        return None
    interface = IPv4Interface("%s/%d" % (iot["address"], iot["prefix"]))
    return {
        "address": iot["address"],
        "prefix": iot["prefix"],
        "netmask": str(interface.netmask),
        "network": str(interface.network),
        "range_start": iot["range_start"],
        "range_end": iot["range_end"],
        "lease_time": iot.get("lease_time", "12h"),
        "psk": wpa_psk(iot["passphrase"], profile["wifi"]["ssid"]),
        "allow_device_to_device": iot.get("allow_device_to_device", False),
    }


def _router(profile: dict) -> dict:
    return dict(
        _routed(profile),
        wan_if=ETHERNET,
        lan_if=WIRELESS,
        iot=_iot(profile),
        nat=profile["nat"]["enabled"],
        port_forwards=sorted(
            (_forward(r) for r in profile["port_forwards"]), key=lambda f: (f["protocol"], f["ports"])
        ),
    )


def _station(profile: dict) -> dict:
    """Router with the roles swapped: Wi-Fi client is the WAN, Ethernet is the LAN. NAT is always on."""
    uplink = profile["uplink"]
    is_open = uplink["security"] == "open"
    return dict(
        _routed(profile),
        wan_if=WIRELESS,
        lan_if=ETHERNET,
        nat=True,
        port_forwards=[],
        uplink={
            "ssid": uplink["ssid"],
            "security": uplink["security"],
            "passphrase": None if is_open else uplink["passphrase"],
            "hidden": uplink["hidden"],
        },
    )


def derive(doc: dict) -> dict:
    mode = doc["active_mode"]
    profile = doc["profiles"][mode]
    country = doc["shared"]["country"]
    model = {
        "mode": mode,
        "hostname": doc["shared"]["hostname"],
        "country": country,
        "ssh_port": SSH_PORT,
        "ui_port": UI_PORT,
        "iot": None,
        "iot_hosts_path": IOT_HOSTS_PATH,
    }
    if mode == "station":
        model.update(_station(profile))
        return model
    model.update(ap_if=WIRELESS, wifi=_wifi(profile["wifi"], country))
    if mode == "router":
        model.update(_router(profile))
    else:
        model.update(eth_if=ETHERNET, bridge_if=BRIDGE, management=_addressing(profile["management"]))
    return model
