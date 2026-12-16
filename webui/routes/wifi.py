"""Wi-Fi scan for the station-mode network picker."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from manager.ipc.client import ManagerClient

from ..deps import get_manager_client, require_auth, require_csrf

router = APIRouter(prefix="/api/wifi", tags=["wifi"], dependencies=[Depends(require_auth)])


@router.post("/scan", dependencies=[Depends(require_csrf)])
async def scan_wifi(client: ManagerClient = Depends(get_manager_client)) -> dict:
    """POST, not GET: a scan briefly takes the radio off the access point's channel."""
    return await client.scan_wifi()
