"""HTTP error envelopes and ManagerError-to-FastAPI exception handlers."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from manager.errors import (
    ApplyError,
    BusyError,
    InvalidTokenError,
    ManagerConnectionError,
    ManagerError,
    ManagerTimeoutError,
    NoPendingConfirmError,
    NotFoundError,
    PendingConfirmError,
    ValidationError,
)

from .auth import AuthStoreError


class ApiError(Exception):
    """Structured HTTP error raised by Web UI routes and dependencies."""

    def __init__(
        self,
        status_code: int,
        error_type: str,
        message: str,
        *,
        extra: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type
        self.message = message
        self.extra = extra or {}

    def to_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "error_type": self.error_type,
            "message": self.message,
        }
        payload.update(self.extra)
        return payload


def map_manager_error(exc: ManagerError) -> tuple[int, Dict[str, Any]]:
    """Convert a Config Manager client error to an HTTP status and JSON body."""
    if isinstance(exc, ValidationError):
        return 422, {
            "error_type": exc.error_type,
            "message": str(exc),
            "problems": [p.to_dict() for p in exc.problems],
        }
    if isinstance(exc, (BusyError, PendingConfirmError, NoPendingConfirmError)):
        return 409, {"error_type": exc.error_type, "message": str(exc)}
    if isinstance(exc, InvalidTokenError):
        return 400, {"error_type": exc.error_type, "message": str(exc)}
    if isinstance(exc, NotFoundError):
        return 404, {"error_type": exc.error_type, "message": str(exc)}
    if isinstance(exc, ApplyError):
        return 502, {
            "error_type": exc.error_type,
            "message": str(exc),
            "stage": exc.stage,
            "rolled_back": exc.rolled_back,
        }
    if isinstance(exc, (ManagerConnectionError, ManagerTimeoutError)):
        return 503, {"error_type": "MANAGER_UNAVAILABLE", "message": str(exc)}
    return 500, {"error_type": exc.error_type, "message": str(exc)}


def register_exception_handlers(app: FastAPI) -> None:
    """Attach structured JSON error handlers to a FastAPI application."""

    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(ManagerError)
    async def _handle_manager_error(_request: Request, exc: ManagerError) -> JSONResponse:
        status_code, content = map_manager_error(exc)
        return JSONResponse(status_code=status_code, content=content)

    @app.exception_handler(AuthStoreError)
    async def _handle_auth_store_error(_request: Request, exc: AuthStoreError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error_type": "AUTH_STORE_ERROR",
                "message": (
                    "Authentication store is corrupted or unreadable. "
                    "Use factory reset or CLI reset-password to recover."
                ),
            },
        )
