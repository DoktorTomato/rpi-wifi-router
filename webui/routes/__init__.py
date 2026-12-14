"""API route modules for the Web UI backend."""
from __future__ import annotations

from .auth import router as auth_router
from .config import router as config_router
from .history import router as history_router
from .status import router as status_router
from .wifi import router as wifi_router

__all__ = ["auth_router", "config_router", "history_router", "status_router", "wifi_router"]
