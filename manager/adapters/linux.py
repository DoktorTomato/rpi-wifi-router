"""Real Linux/Raspberry Pi OS adapter."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..core.channels import Capabilities
from ..core.render import Rendered
from .base import AdapterError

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


def _run(args: Sequence[str], *, check: bool = True, timeout: float = 30.0) -> subprocess.CompletedProcess:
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

    def is_ap_operational(self, interface: str) -> bool:
        proc = _run(["hostapd_cli", "-i", interface, "status"], check=False)
        if proc.returncode == 0 and "state=ENABLED" in proc.stdout:
            return True
        iw = _run(["iw", "dev", interface, "info"], check=False)
        return iw.returncode == 0 and "type AP" in iw.stdout and "channel " in iw.stdout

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
