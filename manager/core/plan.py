"""What has to change on the system to go from the applied files to a new document."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Dict, Iterable, Mapping, Optional, Tuple

from .derive import derive
from .files import BY_PATH
from .render import Rendered, render

LAN_ADDRESS_DROPIN = "/etc/systemd/system/hostapd.service.d/lan-ip.conf"
ISOLATION_DROPIN = "/etc/systemd/system/hostapd.service.d/wifi-isolation.conf"

# Execution order and what "apply a change" means for each service.
# "enable" is enable + restart, "disable" is stop + disable.
# dnsmasq must be restarted: SIGHUP does not reread its config file.
ORDER = (
    ("systemd", "daemon-reload"),
    ("networkmanager", "reload"),
    ("hostname", "set"),
    ("sysctl", "apply"),
    ("lan-address", "flush"),
    ("wifi-isolation", "off"),
    ("hostapd", "restart"),
    ("dnsmasq", "restart"),
    ("nftables", "reload"),
)


UNITS = ("hostapd", "dnsmasq", "nftables")  # have to be enabled to start at boot


@dataclass(frozen=True)
class Action:
    service: str
    verb: str


@dataclass(frozen=True)
class Plan:
    write: Tuple[Rendered, ...]
    remove: Tuple[str, ...]
    actions: Tuple[Action, ...]
    risky: Tuple[str, ...]  # settings that require confirmation
    waits_for_dfs: bool  # the confirm timer must start only after the AP is up

    @property
    def empty(self) -> bool:
        return not (self.write or self.remove)


def hashes(files: Iterable[Rendered]) -> Dict[str, str]:
    return {f.path: hashlib.sha256(f.content).hexdigest() for f in files}


def _management_path(model: dict) -> dict:
    """Settings that can cut the user off if they are wrong."""
    result = {key: model.get(key) for key in ("country", "wifi", "lan", "wan_ssh", "management", "iot")}
    if "wan" in model:
        result["wan"] = {k: v for k, v in model["wan"].items() if k != "dns"}
    if model["mode"] == "bridge":
        result["hostname"] = model["hostname"]  # the UI is reached as hostname.local
    return result


def _risks(previous: Optional[dict], doc: dict) -> Tuple[str, ...]:
    if previous is None:
        return ("no previous configuration",)
    old, new = derive(previous), derive(doc)
    if old["mode"] != new["mode"]:
        return ("mode",)
    old_path, new_path = _management_path(old), _management_path(new)
    return tuple(sorted(key for key in new_path if new_path[key] != old_path.get(key)))


def make_plan(
    doc: dict,
    applied: Mapping[str, str],
    previous: Optional[dict] = None,
    *,
    force_enable: bool = False,
) -> Plan:
    """doc and previous are validated documents; applied is hashes() of the installed files."""
    files = render(doc)
    new = hashes(files)
    write = tuple(f for f in files if applied.get(f.path) != new[f.path])
    remove = tuple(sorted(set(applied) - set(new)))

    touched = [BY_PATH[p] for p in [f.path for f in write] + list(remove) if p in BY_PATH]
    services = {f.service for f in touched}
    if any(f.systemd for f in touched):
        services.add("systemd")
    if LAN_ADDRESS_DROPIN in remove:
        services.add("lan-address")  # the address it added would stay on wlan0
    if ISOLATION_DROPIN in remove:
        services.add("wifi-isolation")  # the chip keeps ap_isolate across hostapd restarts

    running = {BY_PATH[f.path].service for f in files} | {"systemd", "lan-address", "wifi-isolation"}
    installed = (
        {BY_PATH[p].service for p in applied if p in BY_PATH and applied[p]}
        if previous is not None
        else set()
    )

    def action(service: str, verb: str) -> Action:
        if service not in running:
            return Action(service, "disable")
        if service in UNITS and (force_enable or service not in installed):
            return Action(service, "enable")
        return Action(service, verb)

    ordered = [action(service, verb) for service, verb in ORDER if service in services]
    # Teardown before setup (after daemon-reload): stop services that go away and flush the old LAN
    # address first, so e.g. hostapd releases wlan0 before NetworkManager takes it for station mode.
    reload = [a for a in ordered if a.service == "systemd"]
    teardown = [a for a in ordered if a.verb in ("disable", "flush", "off")]
    setup = [a for a in ordered if a not in reload and a not in teardown]
    actions = tuple(reload + teardown + setup)
    changed = bool(write or remove)
    restarts_ap = any(a.service == "hostapd" for a in actions)
    return Plan(
        write=write,
        remove=remove,
        actions=actions,
        risky=_risks(previous, doc) if changed else (),
        waits_for_dfs=restarts_ap and bool(derive(doc).get("wifi", {}).get("dfs")),
    )
