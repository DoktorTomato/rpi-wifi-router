#!/usr/bin/env python3
"""Cross-platform (Windows / macOS / Linux) dev helper to sync code to a Raspberry Pi over SSH.

Examples:
    python scripts/sync_pi.py pi@192.168.2.2
    python scripts/sync_pi.py pi@fe80::da3a:ddff:fee3:2b6%20
    RPI_HOST=pi@192.168.2.2 python scripts/sync_pi.py --test

Default mode streams the local project files (manager/, config/, templates/, system/,
scripts/, tests/, webui/, docs/) over SSH as a POSIX tar archive — works even without
internet on the Pi and preserves remote config/local.json, .venv/, and .git/.
"""
from __future__ import annotations

import argparse
import io
import os
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Top-level items to sync in tar mode (safe: never overwrites remote .venv/, .git/, or config/local.json)
SYNC_DIRS = ("manager", "config", "templates", "system", "scripts", "tests", "webui", "docs")
SYNC_FILES = ("pytest.ini", "README.md")

EXCLUDE_DIR_NAMES = {"__pycache__", ".pytest_cache", ".venv", "node_modules", ".git", "out"}
EXCLUDE_REL_PATHS = {
    "config/local.json",
    "docs/config-manager-design.md",
}
EXCLUDE_PREFIXES = ("docs/adr/",)
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".swp", ".tmp")


def _split_target(target: str) -> Tuple[Optional[str], str]:
    if "@" in target:
        user, host = target.split("@", 1)
        return user, host
    return None, target


def _is_ipv6(host: str) -> bool:
    return ":" in host


def _ssh_base(target: str, key: Optional[str]) -> List[str]:
    _, host = _split_target(target)
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
    if _is_ipv6(host):
        cmd.append("-6")
    if key:
        cmd.extend(["-i", key])
    cmd.append(target)
    return cmd


def _should_skip(rel_posix: str, path: Path) -> bool:
    parts = rel_posix.split("/")
    if any(p in EXCLUDE_DIR_NAMES for p in parts):
        return True
    if rel_posix in EXCLUDE_REL_PATHS:
        return True
    if any(rel_posix.startswith(prefix) for prefix in EXCLUDE_PREFIXES):
        return True
    if path.suffix in EXCLUDE_SUFFIXES:
        return True
    return False


def _iter_sync_files(root: Path) -> Iterable[Tuple[Path, str]]:
    for name in SYNC_FILES:
        path = root / name
        if path.is_file():
            yield path, name
    for folder in SYNC_DIRS:
        base = root / folder
        if not base.is_dir():
            continue
        for item in sorted(base.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(root).as_posix()
            if _should_skip(rel, item):
                continue
            yield item, rel


def _build_tar_bytes(root: Path) -> Tuple[bytes, int]:
    """Create a clean POSIX tar archive with LF-safe metadata and executable bits for scripts."""
    buf = io.BytesIO()
    count = 0
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
        for path, rel in _iter_sync_files(root):
            data = path.read_bytes()
            # Normalize shell scripts to LF when deploying from Windows
            if path.suffix == ".sh":
                data = data.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            info.mtime = int(path.stat().st_mtime)
            info.mode = 0o755 if path.suffix == ".sh" else 0o644
            tf.addfile(info, io.BytesIO(data))
            count += 1
    return buf.getvalue(), count


def _run_ssh_script(target: str, key: Optional[str], script: str, *, input_bytes: Optional[bytes] = None) -> int:
    cmd = _ssh_base(target, key) + ["bash -s"]
    if input_bytes is None:
        proc = subprocess.run(cmd, input=script.encode("utf-8"))
        return proc.returncode
    # When streaming binary payload on stdin, pass the script as a single-line bash -c argument
    cmd = _ssh_base(target, key) + [script]
    proc = subprocess.run(cmd, input=input_bytes)
    return proc.returncode


def _sync_tar(target: str, key: Optional[str], remote_dir: str) -> None:
    archive, count = _build_tar_bytes(ROOT)
    print(f"Uploading {count} files ({len(archive) / 1024:.1f} KiB) to {target}:{remote_dir} ...", flush=True)
    qdir = shlex.quote(remote_dir)
    # -m ignores archive timestamps (Pi without RTC/NTP often has an older clock)
    remote_cmd = f"mkdir -p {qdir} && tar -xzmf - -C {qdir} --no-same-owner"
    rc = _run_ssh_script(target, key, remote_cmd, input_bytes=archive)
    if rc != 0:
        raise SystemExit(f"Upload failed (exit code {rc})")


def _sync_git(target: str, key: Optional[str], remote_dir: str) -> None:
    branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(ROOT), text=True).strip()
    if branch == "HEAD":
        raise SystemExit("--git mode requires a named branch (not detached HEAD)")
    print(f"Creating git bundle for branch '{branch}' ...", flush=True)
    # Bundle full branch ref so it works even if remote lacks recent history
    bundle = subprocess.check_output(["git", "bundle", "create", "-", branch], cwd=str(ROOT))
    print(f"Streaming git bundle ({len(bundle) / 1024:.1f} KiB) to {target}:{remote_dir} ...", flush=True)
    qdir = shlex.quote(remote_dir)
    qbranch = shlex.quote(branch)
    remote_cmd = (
        f"set -e; tmp=$(mktemp /tmp/sync-pi-XXXXXX.bundle); "
        f"trap 'rm -f \"$tmp\"' EXIT; cat > \"$tmp\"; "
        f"cd {qdir}; git fetch \"$tmp\" {qbranch}:{qbranch} --force; git checkout {qbranch}"
    )
    rc = _run_ssh_script(target, key, remote_cmd, input_bytes=bundle)
    if rc != 0:
        raise SystemExit(f"Git bundle sync failed (exit code {rc})")


def _post_sync(
    target: str,
    key: Optional[str],
    remote_dir: str,
    *,
    install_deps: bool,
    run_tests: bool,
    restart: bool,
    services: Sequence[str],
) -> None:
    lines = [
        "set -euo pipefail",
        f"cd {shlex.quote(remote_dir)}",
        'VENV_PY=".venv/bin/python"',
        'if [ ! -x "$VENV_PY" ]; then python3 -m venv .venv; fi',
    ]
    if install_deps:
        lines.append('.venv/bin/pip install -r scripts/requirements.txt')
    if run_tests:
        lines.append('if [ -x .venv/bin/pytest ]; then .venv/bin/pytest -q; else echo "pytest not installed in .venv, skipping"; fi')
    if restart and services:
        lines.append("for unit in " + " ".join(services) + "; do")
        lines.append('  if [ -f "system/${unit}.service" ]; then')
        lines.append('    sudo install -m 0644 "system/${unit}.service" "/etc/systemd/system/${unit}.service"')
        lines.append("  fi")
        lines.append("done")
        lines.append("sudo systemctl daemon-reload")
        for unit in services:
            # Not `list-unit-files | grep -q`: with pipefail, grep exiting early can fail the pipe (SIGPIPE)
            # and the restart is silently skipped.
            lines.append(f'if systemctl cat "{unit}.service" >/dev/null 2>&1; then')
            lines.append(f'  sudo systemctl restart "{unit}.service"')
            lines.append(f'  echo "service {unit}: $(systemctl is-active "{unit}.service" || true)"')
            lines.append("fi")
        if "rpi-router-manager" in services:
            lines.append("for i in $(seq 1 25); do [ -S /run/rpi-router/manager.sock ] && break; sleep 0.4; done")
            lines.append('"$VENV_PY" -m manager status | head -n 14 || true')

    script = "\n".join(lines) + "\n"
    rc = _run_ssh_script(target, key, script)
    if rc != 0:
        raise SystemExit(f"Post-sync step failed (exit code {rc})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sync local router code to a Raspberry Pi over SSH.")
    parser.add_argument(
        "target",
        nargs="?",
        default=os.environ.get("RPI_HOST"),
        help="SSH target like pi@192.168.2.2 or pi@fe80::...%%20 (or set RPI_HOST env var)",
    )
    parser.add_argument("-i", "--key", default=os.environ.get("RPI_SSH_KEY"), help="Optional SSH private key path")
    parser.add_argument("--remote-dir", default="/home/pi/rpi-wifi-router", help="Target repo directory on the Pi")
    parser.add_argument("--git", action="store_true", help="Sync committed HEAD via git bundle instead of working tree")
    parser.add_argument("--build-ui", action="store_true", help="Build webui/frontend into webui/static/ before syncing")
    parser.add_argument("--install-deps", action="store_true", help="Run pip install -r scripts/requirements.txt on Pi")
    parser.add_argument("--test", action="store_true", help="Run pytest on the Pi after syncing")
    parser.add_argument("--no-restart", action="store_true", help="Do not restart systemd services")
    parser.add_argument(
        "--services",
        nargs="+",
        default=["rpi-router-manager", "rpi-router-webui"],
        help="Systemd service names (without .service) to update & restart if present",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.target:
        raise SystemExit("Missing SSH target. Pass e.g. `pi@192.168.2.2` or set RPI_HOST.")

    if args.build_ui:
        frontend_dir = ROOT / "webui" / "frontend"
        if not frontend_dir.is_dir():
            raise SystemExit("Cannot --build-ui: webui/frontend directory not found")
        print("Building Web UI frontend into webui/static/ ...", flush=True)
        npm_bin = "npm.cmd" if os.name == "nt" else "npm"
        rc = subprocess.run([npm_bin, "run", "build"], cwd=str(frontend_dir)).returncode
        if rc != 0:
            raise SystemExit(f"Frontend build failed (exit code {rc})")

    if not args.git and (ROOT / "webui" / "frontend").is_dir() and not (ROOT / "webui" / "static" / "index.html").is_file():
        print("Warning: webui/static/index.html is missing. Pass --build-ui to build the frontend first.", file=sys.stderr)

    if args.git:
        _sync_git(args.target, args.key, args.remote_dir)
    else:
        _sync_tar(args.target, args.key, args.remote_dir)

    _post_sync(
        args.target,
        args.key,
        args.remote_dir,
        install_deps=args.install_deps,
        run_tests=args.test,
        restart=not args.no_restart,
        services=args.services,
    )
    print("Sync complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
