"""Filesystem paths for the config manager daemon and client."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

LOG = logging.getLogger("manager.paths")

DEFAULT_SOCKET = Path("/run/rpi-router/manager.sock")
DEFAULT_DB = Path("/var/lib/rpi-router/state.db")
DEFAULT_RESET_FLAG = Path("/boot/firmware/factory-reset")
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "default.json"
DEFAULT_WEB_AUTH_FILE = Path("/var/lib/rpi-router-web/auth.json")


def reset_web_auth_file(auth_file: Optional[Path]) -> bool:
    """Remove the Web UI auth store so the admin password resets to default on next access."""
    if auth_file is None:
        return False
    try:
        auth_file.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        LOG.warning("could not remove web auth file %s: %s", auth_file, exc)
        return False


@dataclass(frozen=True)
class Paths:
    socket: Path = DEFAULT_SOCKET
    db: Path = DEFAULT_DB
    reset_flag: Path = DEFAULT_RESET_FLAG
    default_config: Path = DEFAULT_CONFIG_PATH
    web_auth_file: Path = DEFAULT_WEB_AUTH_FILE

    @classmethod
    def resolve(
        cls,
        *,
        state_dir: Optional[str | Path] = None,
        socket: Optional[str | Path] = None,
        db: Optional[str | Path] = None,
        reset_flag: Optional[str | Path] = None,
        default_config: Optional[str | Path] = None,
        web_auth_file: Optional[str | Path] = None,
    ) -> "Paths":
        env_state = state_dir or os.environ.get("RPI_ROUTER_STATE_DIR")
        base = Path(env_state) if env_state else None

        env_socket = socket or os.environ.get("RPI_ROUTER_SOCKET")
        env_db = db or os.environ.get("RPI_ROUTER_DB")
        env_reset = reset_flag or os.environ.get("RPI_ROUTER_RESET_FLAG")
        env_default = default_config or os.environ.get("RPI_ROUTER_DEFAULT_CONFIG")
        env_web_auth = web_auth_file or os.environ.get("RPI_ROUTER_WEB_AUTH_FILE")
        env_web_state = os.environ.get("RPI_WEB_STATE_DIR")

        if env_web_auth:
            resolved_web_auth = Path(env_web_auth)
        elif env_web_state:
            resolved_web_auth = Path(env_web_state) / "auth.json"
        elif base is not None:
            resolved_web_auth = base / "auth.json"
        else:
            resolved_web_auth = DEFAULT_WEB_AUTH_FILE

        return cls(
            socket=Path(env_socket) if env_socket else (base / "manager.sock" if base else DEFAULT_SOCKET),
            db=Path(env_db) if env_db else (base / "state.db" if base else DEFAULT_DB),
            reset_flag=Path(env_reset) if env_reset else DEFAULT_RESET_FLAG,
            default_config=Path(env_default) if env_default else DEFAULT_CONFIG_PATH,
            web_auth_file=resolved_web_auth,
        )
