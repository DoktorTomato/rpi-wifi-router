"""Async Python client for the config manager Unix-socket JSON-RPC 2.0 API.

Designed for FastAPI backends: safe for concurrent requests (uses a fresh local
socket connection per call so `status` and `validate` never block behind an
in-flight `apply`, and daemon restarts reconnect transparently).
"""
from __future__ import annotations

import asyncio
import itertools
import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..errors import (
    ManagerConnectionError,
    ManagerError,
    ManagerTimeoutError,
    error_from_rpc,
)
from ..paths import DEFAULT_SOCKET, Paths

MAX_LINE_BYTES = 1024 * 1024
DEFAULT_REQUEST_TIMEOUT = 15.0
DEFAULT_APPLY_TIMEOUT = 120.0


class ManagerClient:
    """Async JSON-RPC 2.0 client for the router config manager daemon."""

    def __init__(
        self,
        socket_path: Optional[str | Path] = None,
        *,
        tcp: Optional[Tuple[str, int]] = None,
        connect_timeout: float = 5.0,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        apply_timeout: float = DEFAULT_APPLY_TIMEOUT,
    ):
        if socket_path is None and tcp is None:
            socket_path = Paths.resolve().socket
        self.socket_path = Path(socket_path) if socket_path is not None else DEFAULT_SOCKET
        self.tcp = tcp
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout
        self.apply_timeout = apply_timeout
        self._ids = itertools.count(1)

    async def __aenter__(self) -> "ManagerClient":
        return self

    async def __aexit__(self, *args) -> None:
        await self.close()

    async def close(self) -> None:
        return None

    async def _open(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        try:
            if self.tcp is not None:
                host, port = self.tcp
                return await asyncio.wait_for(
                    asyncio.open_connection(host, port, limit=MAX_LINE_BYTES),
                    timeout=self.connect_timeout,
                )
            if not hasattr(asyncio, "open_unix_connection"):
                raise ManagerConnectionError(
                    "Unix domain sockets are not available on this platform; use tcp=('127.0.0.1', port)"
                )
            return await asyncio.wait_for(
                asyncio.open_unix_connection(str(self.socket_path), limit=MAX_LINE_BYTES),
                timeout=self.connect_timeout,
            )
        except asyncio.TimeoutError as exc:
            raise ManagerTimeoutError("Timed out connecting to config manager") from exc
        except OSError as exc:
            raise ManagerConnectionError("Cannot connect to config manager: %s" % exc) from exc

    async def call(self, method: str, params: Optional[Dict[str, Any]] = None, *, timeout: Optional[float] = None) -> Any:
        """Invoke a raw JSON-RPC 2.0 method and return the result or raise a ManagerError."""
        req_id = next(self._ids)
        request: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            request["params"] = params

        reader, writer = await self._open()
        effective_timeout = self.request_timeout if timeout is None else timeout
        try:
            payload = (json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            writer.write(payload)
            await asyncio.wait_for(writer.drain(), timeout=effective_timeout)
            raw = await asyncio.wait_for(reader.readline(), timeout=effective_timeout)
        except asyncio.TimeoutError as exc:
            raise ManagerTimeoutError("Timed out waiting for %s response" % method) from exc
        except OSError as exc:
            raise ManagerConnectionError("IPC connection lost during %s: %s" % (method, exc)) from exc
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

        if not raw:
            raise ManagerConnectionError("Config manager closed the connection without a response")
        try:
            reply = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ManagerError("Invalid JSON response from config manager") from exc

        if "error" in reply and reply["error"] is not None:
            raise error_from_rpc(reply["error"])
        return reply.get("result")

    # --- Typed high-level methods ---

    async def get_config(self) -> Dict[str, Any]:
        return await self.call("config.get")

    async def validate(self, patch: Any, *, replace: bool = False) -> Dict[str, Any]:
        return await self.call("config.validate", {"patch": patch, "replace": replace})

    async def apply(
        self,
        patch: Any,
        *,
        replace: bool = False,
        complete_setup: bool = False,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "patch": patch,
            "replace": replace,
            "complete_setup": complete_setup,
        }
        if actor is not None:
            params["actor"] = actor
        if reason is not None:
            params["reason"] = reason
        return await self.call("config.apply", params, timeout=timeout or self.apply_timeout)

    async def confirm(self, token: str, *, actor: Optional[str] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"token": token}
        if actor is not None:
            params["actor"] = actor
        return await self.call("config.confirm", params)

    async def rollback(
        self,
        *,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        if actor is not None:
            params["actor"] = actor
        if reason is not None:
            params["reason"] = reason
        return await self.call("config.rollback", params, timeout=timeout or self.apply_timeout)

    async def reset(
        self,
        *,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        if actor is not None:
            params["actor"] = actor
        if reason is not None:
            params["reason"] = reason
        return await self.call("config.reset", params, timeout=timeout or self.apply_timeout)

    async def list_history(self, *, limit: int = 10) -> Dict[str, Any]:
        return await self.call("history.list", {"limit": limit})

    async def get_history(self, snapshot_id: int) -> Dict[str, Any]:
        return await self.call("history.get", {"id": snapshot_id})

    async def rollback_history(
        self,
        snapshot_id: int,
        *,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"id": snapshot_id}
        if actor is not None:
            params["actor"] = actor
        if reason is not None:
            params["reason"] = reason
        return await self.call("history.rollback", params, timeout=timeout or self.apply_timeout)

    async def list_audit(self, *, limit: int = 50) -> Dict[str, Any]:
        return await self.call("audit.list", {"limit": limit})

    async def status(self) -> Dict[str, Any]:
        return await self.call("status.get")

    async def scan_wifi(self) -> Dict[str, Any]:
        return await self.call("wifi.scan", timeout=30.0)

    async def capabilities(self, *, country: Optional[str] = None) -> Dict[str, Any]:
        params = {"country": country} if country is not None else {}
        return await self.call("capabilities.get", params)
