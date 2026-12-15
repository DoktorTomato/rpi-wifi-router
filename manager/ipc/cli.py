"""CLI entry point for the config manager daemon and local administration."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from pathlib import Path
from typing import Optional, Sequence, Tuple

from ..adapters import FakeAdapter, LinuxAdapter
from ..core.channels import Capabilities
from ..core.document import load_json
from ..core.validate import prepare
from ..errors import ConfigError, ManagerError
from ..paths import Paths
from ..runtime.boot import boot_recover
from ..runtime.guard import ConfigManager
from ..storage.store import ConfigStore
from .api import RpcServer
from .client import ManagerClient


def _parse_tcp(text: Optional[str]) -> Optional[Tuple[str, int]]:
    if not text:
        return None
    host, sep, port_str = text.rpartition(":")
    if not sep:
        raise SystemExit("invalid --tcp value %r: expected HOST:PORT" % text)
    return (host or "127.0.0.1", int(port_str))


def _load_json_arg(value: str):
    path = Path(value)
    if path.exists():
        return load_json(path)
    try:
        return json.loads(value)
    except ValueError as exc:
        raise SystemExit("invalid JSON or missing file %r: %s" % (value, exc))


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _build_adapter(args: argparse.Namespace):
    caps = Capabilities(ap=True, dfs=bool(getattr(args, "dfs", False)))
    if getattr(args, "fake", False):
        return FakeAdapter(capabilities=caps)
    return LinuxAdapter(capabilities=caps)


def _cmd_validate_local(args: argparse.Namespace, paths: Paths) -> int:
    target = Path(args.file) if args.file else paths.default_config
    try:
        doc = load_json(target)
        prepare(doc, Capabilities(ap=True, dfs=bool(args.dfs)))
    except ConfigError as exc:
        print("Config is invalid:", file=sys.stderr)
        for problem in exc.problems:
            print("  - %s" % problem, file=sys.stderr)
        return 2
    print("Config OK.")
    return 0


def _cmd_boot(args: argparse.Namespace, paths: Paths) -> int:
    adapter = _build_adapter(args)
    with ConfigStore(paths.db) as store:
        result = boot_recover(store, adapter, paths=paths)
    _print_json(result)
    return 0


async def _cmd_serve(args: argparse.Namespace, paths: Paths) -> int:
    adapter = _build_adapter(args)
    tcp = _parse_tcp(args.tcp)
    with ConfigStore(paths.db) as store:
        if args.boot:
            boot_result = boot_recover(store, adapter, paths=paths)
            logging.getLogger("manager.cli").info("boot recovery finished: %s", boot_result)
        manager = ConfigManager(store, adapter, paths=paths)
        server = RpcServer(
            manager,
            socket_path=None if tcp else paths.socket,
            tcp=tcp,
            socket_group=args.socket_group or None,
        )
        await server.start()
        manager.start_uplink_watchdog()
        manager.start_segment_watcher()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
            if sig is not None:
                try:
                    loop.add_signal_handler(sig, stop.set)
                except NotImplementedError:
                    pass
        try:
            await stop.wait()
        except KeyboardInterrupt:
            pass
        finally:
            await server.close()
    return 0


async def _cmd_rpc(args: argparse.Namespace, paths: Paths) -> int:
    tcp = _parse_tcp(args.tcp)
    client = ManagerClient(None if tcp else paths.socket, tcp=tcp)
    cmd = args.command
    if cmd == "status":
        result = await client.status()
    elif cmd == "capabilities":
        result = await client.capabilities(country=args.country)
    elif cmd == "config":
        result = await client.get_config()
    elif cmd == "validate":
        payload = _load_json_arg(args.file)
        result = await client.validate(payload, replace=args.replace)
    elif cmd == "apply":
        payload = _load_json_arg(args.patch)
        result = await client.apply(
            payload,
            replace=args.replace,
            complete_setup=args.complete_setup,
            actor=args.actor,
            reason=args.reason,
        )
    elif cmd == "confirm":
        result = await client.confirm(args.token, actor=args.actor)
    elif cmd == "rollback":
        result = await client.rollback(actor=args.actor, reason=args.reason)
    elif cmd == "reset":
        result = await client.reset(actor=args.actor, reason=args.reason)
    elif cmd == "history":
        result = await client.list_history(limit=args.limit)
    elif cmd == "history-rollback":
        result = await client.rollback_history(args.snapshot_id, actor=args.actor, reason=args.reason)
    elif cmd == "audit":
        result = await client.list_audit(limit=args.limit)
    else:
        raise SystemExit("unknown command: %s" % cmd)
    _print_json(result)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m manager", description="Raspberry Pi Wi-Fi router config manager")
    parser.add_argument("--state-dir", help="Store both state.db and manager.sock in this directory")
    parser.add_argument("--socket", help="Path to Unix domain socket")
    parser.add_argument("--db", help="Path to SQLite state database")
    parser.add_argument("--reset-flag", help="Path to boot partition factory-reset flag file")
    parser.add_argument("--default-config", help="Path to default.json")
    parser.add_argument("--web-auth-file", help="Path to Web UI auth.json reset during factory reset")
    parser.add_argument("--tcp", help="Use TCP HOST:PORT instead of a Unix domain socket (dev/Windows)")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")

    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Run the config manager daemon")
    serve.add_argument("--boot", action="store_true", help="Run boot recovery before serving")
    serve.add_argument("--fake", action="store_true", help="Use FakeAdapter instead of real Linux OS commands")
    serve.add_argument("--dfs", action="store_true", help="Enable DFS Wi-Fi channels")
    serve.add_argument("--socket-group", default="router-web", help="Unix socket group (default: router-web)")

    boot = sub.add_parser("boot", help="Run boot recovery and apply saved config once")
    boot.add_argument("--fake", action="store_true", help="Use FakeAdapter")
    boot.add_argument("--dfs", action="store_true", help="Enable DFS Wi-Fi channels")

    val = sub.add_parser("validate", help="Validate a config file locally or a patch via the daemon")
    val.add_argument("file", nargs="?", help="JSON file or inline JSON")
    val.add_argument("--via-daemon", action="store_true", help="Validate as a patch against the running daemon")
    val.add_argument("--replace", action="store_true", help="Validate as a full document replacement")
    val.add_argument("--dfs", action="store_true", help="Allow DFS channels during local validation")

    sub.add_parser("status", help="Show live network and manager status")
    sub.add_parser("config", help="Show current masked configuration")

    caps = sub.add_parser("capabilities", help="Show hardware and regulatory capabilities")
    caps.add_argument("--country", help="Override country code (e.g. UA)")

    ap = sub.add_parser("apply", help="Apply a JSON merge patch (file path or inline JSON)")
    ap.add_argument("patch", help="Path to JSON patch file or inline JSON string")
    ap.add_argument("--replace", action="store_true", help="Treat input as a full config document")
    ap.add_argument("--complete-setup", action="store_true", help="Mark Quick Setup Wizard completed")
    ap.add_argument("--actor", default="cli", help="Actor recorded in audit log")
    ap.add_argument("--reason", help="Optional reason recorded in audit log")

    cf = sub.add_parser("confirm", help="Confirm a pending risky change")
    cf.add_argument("token", help="Confirmation token from apply/status")
    cf.add_argument("--actor", default="cli")

    rb = sub.add_parser("rollback", help="Immediately roll back a pending change")
    rb.add_argument("--actor", default="cli")
    rb.add_argument("--reason")

    rst = sub.add_parser("reset", help="Factory reset to config/default.json")
    rst.add_argument("--actor", default="cli")
    rst.add_argument("--reason")

    hist = sub.add_parser("history", help="List saved configuration snapshots")
    hist.add_argument("--limit", type=int, default=10)

    hrb = sub.add_parser("history-rollback", help="Roll back to a specific snapshot ID")
    hrb.add_argument("snapshot_id", type=int)
    hrb.add_argument("--actor", default="cli")
    hrb.add_argument("--reason")

    aud = sub.add_parser("audit", help="List recent audit log entries")
    aud.add_argument("--limit", type=int, default=50)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s %(message)s",
    )
    paths = Paths.resolve(
        state_dir=args.state_dir,
        socket=args.socket,
        db=args.db,
        reset_flag=args.reset_flag,
        default_config=args.default_config,
        web_auth_file=args.web_auth_file,
    )

    try:
        if args.command == "validate" and not args.via_daemon:
            return _cmd_validate_local(args, paths)
        if args.command == "boot":
            return _cmd_boot(args, paths)
        if args.command == "serve":
            return asyncio.run(_cmd_serve(args, paths))
        return asyncio.run(_cmd_rpc(args, paths))
    except ManagerError as exc:
        print(json.dumps(exc.to_rpc_error(), indent=2, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
