"""Configuration read, validate, apply, confirm, rollback, and factory reset routes."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from manager.ipc.client import ManagerClient

from ..auth import AuthStore, SessionManager
from ..config import WebSettings
from ..deps import (
    get_auth_store,
    get_manager_client,
    get_session_manager,
    get_settings,
    require_auth,
    require_csrf,
)
from .auth import _clear_session_cookie

ACTOR = "webui:admin"

router = APIRouter(prefix="/api/config", tags=["config"], dependencies=[Depends(require_auth)])


class ValidateRequest(BaseModel):
    patch: Dict[str, Any]
    replace: bool = False


class ApplyRequest(BaseModel):
    patch: Dict[str, Any]
    replace: bool = False
    complete_setup: bool = False
    reason: Optional[str] = Field(default=None, max_length=200)


class ConfirmRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=128)


class ReasonRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=200)


@router.get("")
async def get_config(client: ManagerClient = Depends(get_manager_client)) -> dict:
    return await client.get_config()


@router.post("/validate", dependencies=[Depends(require_csrf)])
async def validate_config(
    body: ValidateRequest,
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.validate(body.patch, replace=body.replace)


@router.post("/apply", dependencies=[Depends(require_csrf)])
async def apply_config(
    body: ApplyRequest,
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.apply(
        body.patch,
        replace=body.replace,
        complete_setup=body.complete_setup,
        actor=ACTOR,
        reason=body.reason,
    )


@router.post("/confirm", dependencies=[Depends(require_csrf)])
async def confirm_config(
    body: ConfirmRequest,
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.confirm(body.token, actor=ACTOR)


@router.post("/rollback", dependencies=[Depends(require_csrf)])
async def rollback_config(
    body: Optional[ReasonRequest] = None,
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    reason = body.reason if body is not None else None
    return await client.rollback(actor=ACTOR, reason=reason)


@router.post("/reset", dependencies=[Depends(require_csrf)])
async def reset_config(
    response: Response,
    body: Optional[ReasonRequest] = None,
    client: ManagerClient = Depends(get_manager_client),
    auth_store: AuthStore = Depends(get_auth_store),
    sessions: SessionManager = Depends(get_session_manager),
    settings: WebSettings = Depends(get_settings),
) -> dict:
    reason = body.reason if body is not None else None
    result = await client.reset(actor=ACTOR, reason=reason)
    auth_store.reset_to_default()
    sessions.clear_all()
    _clear_session_cookie(response, settings)
    return {**result, "auth_reset": True}
