"""Low-level staging, dry-checks, applying plans, health checks, and rollback."""
from __future__ import annotations

import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Dict, Iterable, Mapping, Optional

from ..adapters.base import AdapterError, SystemAdapter
from ..core.derive import WIRELESS, derive
from ..core.plan import Plan, hashes, make_plan
from ..core.render import Rendered, render
from ..errors import ApplyError
from .segments import isolation_lock, sync_segments

LOG = logging.getLogger("manager.apply")

NFTABLES_PATH = "/etc/nftables.conf"
DNSMASQ_PATH = "/etc/dnsmasq.d/router.conf"


def stage_and_dry_check(files: Iterable[Rendered], adapter: SystemAdapter) -> None:
    """Write staged files to a private temp dir and run tool syntax checks."""
    staged = list(files)
    if not staged:
        return
    with tempfile.TemporaryDirectory(prefix="rpi-router-stage-") as tmp:
        stage_root = Path(tmp)
        if os.name == "posix":
            os.chmod(stage_root, 0o700)
        paths_written: Dict[str, Path] = {}
        for item in staged:
            target = stage_root / item.path.lstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(item.content)
            paths_written[item.path] = target

        if NFTABLES_PATH in paths_written:
            adapter.check_nftables(paths_written[NFTABLES_PATH])
        if DNSMASQ_PATH in paths_written:
            adapter.check_dnsmasq(paths_written[DNSMASQ_PATH])


def run_actions(doc: dict, plan: Plan, adapter: SystemAdapter) -> None:
    """Execute planned service and system actions in dependency order."""
    mode = doc["active_mode"]
    hostname = doc["shared"]["hostname"]
    for action in plan.actions:
        LOG.info("action service=%s verb=%s", action.service, action.verb)
        if action.service == "systemd" and action.verb == "daemon-reload":
            adapter.systemd_daemon_reload()
        elif action.service == "networkmanager" and action.verb == "reload":
            adapter.networkmanager_reload(mode)
        elif action.service == "hostname" and action.verb == "set":
            adapter.set_hostname(hostname)
        elif action.service == "sysctl" and action.verb == "apply":
            adapter.sysctl_apply()
        elif action.service == "lan-address" and action.verb == "flush":
            adapter.flush_ipv4(WIRELESS)
        elif action.service == "wifi-isolation" and action.verb == "off":
            try:
                with isolation_lock:
                    adapter.set_wifi_isolation(False)
            except AdapterError as exc:
                # Not fatal: main devices stay isolated from each other until a reboot. Stopping here would
                # also break the rollback of an apply that failed because the chip refuses the setting.
                LOG.warning("could not turn Wi-Fi client isolation off: %s", exc)
        else:
            adapter.service_action(action.service, action.verb)


def _run_plan(doc: dict, plan: Plan, adapter: SystemAdapter) -> None:
    """Write and remove files, run the actions, and let connected devices back through the new firewall."""
    if plan.write:
        adapter.write_files(plan.write)
    if plan.remove:
        adapter.remove_files(plan.remove)
    if derive(doc)["iot"] and adapter.read_iot_hosts() is None:
        adapter.write_iot_hosts("", restart=False)  # it is in /run, and dnsmasq complains about a missing file
    run_actions(doc, plan, adapter)
    try:
        sync_segments(adapter)  # a firewall reload empties the device sets
    except AdapterError as exc:
        LOG.warning("could not sync Wi-Fi segments, the watcher will retry: %s", exc)


def wait_for_ap_ready(
    adapter: SystemAdapter,
    interface: str = WIRELESS,
    *,
    timeout: float = 90.0,
    poll_interval: float = 0.2,
) -> None:
    """Wait for hostapd AP to finish DFS CAC and become operational."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if adapter.is_ap_operational(interface):
            return
        if time.monotonic() >= deadline:
            raise AdapterError("AP on %s did not become operational within %.1fs" % (interface, timeout))
        time.sleep(max(0.005, min(poll_interval, max(0.0, deadline - time.monotonic()))))


def health_check(
    doc: dict,
    adapter: SystemAdapter,
    *,
    timeout: float = 5.0,
    poll_interval: float = 0.25,
) -> None:
    """Verify local services, interfaces, firewall, and DHCP — never requires internet."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        failures = _health_check_once(doc, adapter)
        if not failures:
            return
        if time.monotonic() >= deadline:
            raise AdapterError("health check failed: " + "; ".join(failures))
        time.sleep(max(0.01, min(poll_interval, max(0.0, deadline - time.monotonic()))))


def _health_check_once(doc: dict, adapter: SystemAdapter) -> list[str]:
    model = derive(doc)
    failures: list[str] = []

    expected_units = ["nftables"]
    if model["mode"] in ("router", "bridge"):
        expected_units.append("hostapd")
    if model["mode"] in ("router", "station"):
        expected_units.append("dnsmasq")
    for unit in expected_units:
        if not adapter.is_service_active(unit):
            failures.append("service %s is not active" % unit)

    if not adapter.is_nftables_loaded():
        failures.append("nftables ruleset is not loaded")

    if model["mode"] == "router":
        lan_if = model["lan_if"]
        lan_ip = model["lan"]["address"]
        if lan_ip not in adapter.interface_ipv4_addresses(lan_if):
            failures.append("interface %s does not have expected IP %s" % (lan_if, lan_ip))
        if model["dhcp"]["enabled"] and not adapter.is_dhcp_listening(lan_ip):
            failures.append("DHCP server is not listening on %s" % lan_ip)
        if model["iot"]:
            iot_ip = model["iot"]["address"]
            if iot_ip not in adapter.interface_ipv4_addresses(lan_if):
                failures.append("interface %s does not have expected IP %s" % (lan_if, iot_ip))
            if not adapter.is_dhcp_listening(iot_ip):
                failures.append("DHCP server is not listening on %s" % iot_ip)
            if not adapter.is_wifi_isolation_enforced():
                failures.append("Wi-Fi client isolation is not active")
    elif model["mode"] == "station":
        # Only what is inside the Pi. The upstream Wi-Fi and internet are never checked: an out-of-range
        # network must not make a correct config fail (or fall back at boot). Without a cable on eth0,
        # NetworkManager does not assign the LAN address, which is also fine.
        lan_if = model["lan_if"]
        lan_ip = model["lan"]["address"]
        if adapter.has_carrier(lan_if):
            if lan_ip not in adapter.interface_ipv4_addresses(lan_if):
                failures.append("interface %s does not have expected IP %s" % (lan_if, lan_ip))
            elif model["dhcp"]["enabled"] and not adapter.is_dhcp_listening(lan_ip):
                failures.append("DHCP server is not listening on %s" % lan_ip)
    elif model["mode"] == "bridge":
        br_if = model["bridge_if"]
        if not adapter.is_interface_up(br_if):
            failures.append("bridge interface %s is not up" % br_if)
        mgmt = model["management"]
        if mgmt["method"] == "static":
            if mgmt["address"] not in adapter.interface_ipv4_addresses(br_if):
                failures.append("bridge %s does not have expected IP %s" % (br_if, mgmt["address"]))

    return failures


def _restore_previous(previous_doc: dict, failed_hashes: Mapping[str, str], adapter: SystemAdapter) -> bool:
    """Best-effort rollback to a previously working document."""
    try:
        rollback_plan = make_plan(previous_doc, failed_hashes, previous_doc)
        _run_plan(previous_doc, rollback_plan, adapter)
        return True
    except Exception:
        LOG.exception("rollback after failed apply also failed")
        return False


def execute_plan(
    doc: dict,
    plan: Plan,
    adapter: SystemAdapter,
    *,
    previous_doc: Optional[dict] = None,
    dfs_startup_timeout: float = 90.0,
    dfs_poll_interval: float = 0.2,
    health_timeout: float = 5.0,
) -> Dict[str, str]:
    """Dry-check, apply files and actions, wait for DFS if needed, and verify health."""
    LOG.info(
        "stage=dry_check write=%d remove=%d actions=%d",
        len(plan.write),
        len(plan.remove),
        len(plan.actions),
    )
    try:
        stage_and_dry_check(plan.write, adapter)
    except AdapterError as exc:
        raise ApplyError(str(exc), stage="dry_check", rolled_back=False) from exc

    new_hashes = hashes(render(doc))
    stage = "apply"
    try:
        LOG.info("stage=apply mode=%s", doc["active_mode"])
        _run_plan(doc, plan, adapter)

        if plan.waits_for_dfs:
            stage = "dfs_wait"
            LOG.info("stage=dfs_wait timeout=%.1fs", dfs_startup_timeout)
            wait_for_ap_ready(
                adapter,
                WIRELESS,
                timeout=dfs_startup_timeout,
                poll_interval=dfs_poll_interval,
            )

        stage = "health_check"
        LOG.info("stage=health_check mode=%s", doc["active_mode"])
        health_check(doc, adapter, timeout=health_timeout)
        return new_hashes
    except AdapterError as exc:
        rolled_back = False
        if previous_doc is not None:
            LOG.warning("stage=%s failed (%s); rolling back", stage, exc)
            rolled_back = _restore_previous(previous_doc, new_hashes, adapter)
        raise ApplyError(str(exc), stage=stage, rolled_back=rolled_back) from exc
