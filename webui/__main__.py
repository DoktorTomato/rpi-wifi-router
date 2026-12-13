"""CLI entry point for running the Web UI server or resetting its admin password."""
from __future__ import annotations

import argparse
import sys
from typing import Optional, Sequence

import uvicorn

from .app import create_app
from .auth import AuthStore
from .config import WebSettings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m webui", description="Raspberry Pi Wi-Fi Router Web UI")
    parser.add_argument("--state-dir", help="Directory storing auth.json (default: /var/lib/rpi-router-web)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Run the FastAPI Web UI server")
    serve.add_argument("--host", help="Bind address (default: 0.0.0.0)")
    serve.add_argument("--port", type=int, help="TCP port (default: 80)")
    serve.add_argument("--socket", help="Path to Config Manager Unix domain socket")
    serve.add_argument("--tcp", help="Connect to Config Manager over TCP HOST:PORT (dev/Windows)")
    serve.add_argument("--static-dir", help="Path to built frontend static directory")
    serve.add_argument("--log-level", default="info", help="Uvicorn log level")

    sub.add_parser("reset-password", help="Reset Web UI admin password back to default ('admin')")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "reset-password":
        settings = WebSettings.resolve(state_dir=args.state_dir)
        store = AuthStore(settings.auth_file)
        store.reset_to_default()
        print("Web UI admin password reset to default ('admin') in %s" % settings.auth_file)
        return 0

    if args.command == "serve":
        settings = WebSettings.resolve(
            host=args.host,
            port=args.port,
            state_dir=args.state_dir,
            manager_socket=args.socket,
            manager_tcp=args.tcp,
            static_dir=args.static_dir,
        )
        app = create_app(settings=settings)
        uvicorn.run(app, host=settings.host, port=settings.port, log_level=args.log_level)
        return 0

    parser.error("Unknown command: %s" % args.command)
    return 2


if __name__ == "__main__":
    sys.exit(main())
