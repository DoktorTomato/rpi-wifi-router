"""End-to-end integration tests for Web UI FastAPI routes backed by RpcServer + FakeAdapter."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from manager.adapters.fake import FakeAdapter
from manager.core.channels import Capabilities
from manager.ipc.api import RpcServer
from manager.ipc.client import ManagerClient
from manager.paths import Paths
from manager.runtime.boot import boot_recover
from manager.runtime.guard import ConfigManager
from manager.storage.store import ConfigStore
from webui.app import create_app
from webui.auth import AuthStore, SessionManager
from webui.config import WebSettings

CSRF_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


@asynccontextmanager
async def _running_stack(tmp_path: Path, *, build_static: bool = False, adapter: FakeAdapter = None):
    web_state_dir = tmp_path / "web"
    paths = Paths.resolve(
        state_dir=tmp_path / "manager",
        reset_flag=tmp_path / "factory-reset",
        web_auth_file=web_state_dir / "auth.json",
    )
    adapter = adapter or FakeAdapter(capabilities=Capabilities(ap=True, dfs=False))
    static_dir = tmp_path / "static"
    if build_static:
        (static_dir / "assets").mkdir(parents=True, exist_ok=True)
        (static_dir / "index.html").write_text("<!doctype html><div id='root'>OK</div>", encoding="utf-8")
        (static_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    with ConfigStore(paths.db) as store:
        boot_recover(store, adapter, paths=paths)
        mgr = ConfigManager(store, adapter, paths=paths, confirm_timeout_override=10.0)
        server = RpcServer(mgr, tcp=("127.0.0.1", 0))
        async with server:
            assert server.bound_tcp is not None
            settings = WebSettings(
                host="127.0.0.1",
                port=8000,
                state_dir=web_state_dir,
                manager_tcp=server.bound_tcp,
                static_dir=static_dir,
            )
            app = create_app(
                settings=settings,
                manager_client=ManagerClient(tcp=server.bound_tcp),
                auth_store=AuthStore(settings.auth_file),
                sessions=SessionManager(ttl_seconds=300),
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://router.local") as http:
                yield http, app


async def _login(http: httpx.AsyncClient, password: str = "admin") -> None:
    resp = await http.post("/api/auth/login", json={"password": password}, headers=CSRF_HEADERS)
    assert resp.status_code == 200, resp.text


def test_protected_routes_require_auth(tmp_path: Path):
    async def scenario():
        async with _running_stack(tmp_path) as (http, _app):
            for path in ("/api/status", "/api/capabilities", "/api/config", "/api/history", "/api/audit"):
                r = await http.get(path)
                assert r.status_code == 401
                assert r.json()["error_type"] == "UNAUTHORIZED"

    asyncio.run(scenario())


def test_wifi_scan_route_requires_auth_and_csrf(tmp_path: Path):
    adapter = FakeAdapter(capabilities=Capabilities(ap=True, dfs=False))
    adapter.wifi_scan_output = "Home:6:80:WPA2\n"

    async def scenario():
        async with _running_stack(tmp_path, adapter=adapter) as (http, _app):
            assert (await http.post("/api/wifi/scan", headers=CSRF_HEADERS)).status_code == 401
            await _login(http)
            assert (await http.post("/api/wifi/scan")).status_code == 403
            ok = await http.post("/api/wifi/scan", headers=CSRF_HEADERS)
            assert ok.status_code == 200
            assert ok.json()["networks"] == [{"ssid": "Home", "channel": 6, "signal": 80, "security": "wpa2-psk"}]

    asyncio.run(scenario())


def test_status_capabilities_config_and_non_risky_apply(tmp_path: Path):
    async def scenario():
        async with _running_stack(tmp_path) as (http, _app):
            await _login(http)

            status = await http.get("/api/status")
            assert status.status_code == 200
            st = status.json()
            assert st["mode"] == "router"
            assert st["needs_setup"] is True
            assert "services" in st

            caps = await http.get("/api/capabilities", params={"country": "ua"})
            assert caps.status_code == 200
            assert caps.json()["modes"]["router"]["supported"] is True
            assert caps.json()["modes"]["station"]["supported"] is True

            cfg_resp = await http.get("/api/config")
            assert cfg_resp.status_code == 200
            cfg = cfg_resp.json()
            assert cfg["config"]["profiles"]["router"]["wifi"]["psk_set"] is True
            assert "passphrase" not in cfg["config"]["profiles"]["router"]["wifi"]

            # Validate invalid patch -> 200 with valid=False
            bad_val = await http.post(
                "/api/config/validate",
                json={"patch": {"profiles": {"router": {"lan": {"address": "999.999.1.1"}}}}},
                headers=CSRF_HEADERS,
            )
            assert bad_val.status_code == 200
            assert bad_val.json()["valid"] is False
            assert bad_val.json()["problems"]

            # Apply invalid patch -> 422 VALIDATION_ERROR
            bad_apply = await http.post(
                "/api/config/apply",
                json={"patch": {"profiles": {"router": {"lan": {"address": "999.999.1.1"}}}}},
                headers=CSRF_HEADERS,
            )
            assert bad_apply.status_code == 422
            assert bad_apply.json()["error_type"] == "VALIDATION_ERROR"
            assert bad_apply.json()["problems"]

            # Non-risky apply (port forward) commits immediately with actor=webui:admin
            pf_patch = {
                "profiles": {
                    "router": {
                        "port_forwards": [
                            {"protocol": "tcp", "external_port": 8080, "internal_ip": "192.168.10.20", "internal_port": 80}
                        ]
                    }
                }
            }
            applied = await http.post(
                "/api/config/apply",
                json={"patch": pf_patch, "reason": "add web forward"},
                headers=CSRF_HEADERS,
            )
            assert applied.status_code == 200
            assert applied.json()["status"] == "committed"

            audit = await http.get("/api/audit")
            assert audit.status_code == 200
            entries = audit.json()["entries"]
            assert any(e["actor"] == "webui:admin" and e["reason"] == "add web forward" for e in entries)

    asyncio.run(scenario())


def test_risky_apply_confirm_rollback_history_and_reset(tmp_path: Path):
    async def scenario():
        async with _running_stack(tmp_path) as (http, app):
            await _login(http)
            # Change admin password so we can verify reset reverts it
            pw = await http.post(
                "/api/auth/password",
                json={"current_password": "admin", "new_password": "StrongAdmin99"},
                headers=CSRF_HEADERS,
            )
            assert pw.status_code == 200

            # Risky Wi-Fi change -> pending_confirm
            wifi_patch = {
                "profiles": {
                    "router": {
                        "wifi": {
                            "ssid": "MyHomeRouter",
                            "passphrase": "MyNewStrongWifiPassword",
                        }
                    }
                }
            }
            res = await http.post(
                "/api/config/apply",
                json={"patch": wifi_patch, "complete_setup": True, "reason": "wizard"},
                headers=CSRF_HEADERS,
            )
            assert res.status_code == 200
            body = res.json()
            assert body["status"] == "pending_confirm"
            assert "wifi" in body["risky"]
            token = body["confirm_token"]
            assert token

            # Second apply while pending -> 409 PENDING_CONFIRM
            conflict = await http.post(
                "/api/config/apply",
                json={"patch": {"shared": {"hostname": "other-name"}}},
                headers=CSRF_HEADERS,
            )
            assert conflict.status_code == 409
            assert conflict.json()["error_type"] == "PENDING_CONFIRM"

            # Wrong confirm token -> 400 INVALID_TOKEN
            bad_tok = await http.post(
                "/api/config/confirm",
                json={"token": "wrong-token"},
                headers=CSRF_HEADERS,
            )
            assert bad_tok.status_code == 400
            assert bad_tok.json()["error_type"] == "INVALID_TOKEN"

            # Confirm succeeds
            confirmed = await http.post(
                "/api/config/confirm",
                json={"token": token},
                headers=CSRF_HEADERS,
            )
            assert confirmed.status_code == 200
            assert confirmed.json()["status"] == "committed"

            # Verify setup_completed is true and default passphrase is false
            cfg = (await http.get("/api/config")).json()
            assert cfg["setup_completed"] is True
            assert cfg["needs_setup"] is False

            # Switch to bridge (risky) then explicitly roll back
            br_res = await http.post(
                "/api/config/apply",
                json={"patch": {"active_mode": "bridge"}},
                headers=CSRF_HEADERS,
            )
            assert br_res.status_code == 200
            assert br_res.json()["status"] == "pending_confirm"

            rb = await http.post("/api/config/rollback", json={"reason": "cancel switch"}, headers=CSRF_HEADERS)
            assert rb.status_code == 200
            assert rb.json()["status"] == "rolled_back"

            # History endpoints
            hist = await http.get("/api/history")
            assert hist.status_code == 200
            snaps = hist.json()["snapshots"]
            assert len(snaps) >= 2

            first_id = snaps[-1]["id"]
            detail = await http.get(f"/api/history/{first_id}")
            assert detail.status_code == 200
            assert detail.json()["id"] == first_id

            missing = await http.get("/api/history/99999")
            assert missing.status_code == 404
            assert missing.json()["error_type"] == "NOT_FOUND"

            # History rollback to initial snapshot (risky wifi change -> pending_confirm -> confirm)
            hrb = await http.post(f"/api/history/{first_id}/rollback", headers=CSRF_HEADERS)
            assert hrb.status_code == 200
            if hrb.json()["status"] == "pending_confirm":
                c2 = await http.post(
                    "/api/config/confirm",
                    json={"token": hrb.json()["confirm_token"]},
                    headers=CSRF_HEADERS,
                )
                assert c2.status_code == 200

            # Factory reset -> resets manager AND web admin password AND invalidates session
            reset = await http.post("/api/config/reset", json={"reason": "wipe"}, headers=CSRF_HEADERS)
            assert reset.status_code == 200
            assert reset.json()["status"] == "reset"
            assert reset.json()["auth_reset"] is True
            assert app.state.auth_store.is_default_password() is True

            # Session is now cleared -> 401
            after = await http.get("/api/status")
            assert after.status_code == 401

            # Default password works again
            await _login(http, "admin")

    asyncio.run(scenario())


def test_manager_unavailable_maps_to_503_and_spa_routing(tmp_path: Path):
    async def scenario():
        settings = WebSettings(
            host="127.0.0.1",
            port=8000,
            state_dir=tmp_path / "web",
            manager_tcp=("127.0.0.1", 1),
            static_dir=tmp_path / "missing-static",
        )
        app = create_app(
            settings=settings,
            manager_client=ManagerClient(tcp=("127.0.0.1", 1), connect_timeout=0.2),
            auth_store=AuthStore(settings.auth_file),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://router.local") as http:
            # Unbuilt frontend returns 503 HTML
            idx = await http.get("/")
            assert idx.status_code == 503
            assert "Frontend bundle not built" in idx.text

            # Unknown API route returns JSON 404
            unk = await http.get("/api/does-not-exist")
            assert unk.status_code == 404
            assert unk.json()["error_type"] == "NOT_FOUND"

            # Unreachable manager returns 503 MANAGER_UNAVAILABLE
            await _login(http)
            st = await http.get("/api/status")
            assert st.status_code == 503
            assert st.json()["error_type"] == "MANAGER_UNAVAILABLE"

        # With built static bundle
        async with _running_stack(tmp_path / "built", build_static=True) as (http2, _app2):
            spa = await http2.get("/network")
            assert spa.status_code == 200
            assert "<div id='root'>OK</div>" in spa.text
            asset = await http2.get("/assets/app.js")
            assert asset.status_code == 200
            assert "console.log" in asset.text

    asyncio.run(scenario())


def test_default_passphrase_profiles_tracked_per_mode(tmp_path: Path):
    async def scenario():
        async with _running_stack(tmp_path) as (http, _app):
            await _login(http)
            cfg0 = (await http.get("/api/config")).json()
            assert cfg0["using_default_passphrase"] is True
            assert cfg0["default_passphrase_profiles"] == {"router": True, "bridge": True}

            # Change ONLY router passphrase; bridge must still report default passphrase
            res = await http.post(
                "/api/config/apply",
                json={
                    "patch": {"profiles": {"router": {"wifi": {"passphrase": "RouterCustomPass123"}}}},
                    "complete_setup": True,
                },
                headers=CSRF_HEADERS,
            )
            assert res.status_code == 200
            await http.post("/api/config/confirm", json={"token": res.json()["confirm_token"]}, headers=CSRF_HEADERS)

            cfg1 = (await http.get("/api/config")).json()
            assert cfg1["using_default_passphrase"] is False
            assert cfg1["default_passphrase_profiles"] == {"router": False, "bridge": True}

            # Change bridge passphrase too -> both profiles non-default
            res2 = await http.post(
                "/api/config/apply",
                json={"patch": {"profiles": {"bridge": {"wifi": {"passphrase": "BridgeCustomPass456"}}}}},
                headers=CSRF_HEADERS,
            )
            assert res2.status_code == 200
            cfg2 = (await http.get("/api/config")).json()
            assert cfg2["default_passphrase_profiles"] == {"router": False, "bridge": False}

    asyncio.run(scenario())


def test_cli_and_boot_flag_reset_admin_password_and_invalidate_session(tmp_path: Path):
    async def scenario():
        async with _running_stack(tmp_path) as (http, app):
            await _login(http)
            # Change admin password away from default
            pw = await http.post(
                "/api/auth/password",
                json={"current_password": "admin", "new_password": "ForgottenAdmin99"},
                headers=CSRF_HEADERS,
            )
            assert pw.status_code == 200
            assert app.state.auth_store.is_default_password() is False

            # Simulate CLI `python -m manager reset` directly over RPC (bypassing Web UI /api/config/reset)
            rpc_reset = await app.state.manager_client.reset(actor="cli", reason="cli factory reset")
            assert rpc_reset["status"] == "reset"
            assert rpc_reset["auth_reset"] is True

            # Active Web UI session is invalidated immediately and password is back to "admin"
            st = await http.get("/api/status")
            assert st.status_code == 401
            assert app.state.auth_store.is_default_password() is True
            assert app.state.auth_store.verify("ForgottenAdmin99") is False
            await _login(http, "admin")

    asyncio.run(scenario())

    # Now test boot-partition factory-reset flag independently
    boot_web_dir = tmp_path / "boot-web"
    auth_store = AuthStore(boot_web_dir / "auth.json")
    auth_store.set_password("AnotherForgottenPass")
    assert auth_store.is_default_password() is False

    boot_paths = Paths.resolve(
        state_dir=tmp_path / "boot-mgr",
        reset_flag=tmp_path / "boot-factory-reset",
        web_auth_file=auth_store.path,
    )
    boot_paths.reset_flag.write_text("reset\n", encoding="utf-8")
    with ConfigStore(boot_paths.db) as store:
        res = boot_recover(store, FakeAdapter(), paths=boot_paths)
        assert res["action"] == "boot_reset"
        assert res["auth_reset"] is True
    assert not auth_store.path.exists()
    assert auth_store.is_default_password() is True
    assert auth_store.verify("admin") is True
