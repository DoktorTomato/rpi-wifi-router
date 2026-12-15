"""FastAPI dependency helpers for auth, CSRF protection, and manager IPC."""
from __future__ import annotations

import hmac
from typing import Optional
from urllib.parse import urlparse

from fastapi import Request

from manager.ipc.client import ManagerClient

from .auth import AuthStore, LoginRateLimiter, Session, SessionManager
from .config import WebSettings
from .errors import ApiError

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_settings(request: Request) -> WebSettings:
    return request.app.state.settings


def get_manager_client(request: Request) -> ManagerClient:
    return request.app.state.manager_client


def get_auth_store(request: Request) -> AuthStore:
    return request.app.state.auth_store


def get_session_manager(request: Request) -> SessionManager:
    return request.app.state.sessions


def get_rate_limiter(request: Request) -> LoginRateLimiter:
    return request.app.state.rate_limiter


def get_optional_session(request: Request) -> Optional[Session]:
    settings = get_settings(request)
    sessions = get_session_manager(request)
    token = request.cookies.get(settings.cookie_name)
    session = sessions.get(token)
    if session is None:
        return None
    if session.credential_fingerprint is not None:
        auth_store = get_auth_store(request)
        if not hmac.compare_digest(session.credential_fingerprint, auth_store.credential_fingerprint()):
            sessions.delete(token)
            return None
    return session


def require_auth(request: Request) -> Session:
    session = get_optional_session(request)
    if session is None:
        raise ApiError(401, "UNAUTHORIZED", "Authentication required")
    return session


def _extract_host(url_value: str) -> Optional[str]:
    parsed = urlparse(url_value)
    return parsed.netloc.lower() if parsed.netloc else None


def require_csrf(request: Request) -> None:
    """Enforce same-origin / custom-header CSRF protection on mutating requests."""
    if request.method.upper() not in UNSAFE_METHODS:
        return

    host_header = (request.headers.get("host") or "").strip().lower()
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    xhr = request.headers.get("x-requested-with")

    if origin:
        origin_host = _extract_host(origin)
        if not host_header or origin_host != host_header:
            raise ApiError(403, "CSRF_FAILED", "Cross-origin request rejected")
        return

    if referer:
        referer_host = _extract_host(referer)
        if not host_header or referer_host != host_header:
            raise ApiError(403, "CSRF_FAILED", "Cross-origin referer rejected")
        return

    if xhr and xhr.lower() == "xmlhttprequest":
        return

    raise ApiError(403, "CSRF_FAILED", "Missing CSRF header or same-origin header")
