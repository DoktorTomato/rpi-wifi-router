"""Configuration resolution for the Web UI backend."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from manager.ipc.client import ManagerClient
from manager.paths import Paths

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_POSIX_STATE_DIR = Path("/var/lib/rpi-router-web")


def parse_tcp_endpoint(text: Optional[str]) -> Optional[Tuple[str, int]]:
    """Parse a HOST:PORT string into a (host, port) tuple."""
    if not text:
        return None
    host, sep, port_str = text.rpartition(":")
    if not sep:
        raise ValueError("Invalid TCP endpoint %r: expected HOST:PORT" % text)
    return (host or "127.0.0.1", int(port_str))


def _default_state_dir() -> Path:
    if os.name == "posix":
        return DEFAULT_POSIX_STATE_DIR
    return REPO_ROOT / ".dev-state" / "web"


@dataclass(frozen=True)
class WebSettings:
    """Runtime settings for the FastAPI Web UI server."""

    host: str = "0.0.0.0"
    port: int = 80
    state_dir: Path = DEFAULT_POSIX_STATE_DIR
    manager_socket: Optional[Path] = None
    manager_tcp: Optional[Tuple[str, int]] = None
    static_dir: Path = DEFAULT_STATIC_DIR
    session_ttl_seconds: int = 86400
    cookie_name: str = "rpi_router_session"
    secure_cookie: bool = False

    @property
    def auth_file(self) -> Path:
        return self.state_dir / "auth.json"

    def build_manager_client(self) -> ManagerClient:
        if self.manager_tcp is not None:
            return ManagerClient(tcp=self.manager_tcp)
        socket_path = self.manager_socket or Paths.resolve().socket
        return ManagerClient(socket_path=socket_path)

    @classmethod
    def resolve(
        cls,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        state_dir: Optional[str | Path] = None,
        manager_socket: Optional[str | Path] = None,
        manager_tcp: Optional[str] = None,
        static_dir: Optional[str | Path] = None,
    ) -> "WebSettings":
        resolved_host = host or os.environ.get("RPI_WEB_HOST") or "0.0.0.0"
        raw_port = port if port is not None else os.environ.get("RPI_WEB_PORT")
        resolved_port = int(raw_port) if raw_port is not None else 80

        raw_state = state_dir or os.environ.get("RPI_WEB_STATE_DIR")
        resolved_state = Path(raw_state) if raw_state else _default_state_dir()

        raw_tcp = manager_tcp or os.environ.get("RPI_ROUTER_TCP")
        parsed_tcp = parse_tcp_endpoint(raw_tcp)

        raw_socket = manager_socket or os.environ.get("RPI_ROUTER_SOCKET")
        resolved_socket: Optional[Path]
        if parsed_tcp is not None:
            resolved_socket = None
        elif raw_socket:
            resolved_socket = Path(raw_socket)
        else:
            resolved_socket = Paths.resolve().socket

        raw_static = static_dir or os.environ.get("RPI_WEB_STATIC_DIR")
        resolved_static = Path(raw_static) if raw_static else DEFAULT_STATIC_DIR

        ttl = int(os.environ.get("RPI_WEB_SESSION_TTL", "86400"))
        secure = os.environ.get("RPI_WEB_SECURE_COOKIE", "").lower() in ("1", "true", "yes")

        return cls(
            host=resolved_host,
            port=resolved_port,
            state_dir=resolved_state,
            manager_socket=resolved_socket,
            manager_tcp=parsed_tcp,
            static_dir=resolved_static,
            session_ttl_seconds=ttl,
            secure_cookie=secure,
        )
