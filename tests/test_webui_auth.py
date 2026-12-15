"""Unit and HTTP tests for Web UI authentication, sessions, CSRF, and rate limiting."""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from manager.ipc.client import ManagerClient
from webui.__main__ import main as webui_main
from webui.app import create_app
from webui.auth import DEFAULT_ADMIN_PASSWORD, AuthStore, AuthStoreError, LoginRateLimiter, SessionManager
from webui.config import WebSettings

CSRF_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


def _make_app(tmp_path: Path, *, rate_limiter: LoginRateLimiter | None = None, sessions: SessionManager | None = None):
    settings = WebSettings(
        host="127.0.0.1",
        port=8000,
        state_dir=tmp_path / "web",
        manager_tcp=("127.0.0.1", 1),
        static_dir=tmp_path / "static",
    )
    return create_app(
        settings=settings,
        manager_client=ManagerClient(tcp=("127.0.0.1", 1), connect_timeout=0.2),
        auth_store=AuthStore(settings.auth_file),
        sessions=sessions or SessionManager(ttl_seconds=60),
        rate_limiter=rate_limiter or LoginRateLimiter(max_attempts=3, window_seconds=30.0),
    )


def test_auth_store_lifecycle(tmp_path: Path):
    store = AuthStore(tmp_path / "auth.json")
    assert store.is_default_password() is True
    assert store.verify(DEFAULT_ADMIN_PASSWORD) is True
    assert store.verify("wrong") is False

    with pytest.raises(ValueError):
        store.set_password("short")
    with pytest.raises(ValueError):
        store.set_password("admin")

    store.set_password("SuperSecret123!")
    assert store.is_default_password() is False
    assert store.verify(DEFAULT_ADMIN_PASSWORD) is False
    assert store.verify("SuperSecret123!") is True

    # Reload from disk
    reloaded = AuthStore(tmp_path / "auth.json")
    assert reloaded.is_default_password() is False
    assert reloaded.verify("SuperSecret123!") is True

    reloaded.reset_to_default()
    assert reloaded.is_default_password() is True
    assert reloaded.verify(DEFAULT_ADMIN_PASSWORD) is True


def test_session_manager_sliding_expiry():
    now = [100.0]
    mgr = SessionManager(ttl_seconds=10, clock=lambda: now[0])
    sess = mgr.create("admin")
    assert mgr.get(sess.token) is not None

    now[0] = 108.0
    assert mgr.get(sess.token) is not None  # sliding refresh -> expires at 118

    now[0] = 115.0
    assert mgr.get(sess.token) is not None

    now[0] = 130.0
    assert mgr.get(sess.token) is None


def test_auth_http_login_password_rotation_and_logout(tmp_path: Path):
    app = _make_app(tmp_path)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://router.local") as client:
            # Unauthenticated check
            me = await client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json() == {"authenticated": False, "username": None, "password_is_default": True}

            # CSRF required on login
            no_csrf = await client.post("/api/auth/login", json={"password": "admin"})
            assert no_csrf.status_code == 403
            assert no_csrf.json()["error_type"] == "CSRF_FAILED"

            # Cross-origin rejected even with XHR header
            bad_origin = await client.post(
                "/api/auth/login",
                json={"password": "admin"},
                headers={"Origin": "http://evil.example", "X-Requested-With": "XMLHttpRequest"},
            )
            assert bad_origin.status_code == 403

            # Same-origin Origin header accepted
            login = await client.post(
                "/api/auth/login",
                json={"password": "admin"},
                headers={"Origin": "http://router.local"},
            )
            assert login.status_code == 200
            assert login.json() == {"authenticated": True, "username": "admin", "password_is_default": True}
            old_cookie = client.cookies.get("rpi_router_session")
            assert old_cookie

            # Authenticated /me
            me2 = await client.get("/api/auth/me")
            assert me2.json()["authenticated"] is True

            # Change password fails on wrong current password
            bad_pw = await client.post(
                "/api/auth/password",
                json={"current_password": "wrong", "new_password": "NewPassword123"},
                headers=CSRF_HEADERS,
            )
            assert bad_pw.status_code == 400
            assert bad_pw.json()["error_type"] == "INVALID_CURRENT_PASSWORD"

            # Change password fails on too short password
            short_pw = await client.post(
                "/api/auth/password",
                json={"current_password": "admin", "new_password": "123"},
                headers=CSRF_HEADERS,
            )
            assert short_pw.status_code == 422
            assert short_pw.json()["error_type"] == "INVALID_PASSWORD"

            # Change password succeeds and rotates session cookie
            ok_pw = await client.post(
                "/api/auth/password",
                json={"current_password": "admin", "new_password": "NewPassword123"},
                headers=CSRF_HEADERS,
            )
            assert ok_pw.status_code == 200
            assert ok_pw.json() == {"ok": True, "password_is_default": False}
            new_cookie = client.cookies.get("rpi_router_session")
            assert new_cookie and new_cookie != old_cookie

            # Logout clears session
            out = await client.post("/api/auth/logout", headers=CSRF_HEADERS)
            assert out.status_code == 200
            me3 = await client.get("/api/auth/me")
            assert me3.json()["authenticated"] is False

    asyncio.run(scenario())


def test_login_rate_limiting(tmp_path: Path):
    now = [0.0]
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=30.0, clock=lambda: now[0])
    app = _make_app(tmp_path, rate_limiter=limiter)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://router.local") as client:
            for _ in range(2):
                r = await client.post("/api/auth/login", json={"password": "nope"}, headers=CSRF_HEADERS)
                assert r.status_code == 401
            blocked = await client.post("/api/auth/login", json={"password": "admin"}, headers=CSRF_HEADERS)
            assert blocked.status_code == 429
            assert blocked.json()["error_type"] == "RATE_LIMITED"

            now[0] = 35.0
            ok = await client.post("/api/auth/login", json={"password": "admin"}, headers=CSRF_HEADERS)
            assert ok.status_code == 200

    asyncio.run(scenario())


def test_cli_reset_password(tmp_path: Path):
    state_dir = tmp_path / "web"
    store = AuthStore(state_dir / "auth.json")
    store.set_password("CustomPass999")
    assert store.is_default_password() is False

    rc = webui_main(["--state-dir", str(state_dir), "reset-password"])
    assert rc == 0
    assert AuthStore(state_dir / "auth.json").is_default_password() is True


@pytest.mark.parametrize("corrupt_payload", [
    "{not valid json",
    "",
    "[]",
    "{}",
    '{"salt": "not-hex", "hash": "1234"}',
    '{"salt": "", "hash": ""}',
])
def test_damaged_auth_json_fails_closed_without_resetting_to_admin(tmp_path: Path, corrupt_payload: str):
    app = _make_app(tmp_path)
    auth_file = app.state.settings.auth_file
    app.state.auth_store.set_password("StrongPassword99")

    # Corrupt auth.json on disk
    auth_file.write_text(corrupt_payload, encoding="utf-8")

    # Store methods must fail closed and NEVER overwrite auth.json with "admin"
    with pytest.raises(AuthStoreError):
        app.state.auth_store.verify("admin")
    with pytest.raises(AuthStoreError):
        app.state.auth_store.is_default_password()
    assert auth_file.read_text(encoding="utf-8") == corrupt_payload

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://router.local") as client:
            resp = await client.post("/api/auth/login", json={"password": "admin"}, headers=CSRF_HEADERS)
            assert resp.status_code == 503
            assert resp.json()["error_type"] == "AUTH_STORE_ERROR"

    asyncio.run(scenario())
    assert auth_file.read_text(encoding="utf-8") == corrupt_payload


def test_unreadable_auth_json_fails_closed_without_resetting_to_admin(tmp_path: Path, monkeypatch):
    app = _make_app(tmp_path)
    auth_file = app.state.settings.auth_file
    app.state.auth_store.set_password("StrongPassword99")
    original_bytes = auth_file.read_bytes()

    real_read_text = Path.read_text

    def deny_auth_read(self: Path, *args, **kwargs):
        if self == auth_file:
            raise PermissionError("Access denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny_auth_read)

    with pytest.raises(AuthStoreError):
        app.state.auth_store.verify("admin")

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://router.local") as client:
            resp = await client.post("/api/auth/login", json={"password": "admin"}, headers=CSRF_HEADERS)
            assert resp.status_code == 503
            assert resp.json()["error_type"] == "AUTH_STORE_ERROR"

    asyncio.run(scenario())
    assert auth_file.read_bytes() == original_bytes
