"""Read-only status and hardware capability routes."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from manager.ipc.client import ManagerClient

from ..deps import get_manager_client, require_auth

router = APIRouter(prefix="/api", tags=["status"], dependencies=[Depends(require_auth)])


@router.get("/status")
async def get_status(client: ManagerClient = Depends(get_manager_client)) -> dict:
    return await client.status()


@router.get("/capabilities")
async def get_capabilities(
    country: Optional[str] = Query(default=None, min_length=2, max_length=2),
    client: ManagerClient = Depends(get_manager_client),
) -> dict:
    return await client.capabilities(country=country.upper() if country else None)
