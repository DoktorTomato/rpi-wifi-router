#!/usr/bin/env python3
"""Render the router's files from the config.

The rule: every file under templates/ is a config file for the Pi, and its path
is its destination (templates/etc/hostapd/hostapd.conf -> /etc/hostapd/hostapd.conf).
Text like {{ wifi.ssid }} inside a file is replaced with the value from the config.
Files without such text are copied as they are.

TEMPORARY dev helper until the config manager (manager/) takes over. The functions
(load_config, validate, render_all) are written so the manager can reuse them.

Usage:
    scripts/render.py [--config config/default.json] [--local config/local.json]
                      [--out build/out] [--check]

--check   validate only, write nothing.

config/local.json is gitignored. It is merged over default.json and holds the
Wi-Fi passphrase: {"wifi": {"passphrase": "8-63 characters"}}

Output: <out>/<path on the Pi> for every file, with the file mode it must have
(0600 if it contains the passphrase, else 0644).
"""
from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import jsonschema
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"


class ConfigError(Exception):
    """Raised with a list of human-readable problems."""

    def __init__(self, problems: List[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(config_path: Path, local_path: Path) -> Dict[str, Any]:
    def read(path: Path) -> Dict[str, Any]:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise ConfigError(["cannot read %s: %s" % (path, exc)])
        if not isinstance(data, dict):
            raise ConfigError(["%s must contain a JSON object" % path])
        return data

    cfg = read(config_path)
    if local_path.exists():
        cfg = deep_merge(cfg, read(local_path))
    return cfg


def validate(cfg: Dict[str, Any]) -> None:
    """Schema check, then the cross-field checks JSON Schema cannot express."""
    schema = json.loads((ROOT / "config" / "schema.json").read_text())
    problems = []  # type: List[str]
    validator = jsonschema.Draft7Validator(schema)
    for err in sorted(validator.iter_errors(cfg), key=lambda e: list(e.path)):
        where = ".".join(str(p) for p in err.path) or "(root)"
        if err.validator == "required" and "passphrase" in err.message:
            problems.append("%s: wifi.passphrase is required; set it in config/local.json" % where)
        else:
            problems.append("%s: %s" % (where, err.message))
    if problems:
        raise ConfigError(problems)

    # Semantic checks (schema already guaranteed the shapes used below).
    # Control characters (incl. a trailing newline, which Python's "$" lets through)
    # would break the line-based service configs, so reject them explicitly.
    for key in ("ssid", "passphrase"):
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cfg["wifi"][key]):
            problems.append("wifi.%s must not contain control characters" % key)
    try:
        lan = ipaddress.ip_interface("%s/%d" % (cfg["lan"]["address"], cfg["lan"]["prefix"]))
        start = ipaddress.ip_address(cfg["lan"]["dhcp"]["range_start"])
        end = ipaddress.ip_address(cfg["lan"]["dhcp"]["range_end"])
    except ValueError as exc:
        raise ConfigError(["invalid IPv4 address: %s" % exc])
    net = lan.network
    if cfg["wan"]["interface"] == cfg["lan"]["interface"]:
        problems.append("wan.interface and lan.interface must differ")
    if lan.ip in (net.network_address, net.broadcast_address):
        problems.append("lan.address must be a host address inside its subnet")
    if cfg["lan"]["dhcp"]["enabled"]:
        if start not in net or end not in net:
            problems.append("DHCP range must be inside %s" % net)
        if start > end:
            problems.append("lan.dhcp.range_start must not be after range_end")
        if start <= lan.ip <= end:
            problems.append("lan.address (%s) must not be inside the DHCP range" % lan.ip)
    if problems:
        raise ConfigError(problems)


def derive(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Values computed from the config, exposed to templates as `d`."""
    iface = ipaddress.ip_interface("%s/%d" % (cfg["lan"]["address"], cfg["lan"]["prefix"]))
    return {
        "hw_mode": "g",  # 2.4 GHz; schema only allows band "2.4" for now
        "netmask": str(iface.netmask),
        "network": str(iface.network),
    }


def render_all(cfg: Dict[str, Any]) -> List[Tuple[str, int, bytes]]:
    """Return [(path on the Pi, mode, content)] for every file under templates/."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        undefined=StrictUndefined,  # a typo in a placeholder is an error, not an empty string
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,
    )
    ctx = dict(cfg)
    ctx["d"] = derive(cfg)
    secret = cfg["wifi"]["passphrase"]
    files = []
    for path in sorted(TEMPLATES.rglob("*")):
        rel = path.relative_to(TEMPLATES)
        # Skip folders, the folder's own description file, and hidden files (.DS_Store).
        if not path.is_file() or rel.as_posix() == "desc.md" or path.name.startswith("."):
            continue
        content = env.get_template(rel.as_posix()).render(**ctx)
        mode = 0o600 if secret in content else 0o644  # keep files that hold the passphrase private
        files.append(("/" + rel.as_posix(), mode, content.encode()))
    return files


MARKER = ".rendered-by-render.py"


def write_tree(files: List[Tuple[str, int, bytes]], out: Path) -> None:
    # Start clean so a template that was removed cannot leave a stale file behind
    # to be deployed. Only ever wipe a folder this script created itself.
    if out.exists() and any(out.iterdir()):
        if not (out / MARKER).exists():
            raise SystemExit("refusing to overwrite %s: it was not created by render.py" % out)
        shutil.rmtree(str(out))
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("safe to delete: output of scripts/render.py\n")
    for dest, mode, content in files:
        target = out / dest.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        target.chmod(mode)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default=str(ROOT / "config" / "default.json"))
    ap.add_argument("--local", default=str(ROOT / "config" / "local.json"))
    ap.add_argument("--out", default=str(ROOT / "build" / "out"))
    ap.add_argument("--check", action="store_true", help="validate only")
    args = ap.parse_args()

    try:
        cfg = load_config(Path(args.config), Path(args.local))
        validate(cfg)
    except ConfigError as exc:
        print("Config is invalid:", file=sys.stderr)
        for problem in exc.problems:
            print("  - " + problem, file=sys.stderr)
        return 2
    if args.check:
        print("Config OK.")
        return 0
    files = render_all(cfg)
    out = Path(args.out)
    write_tree(files, out)
    print("Rendered %d files into %s" % (len(files), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
