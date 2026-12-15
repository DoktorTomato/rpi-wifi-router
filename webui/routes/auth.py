"""Authentication and session routes (/api/auth/*)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ..auth import AuthStore, LoginRateLimiter, Session, SessionManager
from ..config import WebSettings
from ..deps import (
    get_auth_store,
    get_optional_session,
    get_rate_limiter,
    get_session_manager,
    get_settings,
    require_auth,
    require_csrf,
)
from ..errors import ApiError

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=1, max_length=256)


def _set_session_cookie(response: Response, settings: WebSettings, token: str) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookie,
        path="/",
    )


def _clear_session_cookie(response: Response, settings: WebSettings) -> None:
    response.delete_cookie(
        key=settings.cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookie,
    )


@router.get("/me")
async def auth_me(
    request: Request,
    auth_store: AuthStore = Depends(get_auth_store),
) -> dict:
    session = get_optional_session(request)
    return {
        "authenticated": session is not None,
        "username": session.username if session is not None else None,
        "password_is_default": auth_store.is_default_password(),
    }


@router.post("/login", dependencies=[Depends(require_csrf)])
async def auth_login(
    body: LoginRequest,
    request: Request,
    response: Response,
    auth_store: AuthStore = Depends(get_auth_store),
    sessions: SessionManager = Depends(get_session_manager),
    rate_limiter: LoginRateLimiter = Depends(get_rate_limiter),
    settings: WebSettings = Depends(get_settings),
) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    wait_seconds = rate_limiter.retry_after(client_ip)
    if wait_seconds > 0:
        raise ApiError(
            429,
            "RATE_LIMITED",
            "Too many failed login attempts. Try again in %d seconds." % int(round(wait_seconds)),
            extra={"retry_after": int(round(wait_seconds))},
        )

    if not auth_store.verify(body.password):
        rate_limiter.record_failure(client_ip)
        raise ApiError(401, "INVALID_CREDENTIALS", "Invalid admin password")

    rate_limiter.record_success(client_ip)
    old_token = request.cookies.get(settings.cookie_name)
    if old_token:
        sessions.delete(old_token)

    session = sessions.create("admin", credential_fingerprint=auth_store.credential_fingerprint())
    _set_session_cookie(response, settings, session.token)
    return {
        "authenticated": True,
        "username": session.username,
        "password_is_default": auth_store.is_default_password(),
    }


@router.post("/logout", dependencies=[Depends(require_csrf)])
async def auth_logout(
    request: Request,
    response: Response,
    sessions: SessionManager = Depends(get_session_manager),
    settings: WebSettings = Depends(get_settings),
) -> dict:
    token = request.cookies.get(settings.cookie_name)
    sessions.delete(token)
    _clear_session_cookie(response, settings)
    return {"ok": True}


@router.post("/password", dependencies=[Depends(require_csrf)])
async def auth_change_password(
    body: ChangePasswordRequest,
    response: Response,
    _session: Session = Depends(require_auth),
    auth_store: AuthStore = Depends(get_auth_store),
    sessions: SessionManager = Depends(get_session_manager),
    settings: WebSettings = Depends(get_settings),
) -> dict:
    if not auth_store.verify(body.current_password):
        raise ApiError(400, "INVALID_CURRENT_PASSWORD", "Current password is incorrect")
    try:
        auth_store.set_password(body.new_password)
    except ValueError as exc:
        raise ApiError(422, "INVALID_PASSWORD", str(exc)) from exc

    sessions.clear_all()
    fresh = sessions.create("admin", credential_fingerprint=auth_store.credential_fingerprint())
    _set_session_cookie(response, settings, fresh.token)
    return {"ok": True, "password_is_default": False}
