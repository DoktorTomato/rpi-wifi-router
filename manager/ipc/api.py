"""Asyncio NDJSON JSON-RPC 2.0 server over Unix domain socket (or loopback TCP)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from ..errors import ManagerError
from ..runtime.guard import ConfigManager

LOG = logging.getLogger("manager.api")

MAX_LINE_BYTES = 1024 * 1024  # 1 MiB safety limit per JSON-RPC message

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_INTERNAL_ERROR = -32603


class _InvalidParams(Exception):
    pass


def _opt_str(params: dict, key: str) -> Optional[str]:
    val = params.get(key)
    if val is None:
        return None
    if not isinstance(val, str):
        raise _InvalidParams("%s must be a string" % key)
    return val


def _opt_bool(params: dict, key: str, default: bool = False) -> bool:
    val = params.get(key, default)
    if not isinstance(val, bool):
        raise _InvalidParams("%s must be a boolean" % key)
    return val


def _opt_int(params: dict, key: str, default: int, *, minimum: int = 1, maximum: int = 1000) -> int:
    val = params.get(key, default)
    if type(val) is not int or val < minimum or val > maximum:
        raise _InvalidParams("%s must be an integer between %d and %d" % (key, minimum, maximum))
    return val


def _req_int(params: dict, key: str) -> int:
    if key not in params or type(params[key]) is not int:
        raise _InvalidParams("%s is required and must be an integer" % key)
    return params[key]


def _req_str(params: dict, key: str) -> str:
    val = params.get(key)
    if not isinstance(val, str) or not val:
        raise _InvalidParams("%s is required and must be a non-empty string" % key)
    return val


class RpcDispatcher:
    """Dispatches JSON-RPC 2.0 requests to a ConfigManager instance."""

    def __init__(self, manager: ConfigManager):
        self.manager = manager
        self._methods: Dict[str, Callable[[dict], Awaitable[Any]]] = {
            "config.get": self._config_get,
            "config.validate": self._config_validate,
            "config.apply": self._config_apply,
            "config.confirm": self._config_confirm,
            "config.rollback": self._config_rollback,
            "config.reset": self._config_reset,
            "history.list": self._history_list,
            "history.get": self._history_get,
            "history.rollback": self._history_rollback,
            "audit.list": self._audit_list,
            "status.get": self._status_get,
            "capabilities.get": self._capabilities_get,
            "wifi.scan": self._wifi_scan,
        }

    async def _config_get(self, params: dict) -> Any:
        return self.manager.get_config()

    async def _config_validate(self, params: dict) -> Any:
        if "patch" not in params:
            raise _InvalidParams("patch is required")
        return self.manager.validate_patch(params["patch"], replace=_opt_bool(params, "replace", False))

    async def _config_apply(self, params: dict) -> Any:
        if "patch" not in params:
            raise _InvalidParams("patch is required")
        return await self.manager.apply(
            params["patch"],
            replace=_opt_bool(params, "replace", False),
            complete_setup=_opt_bool(params, "complete_setup", False),
            actor=_opt_str(params, "actor"),
            reason=_opt_str(params, "reason"),
        )

    async def _config_confirm(self, params: dict) -> Any:
        return await self.manager.confirm(_req_str(params, "token"), actor=_opt_str(params, "actor"))

    async def _config_rollback(self, params: dict) -> Any:
        return await self.manager.rollback(actor=_opt_str(params, "actor"), reason=_opt_str(params, "reason"))

    async def _config_reset(self, params: dict) -> Any:
        return await self.manager.reset(actor=_opt_str(params, "actor"), reason=_opt_str(params, "reason"))

    async def _history_list(self, params: dict) -> Any:
        return self.manager.list_history(limit=_opt_int(params, "limit", 10, minimum=1, maximum=100))

    async def _history_get(self, params: dict) -> Any:
        return self.manager.get_history(_req_int(params, "id"))

    async def _history_rollback(self, params: dict) -> Any:
        return await self.manager.history_rollback(
            _req_int(params, "id"),
            actor=_opt_str(params, "actor"),
            reason=_opt_str(params, "reason"),
        )

    async def _audit_list(self, params: dict) -> Any:
        return self.manager.list_audit(limit=_opt_int(params, "limit", 50, minimum=1, maximum=500))

    async def _status_get(self, params: dict) -> Any:
        return await asyncio.to_thread(self.manager.get_status)

    async def _capabilities_get(self, params: dict) -> Any:
        return self.manager.get_capabilities(country=_opt_str(params, "country"))

    async def _wifi_scan(self, params: dict) -> Any:
        return await self.manager.scan_wifi()

    async def handle_message(self, raw: bytes) -> Optional[bytes]:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _encode_error(None, _PARSE_ERROR, "Parse error", "PARSE_ERROR")

        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
            req_id = payload.get("id") if isinstance(payload, dict) else None
            return _encode_error(req_id, _INVALID_REQUEST, "Invalid Request", "INVALID_REQUEST")

        req_id = payload.get("id")
        is_notification = "id" not in payload
        method = payload["method"]
        params = payload.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return None if is_notification else _encode_error(
                req_id, _INVALID_PARAMS, "params must be a JSON object", "INVALID_PARAMS"
            )

        handler = self._methods.get(method)
        if handler is None:
            return None if is_notification else _encode_error(
                req_id, _METHOD_NOT_FOUND, "Method not found: %s" % method, "METHOD_NOT_FOUND"
            )

        try:
            result = await handler(params)
        except _InvalidParams as exc:
            resp = _encode_error(req_id, _INVALID_PARAMS, str(exc), "INVALID_PARAMS")
        except ManagerError as exc:
            resp = _encode_rpc({"jsonrpc": "2.0", "id": req_id, "error": exc.to_rpc_error()})
        except Exception:
            LOG.exception("unhandled exception in RPC method %s", method)
            resp = _encode_error(req_id, _INTERNAL_ERROR, "Internal server error", "INTERNAL_ERROR")
        else:
            resp = _encode_rpc({"jsonrpc": "2.0", "id": req_id, "result": result})

        return None if is_notification else resp


def _encode_rpc(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _encode_error(req_id: Any, code: int, message: str, error_type: str) -> bytes:
    return _encode_rpc(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message, "data": {"error_type": error_type}},
        }
    )


def _configure_socket_permissions(path: Path, *, mode: int, group: Optional[str]) -> None:
    if os.name != "posix":
        return
    os.chmod(path, mode)
    if group:
        try:
            import grp

            gid = grp.getgrnam(group).gr_gid
            os.chown(path, -1, gid)
        except (KeyError, PermissionError, OSError) as exc:
            LOG.warning("could not set socket group %s on %s: %s", group, path, exc)


class RpcServer:
    """NDJSON JSON-RPC 2.0 server listening on a Unix socket (or loopback TCP for dev/tests)."""

    def __init__(
        self,
        manager: ConfigManager,
        *,
        socket_path: Optional[Path] = None,
        tcp: Optional[Tuple[str, int]] = None,
        socket_mode: int = 0o660,
        socket_group: Optional[str] = "router-web",
    ):
        if socket_path is None and tcp is None:
            socket_path = manager.paths.socket
        self.manager = manager
        self.dispatcher = RpcDispatcher(manager)
        self.socket_path = Path(socket_path) if socket_path is not None else None
        self.tcp = tcp
        self.socket_mode = socket_mode
        self.socket_group = socket_group
        self._server: Optional[asyncio.AbstractServer] = None
        self.bound_tcp: Optional[Tuple[str, int]] = None

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    line = await reader.readline()
                except ValueError:
                    writer.write(_encode_error(None, _INVALID_REQUEST, "Request line too large", "INVALID_REQUEST"))
                    await writer.drain()
                    break
                if not line:
                    break
                if not line.strip():
                    continue
                response = await self.dispatcher.handle_message(line)
                if response is not None:
                    writer.write(response)
                    await writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def start(self) -> None:
        if self.tcp is not None:
            host, port = self.tcp
            self._server = await asyncio.start_server(
                self._handle_client,
                host=host,
                port=port,
                limit=MAX_LINE_BYTES,
            )
            sock = self._server.sockets[0]
            self.bound_tcp = (str(sock.getsockname()[0]), int(sock.getsockname()[1]))
            LOG.info("listening on tcp://%s:%d", self.bound_tcp[0], self.bound_tcp[1])
            return

        assert self.socket_path is not None
        if not hasattr(asyncio, "start_unix_server"):
            raise RuntimeError(
                "Unix domain sockets are not supported on this platform; pass tcp=('127.0.0.1', port)"
            )
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle_client,
            path=str(self.socket_path),
            limit=MAX_LINE_BYTES,
        )
        _configure_socket_permissions(self.socket_path, mode=self.socket_mode, group=self.socket_group)
        LOG.info("listening on unix://%s", self.socket_path)

    async def serve_forever(self) -> None:
        if self._server is None:
            await self.start()
        assert self._server is not None
        async with self._server:
            await self._server.serve_forever()

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self.socket_path is not None and self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass
        await self.manager.shutdown()

    async def __aenter__(self) -> "RpcServer":
        await self.start()
        return self

    async def __aexit__(self, *args) -> None:
        await self.close()
