from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return "%s: %s" % (self.path or "(root)", self.message)

    def to_dict(self) -> Dict[str, str]:
        return {"path": self.path, "message": self.message}


class ConfigError(Exception):
    def __init__(self, problems: List[Problem]):
        super().__init__("\n".join(str(p) for p in problems))
        self.problems = problems


class ManagerError(Exception):
    """Base error mapped cleanly across the JSON-RPC boundary."""

    error_type: str = "INTERNAL_ERROR"
    code: int = -32603

    def __init__(
        self,
        message: str,
        *,
        error_type: Optional[str] = None,
        code: Optional[int] = None,
        data: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        if error_type is not None:
            self.error_type = error_type
        if code is not None:
            self.code = code
        self.data: Dict[str, Any] = dict(data or {})

    def to_rpc_error(self) -> Dict[str, Any]:
        payload = {"error_type": self.error_type, **self.data}
        return {"code": self.code, "message": str(self), "data": payload}


class ValidationError(ManagerError):
    error_type = "VALIDATION_ERROR"
    code = -32001

    def __init__(self, problems: List[Problem], message: str = "Configuration validation failed"):
        self.problems = list(problems)
        super().__init__(message, data={"problems": [p.to_dict() for p in self.problems]})


class BusyError(ManagerError):
    error_type = "BUSY"
    code = -32002

    def __init__(self, message: str = "Another configuration operation is currently in progress"):
        super().__init__(message)


class PendingConfirmError(ManagerError):
    error_type = "PENDING_CONFIRM"
    code = -32003

    def __init__(self, message: str = "A risky change is pending confirmation; confirm or rollback first"):
        super().__init__(message)


class NoPendingConfirmError(ManagerError):
    error_type = "NO_PENDING_CONFIRM"
    code = -32004

    def __init__(self, message: str = "No configuration change is pending confirmation"):
        super().__init__(message)


class InvalidTokenError(ManagerError):
    error_type = "INVALID_TOKEN"
    code = -32005

    def __init__(self, message: str = "Confirmation token does not match the pending change"):
        super().__init__(message)


class NotFoundError(ManagerError):
    error_type = "NOT_FOUND"
    code = -32006

    def __init__(self, message: str = "Requested resource was not found"):
        super().__init__(message)


class ApplyError(ManagerError):
    error_type = "APPLY_FAILED"
    code = -32007

    def __init__(self, message: str, *, stage: str, rolled_back: bool = False):
        self.stage = stage
        self.rolled_back = rolled_back
        super().__init__(message, data={"stage": stage, "rolled_back": rolled_back})


class ManagerConnectionError(ManagerError):
    error_type = "CONNECTION_ERROR"
    code = -32010


class ManagerTimeoutError(ManagerError):
    error_type = "TIMEOUT"
    code = -32011


def error_from_rpc(err: Dict[str, Any]) -> ManagerError:
    """Reconstruct a typed ManagerError from a JSON-RPC error object."""
    code = int(err.get("code", -32603))
    message = str(err.get("message", "Unknown RPC error"))
    data = dict(err.get("data") or {})
    error_type = str(data.pop("error_type", "RPC_ERROR"))

    if error_type == "VALIDATION_ERROR":
        raw_problems = data.get("problems") or []
        problems = [Problem(str(p.get("path", "")), str(p.get("message", ""))) for p in raw_problems]
        return ValidationError(problems, message)
    if error_type == "BUSY":
        return BusyError(message)
    if error_type == "PENDING_CONFIRM":
        return PendingConfirmError(message)
    if error_type == "NO_PENDING_CONFIRM":
        return NoPendingConfirmError(message)
    if error_type == "INVALID_TOKEN":
        return InvalidTokenError(message)
    if error_type == "NOT_FOUND":
        return NotFoundError(message)
    if error_type == "APPLY_FAILED":
        return ApplyError(
            message,
            stage=str(data.get("stage", "unknown")),
            rolled_back=bool(data.get("rolled_back", False)),
        )
    return ManagerError(message, error_type=error_type, code=code, data=data)
