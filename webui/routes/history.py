"""Configuration history snapshots and audit log routes."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Path as PathParam, Query
from pydantic import BaseModel, Field

from manager.ipc.client import ManagerClient

from ..deps import get_manager_client, require_auth, require_csrf

ACTOR = "webui:admin"

router = APIRouter(prefix="/api", tags=["history"], dependencies=[Depends(require_auth)])


class HistoryRollbackRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=200)


@router.get("/history")
async def list_history(
    limit: int = Query(default=10, ge=1, le=100),
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.list_history(limit=limit)


@router.get("/history/{snapshot_id}")
async def get_history(
    snapshot_id: int = PathParam(..., ge=1),
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.get_history(snapshot_id)


@router.post("/history/{snapshot_id}/rollback", dependencies=[Depends(require_csrf)])
async def rollback_history(
    snapshot_id: int = PathParam(..., ge=1),
    body: Optional[HistoryRollbackRequest] = None,
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    reason = body.reason if body is not None else None
    return await client.rollback_history(snapshot_id, actor=ACTOR, reason=reason)


@router.get("/audit")
async def list_audit(
    limit: int = Query(default=50, ge=1, le=500),
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.list_audit(limit=limit)
