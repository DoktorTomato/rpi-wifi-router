#!/usr/bin/env python3
"""One-command local development runner (FakeAdapter manager daemon + FastAPI Web UI).

Usage:
    python scripts/dev.py
    python scripts/dev.py --port 8000 --manager-port 9999 --dfs
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local FakeAdapter Config Manager + Web UI backend")
    parser.add_argument("--host", default="127.0.0.1", help="Web UI bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Web UI HTTP port (default: 8000)")
    parser.add_argument("--manager-port", type=int, default=9999, help="Manager loopback TCP port (default: 9999)")
    parser.add_argument("--state-dir", default=str(ROOT / ".dev-state"), help="Local dev state directory")
    parser.add_argument("--dfs", action="store_true", help="Enable simulated DFS support in FakeAdapter")
    args = parser.parse_args()

    state_root = Path(args.state_dir)
    manager_state = state_root / "manager"
    web_state = state_root / "web"
    manager_state.mkdir(parents=True, exist_ok=True)
    web_state.mkdir(parents=True, exist_ok=True)

    tcp_addr = "127.0.0.1:%d" % args.manager_port
    manager_cmd = [
        sys.executable,
        "-m",
        "manager",
        "--state-dir",
        str(manager_state),
        "--tcp",
        tcp_addr,
        "serve",
        "--fake",
        "--boot",
    ]
    if args.dfs:
        manager_cmd.append("--dfs")

    web_cmd = [
        sys.executable,
        "-m",
        "webui",
        "--state-dir",
        str(web_state),
        "serve",
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--tcp",
        tcp_addr,
    ]

    print("Starting FakeAdapter manager on tcp://%s ..." % tcp_addr, flush=True)
    manager_proc = subprocess.Popen(manager_cmd, cwd=str(ROOT))
    time.sleep(0.8)
    if manager_proc.poll() is not None:
        return manager_proc.returncode or 1

    print("Starting Web UI backend on http://%s:%d ..." % (args.host, args.port), flush=True)
    print("For frontend HMR, run `cd webui/frontend && npm run dev` in another terminal.", flush=True)
    web_proc = subprocess.Popen(web_cmd, cwd=str(ROOT))

    def _shutdown(*_args):
        for proc in (web_proc, manager_proc):
            if proc.poll() is None:
                proc.terminate()

    signal.signal(signal.SIGINT, _shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _shutdown)

    try:
        while True:
            if manager_proc.poll() is not None:
                print("Manager exited with code %s" % manager_proc.returncode, file=sys.stderr)
                _shutdown()
                return manager_proc.returncode or 1
            if web_proc.poll() is not None:
                _shutdown()
                return web_proc.returncode or 0
            time.sleep(0.3)
    except KeyboardInterrupt:
        _shutdown()
        return 0
    finally:
        for proc in (web_proc, manager_proc):
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main())
