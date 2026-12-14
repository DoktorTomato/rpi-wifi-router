"""FastAPI application factory for the Raspberry Pi Wi-Fi Router Web UI."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from manager.ipc.client import ManagerClient

from .auth import AuthStore, LoginRateLimiter, SessionManager
from .config import WebSettings
from .errors import register_exception_handlers
from .routes import auth_router, config_router, history_router, status_router, wifi_router

_UNBUILT_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>RPi Router Web UI</title></head>
<body style="font-family:system-ui,sans-serif;max-width:42rem;margin:3rem auto;padding:0 1rem;color:#0f172a">
  <h1>Frontend bundle not built</h1>
  <p>The FastAPI backend is running, but <code>webui/static/index.html</code> has not been built yet.</p>
  <pre style="background:#f1f5f9;padding:1rem;border-radius:0.5rem">cd webui/frontend &amp;&amp; npm install &amp;&amp; npm run build</pre>
</body>
</html>
"""


def _safe_static_file(static_dir: Path, rel_path: str) -> Optional[Path]:
    if not rel_path:
        return None
    try:
        base = static_dir.resolve()
        candidate = (base / rel_path).resolve()
        candidate.relative_to(base)
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_file() else None


def create_app(
    *,
    settings: Optional[WebSettings] = None,
    manager_client: Optional[ManagerClient] = None,
    auth_store: Optional[AuthStore] = None,
    sessions: Optional[SessionManager] = None,
    rate_limiter: Optional[LoginRateLimiter] = None,
) -> FastAPI:
    """Create and wire the FastAPI Web UI application."""
    cfg = settings or WebSettings.resolve()
    client = manager_client or cfg.build_manager_client()
    store = auth_store or AuthStore(cfg.auth_file)
    store.ensure_initialized()
    session_mgr = sessions or SessionManager(ttl_seconds=cfg.session_ttl_seconds)
    limiter = rate_limiter or LoginRateLimiter()

    app = FastAPI(
        title="RPi Wi-Fi Router Web UI",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = cfg
    app.state.manager_client = client
    app.state.auth_store = store
    app.state.sessions = session_mgr
    app.state.rate_limiter = limiter

    register_exception_handlers(app)

    app.include_router(auth_router)
    app.include_router(status_router)
    app.include_router(config_router)
    app.include_router(history_router)
    app.include_router(wifi_router)

    static_dir = Path(cfg.static_dir)
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(
                status_code=404,
                content={"error_type": "NOT_FOUND", "message": "API endpoint not found"},
            )
        static_file = _safe_static_file(static_dir, full_path)
        if static_file is not None:
            return FileResponse(static_file)
        index_html = static_dir / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        return HTMLResponse(content=_UNBUILT_HTML, status_code=503)

    return app
