"""Real Linux/Raspberry Pi OS adapter."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..core.channels import Capabilities
from ..core.derive import WIRELESS
from ..core.files import IOT_HOSTS_PATH
from ..core.render import Rendered
from ..core.segments import Segments, parse_nft_set
from . import brcm
from .base import AdapterError
from .hostapd_ctrl import HostapdEvents

DNSMASQ_LEASES_PATH = Path("/var/lib/misc/dnsmasq.leases")
ETC_HOSTS_PATH = Path("/etc/hosts")


def update_etc_hosts(content: str, hostname: str) -> str:
    """Update or append the 127.0.1.1 entry in /etc/hosts cleanly."""
    lines = content.splitlines()
    replaced = False
    new_lines: List[str] = []
    for line in lines:
        if re.match(r"^\s*127\.0\.1\.1\s+", line):
            new_lines.append("127.0.1.1\t%s" % hostname)
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        new_lines.append("127.0.1.1\t%s" % hostname)
    return "\n".join(new_lines) + "\n"


def _run(
    args: Sequence[str], *, check: bool = True, timeout: float = 30.0, input: Optional[str] = None
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    path = env.get("PATH", "")
    for extra in ("/usr/sbin", "/sbin"):
        if extra not in path.split(os.pathsep):
            path = f"{extra}{os.pathsep}{path}" if path else extra
    env["PATH"] = path
    try:
        proc = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
            input=input,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AdapterError("command %s failed: %s" % (" ".join(args), exc)) from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise AdapterError("command %s exited %d: %s" % (" ".join(args), proc.returncode, detail))
    return proc


class LinuxAdapter:
    """SystemAdapter backed by Linux commands and filesystem paths."""

    def __init__(
        self,
        *,
        root: Path = Path("/"),
        capabilities: Capabilities = Capabilities(),
        leases_path: Path = DNSMASQ_LEASES_PATH,
    ):
        self.root = Path(root)
        self._capabilities = capabilities
        self.leases_path = Path(leases_path)
        self._ap_events = HostapdEvents()

    def _target(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    # --- Files ---
    def write_files(self, files: Iterable[Rendered]) -> None:
        for item in files:
            target = self._target(item.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".rpi-mgr-", dir=str(target.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(item.content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp_path, item.perms)
                os.replace(tmp_path, target)
            except Exception as exc:
                tmp_path.unlink(missing_ok=True)
                raise AdapterError("failed writing %s: %s" % (item.path, exc)) from exc

    def remove_files(self, paths: Iterable[str]) -> None:
        for path in paths:
            try:
                self._target(path).unlink(missing_ok=True)
            except OSError as exc:
                raise AdapterError("failed removing %s: %s" % (path, exc)) from exc

    def read_files(self, paths: Iterable[str]) -> Dict[str, Tuple[bytes, int]]:
        snapshot: Dict[str, Tuple[bytes, int]] = {}
        for path in paths:
            target = self._target(path)
            if target.exists():
                snapshot[path] = (target.read_bytes(), target.stat().st_mode & 0o777)
        return snapshot

    # --- Dry checks ---
    def check_nftables(self, staged_path: Path) -> None:
        _run(["nft", "-c", "-f", str(staged_path)])

    def check_dnsmasq(self, staged_path: Path) -> None:
        _run(["dnsmasq", "--test", "-C", str(staged_path)])

    # --- Actions ---
    def systemd_daemon_reload(self) -> None:
        _run(["systemctl", "daemon-reload"])

    def networkmanager_reload(self, mode: str) -> None:
        if mode in ("router", "bridge"):
            # Leaving station mode: disconnect while NetworkManager still manages wlan0 and still has the
            # profiles loaded (their keyfiles are already deleted, but NM only notices on "connection reload").
            for name in ("station-uplink", "station-lan"):
                _run(["nmcli", "connection", "down", name], check=False)
        # "general reload" rereads conf.d: whether NetworkManager manages wlan0 is decided only by
        # 99-unmanaged-wlan0.conf (present in AP modes). `nmcli device set wlan0 managed ...` cannot
        # override an unmanaged-devices= line, so it is not used.
        _run(["nmcli", "general", "reload"], check=False)
        _run(["nmcli", "connection", "reload"])
        if mode == "router":
            _run(["nmcli", "connection", "down", "bridge-eth0"], check=False)
            _run(["nmcli", "connection", "down", "bridge-br0"], check=False)
            # Do not fail when WAN has no upstream cable/DHCP server (environment, not config).
            _run(["nmcli", "--wait", "10", "connection", "up", "router-wan"], check=False, timeout=15.0)
        elif mode == "bridge":
            _run(["nmcli", "connection", "down", "router-wan"], check=False)
            _run(["nmcli", "--wait", "10", "connection", "up", "bridge-br0"], check=False, timeout=15.0)
            _run(["nmcli", "--wait", "10", "connection", "up", "bridge-eth0"], check=False, timeout=15.0)
        elif mode == "station":
            for name in ("router-wan", "bridge-br0", "bridge-eth0"):
                _run(["nmcli", "connection", "down", name], check=False)
            # Without a cable this fails; the health check allows that (no carrier, nothing to serve).
            _run(["nmcli", "--wait", "10", "connection", "up", "station-lan"], check=False, timeout=20.0)
            # Do not wait for association: the upstream network may be out of range, and a slow
            # wait would fail the apply (and at boot throw away a correct config). Autoconnect retries.
            _run(["nmcli", "--wait", "0", "connection", "up", "station-uplink"], check=False)

    def set_hostname(self, hostname: str) -> None:
        hosts = self._target(str(ETC_HOSTS_PATH))
        current = hosts.read_text(encoding="utf-8") if hosts.exists() else "127.0.0.1\tlocalhost\n"
        updated = update_etc_hosts(current, hostname)
        self.write_files([Rendered(str(ETC_HOSTS_PATH), 0o644, updated.encode("utf-8"))])
        proc = _run(["hostnamectl", "set-hostname", hostname], check=False)
        if proc.returncode != 0:
            _run(["hostname", hostname])

    def sysctl_apply(self) -> None:
        _run(["sysctl", "--system"])

    def flush_ipv4(self, interface: str) -> None:
        _run(["ip", "-4", "addr", "flush", "dev", interface], check=False)

    def set_wifi_isolation(self, enabled: bool) -> None:
        try:
            brcm.apply(WIRELESS, brcm.ISOLATION_ON if enabled else brcm.ISOLATION_OFF)
        except brcm.BrcmError as exc:
            raise AdapterError(str(exc)) from exc
        if not enabled:
            # Removing a line from a sysctl.d file does not undo it.
            _run([
                "sysctl", "-w",
                "net.ipv4.conf.%s.proxy_arp_pvlan=0" % WIRELESS,
                "net.ipv4.conf.%s.send_redirects=1" % WIRELESS,
                "net.ipv4.conf.all.send_redirects=1",
            ])

    def service_action(self, unit: str, verb: str) -> None:
        if unit == "nftables":
            if verb == "enable":
                _run(["systemctl", "enable", "nftables"])
                _run(["nft", "-f", "/etc/nftables.conf"])
                _run(["systemctl", "restart", "nftables"])
            elif verb == "reload":
                _run(["nft", "-f", "/etc/nftables.conf"])
                if not self.is_service_active("nftables"):
                    _run(["systemctl", "start", "nftables"])
            elif verb == "restart":
                _run(["systemctl", "restart", "nftables"])
            elif verb == "disable":
                _run(["systemctl", "disable", "--now", "nftables"])
            else:
                raise AdapterError("unsupported verb %s for %s" % (verb, unit))
            return

        if verb == "enable":
            _run(["systemctl", "enable", unit])
            _run(["systemctl", "restart", unit])
        elif verb == "disable":
            _run(["systemctl", "disable", "--now", unit])
        elif verb == "restart":
            _run(["systemctl", "restart", unit])
        elif verb == "reload":
            _run(["systemctl", "reload", unit])
        else:
            raise AdapterError("unsupported verb %s for %s" % (verb, unit))

    # --- Health & DFS probes ---
    def is_service_active(self, unit: str) -> bool:
        return self.read_service_state(unit) == "active"

    def interface_ipv4_addresses(self, interface: str) -> List[str]:
        proc = _run(["ip", "-j", "-4", "addr", "show", "dev", interface], check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            return []
        ips: List[str] = []
        for entry in data:
            for addr in entry.get("addr_info", []):
                if addr.get("family") == "inet" and addr.get("local"):
                    ips.append(str(addr["local"]))
        return ips

    def is_interface_up(self, interface: str) -> bool:
        proc = _run(["ip", "-j", "link", "show", "dev", interface], check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            return False
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            return False
        if not data:
            return False
        flags = data[0].get("flags", [])
        operstate = str(data[0].get("operstate", "")).upper()
        return "UP" in flags and operstate in ("UP", "UNKNOWN")

    def is_nftables_loaded(self) -> bool:
        proc = _run(["nft", "list", "tables"], check=False)
        return proc.returncode == 0 and "table inet filter" in proc.stdout

    def is_dhcp_listening(self, address: str) -> bool:
        proc = _run(["ss", "-ulnpH"], check=False)
        if proc.returncode != 0:
            return False
        for line in proc.stdout.splitlines():
            if ":67" in line and (address in line or "0.0.0.0:67" in line or "*:67" in line):
                return True
        return False

    def reconnect_uplink(self) -> None:
        # A manual "up" is not subject to the autoconnect block NetworkManager sets after repeated
        # handshake failures. --wait 0: the watchdog must not stall on an out-of-range network.
        _run(["nmcli", "--wait", "0", "connection", "up", "station-uplink"], check=False)

    def has_carrier(self, interface: str) -> bool:
        try:
            return (Path("/sys/class/net") / interface / "carrier").read_text(encoding="utf-8").strip() == "1"
        except OSError:  # missing interface, or reading carrier of an interface that is down
            return False

    def is_wifi_isolation_enforced(self) -> bool:
        return self._chip_has_isolation_value("ap_isolate")

    def is_arp_offload_off(self) -> bool:
        return self._chip_has_isolation_value("arpoe")

    @staticmethod
    def _chip_has_isolation_value(name: str) -> bool:
        try:
            return brcm.get_u32(WIRELESS, name) == brcm.ISOLATION_ON[name]
        except brcm.BrcmError:
            return False

    def is_ap_operational(self, interface: str) -> bool:
        proc = _run(["hostapd_cli", "-i", interface, "status"], check=False)
        if proc.returncode == 0 and "state=ENABLED" in proc.stdout:
            return True
        iw = _run(["iw", "dev", interface, "info"], check=False)
        return iw.returncode == 0 and "type AP" in iw.stdout and "channel " in iw.stdout

    # --- Wi-Fi segments (IoT) ---
    def read_ap_stations(self) -> str:
        proc = _run(["hostapd_cli", "-i", WIRELESS, "all_sta"], check=False)
        # A lost connection gives an exit code; a timeout only prints "'STA-FIRST' command timed out." to stdout.
        problem = re.search(r"^'.*' command (?:timed out|failed)\.", proc.stdout, re.M)
        refused = proc.returncode != 0 and not proc.stdout.strip()
        if problem or (refused and self.is_service_active("hostapd")):
            # An empty or partial list would cut off connected devices.
            detail = problem.group(0) if problem else (proc.stderr or "").strip()
            raise AdapterError("cannot read the device list from hostapd: %s" % detail)
        return proc.stdout

    def read_segments(self) -> Optional[Segments]:
        found = []
        for name in ("main_macs", "iot_macs"):
            proc = _run(["nft", "-j", "list", "set", "inet", "filter", name], check=False)
            if proc.returncode != 0:
                return None
            found.append(parse_nft_set(proc.stdout))
        return Segments(*found)

    def deauthenticate(self, mac: str) -> None:
        _run(["hostapd_cli", "-i", WIRELESS, "deauthenticate", mac], check=False)

    def read_iot_hosts(self) -> Optional[str]:
        try:
            return self._target(IOT_HOSTS_PATH).read_text(encoding="ascii")
        except FileNotFoundError:
            return None

    def write_iot_hosts(self, content: str, restart: bool = True) -> None:
        if self.read_iot_hosts() == content:
            return
        self.write_files([Rendered(IOT_HOSTS_PATH, 0o644, content.encode("ascii"))])  # dnsmasq reads it as its own user
        if restart:
            try:
                # Not "reload": dnsmasq 2.90 can crash (SIGSEGV) when it reads the file again while serving DHCP.
                self.service_action("dnsmasq", "restart")
            except AdapterError:
                self._target(IOT_HOSTS_PATH).unlink(missing_ok=True)  # so that the next call sees a change and tries again
                raise

    def apply_nft_script(self, script: str) -> None:
        _run(["nft", "-f", "-"], input=script)

    def wait_ap_event(self, timeout: float) -> None:
        self._ap_events.wait(timeout)

    # --- Status & hardware probes ---
    def read_ip_addr_json(self) -> str:
        proc = _run(["ip", "-j", "-s", "addr"], check=False)
        return proc.stdout if proc.returncode == 0 else "[]"

    def read_ip_route_json(self) -> str:
        proc = _run(["ip", "-j", "route", "show", "default"], check=False)
        return proc.stdout if proc.returncode == 0 else "[]"

    def read_iw_info(self, interface: str) -> str:
        proc = _run(["iw", "dev", interface, "info"], check=False)
        return proc.stdout if proc.returncode == 0 else ""

    def read_iw_stations(self, interface: str) -> str:
        proc = _run(["iw", "dev", interface, "station", "dump"], check=False)
        return proc.stdout if proc.returncode == 0 else ""

    def read_iw_link(self, interface: str) -> str:
        proc = _run(["iw", "dev", interface, "link"], check=False)
        return proc.stdout if proc.returncode == 0 else ""

    def scan_wifi_raw(self, *, temporary_interface: bool) -> str:
        """List nearby networks with NetworkManager.

        In AP modes wlan0 runs hostapd, so a temporary client interface is added next to it (the chip
        allows one managed + one AP interface). The AP briefly leaves its channel during the scan.
        """
        fields = ["nmcli", "-t", "-f", "SSID,CHAN,SIGNAL,SECURITY", "dev", "wifi", "list"]
        if not temporary_interface:
            return _run(fields + ["ifname", "wlan0", "--rescan", "yes"], timeout=30.0).stdout
        _run(["iw", "dev", "wlan0", "interface", "add", "wscan", "type", "managed"])
        try:
            _run(["ip", "link", "set", "wscan", "up"])
            deadline = time.monotonic() + 5.0
            while "wscan" not in _run(["nmcli", "-t", "-f", "DEVICE", "dev"], check=False).stdout.split():
                if time.monotonic() >= deadline:
                    raise AdapterError("NetworkManager did not pick up the scan interface")
                time.sleep(0.25)
            return _run(fields + ["ifname", "wscan", "--rescan", "yes"], timeout=30.0).stdout
        finally:
            _run(["iw", "dev", "wscan", "del"], check=False)

    def read_dnsmasq_leases(self) -> str:
        if not self.leases_path.exists():
            return ""
        try:
            return self.leases_path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def read_service_state(self, unit: str) -> str:
        proc = _run(["systemctl", "show", "-p", "ActiveState", "--value", unit], check=False)
        if proc.returncode != 0:
            return "unknown"
        return proc.stdout.strip() or "unknown"

    def read_link_speed(self, interface: str) -> Optional[int]:
        speed_file = Path("/sys/class/net") / interface / "speed"
        if not speed_file.exists():
            return None
        try:
            value = int(speed_file.read_text(encoding="utf-8").strip())
            return value if value > 0 else None
        except (OSError, ValueError):
            return None

    def read_uptime_seconds(self) -> float:
        uptime_file = Path("/proc/uptime")
        if not uptime_file.exists():
            return 0.0
        try:
            return float(uptime_file.read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError):
            return 0.0

    def read_capabilities(self) -> Capabilities:
        return self._capabilities
