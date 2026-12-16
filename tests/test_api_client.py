import asyncio
import json
import os
import subprocess
import sys

import pytest

from conftest import DEFAULT, ROOT
from manager.adapters import FakeAdapter
from manager.errors import (
    InvalidTokenError,
    ManagerConnectionError,
    ManagerError,
    NotFoundError,
    PendingConfirmError,
    ValidationError,
)
from manager.ipc.api import RpcServer
from manager.ipc.client import ManagerClient
from manager.paths import Paths
from manager.runtime.boot import boot_recover
from manager.runtime.guard import ConfigManager
from manager.storage.store import ConfigStore


def _start_server_env(tmp_path, *, confirm_timeout_override=None):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
    mgr = ConfigManager(
        store,
        fake,
        paths=paths,
        default_doc=DEFAULT,
        confirm_timeout_override=confirm_timeout_override,
    )
    use_unix = os.name == "posix" and hasattr(asyncio, "start_unix_server")
    if use_unix:
        server = RpcServer(mgr, socket_path=paths.socket, socket_group=None)
    else:
        server = RpcServer(mgr, tcp=("127.0.0.1", 0))
    return store, fake, paths, server, use_unix


def _make_client(server: RpcServer, use_unix: bool) -> ManagerClient:
    if use_unix:
        return ManagerClient(server.socket_path)
    assert server.bound_tcp is not None
    return ManagerClient(tcp=server.bound_tcp)


def test_wifi_scan_rpc(tmp_path):
    store, fake, _, server, use_unix = _start_server_env(tmp_path)
    fake.wifi_scan_output = "Home:6:80:WPA2\n"
    try:
        async def scenario():
            async with server:
                async with _make_client(server, use_unix) as client:
                    return await client.scan_wifi()

        result = asyncio.run(scenario())
        assert result["networks"][0]["ssid"] == "Home"
        assert ("wifi", "scan", "True") in fake.actions
    finally:
        store.close()


def test_full_rpc_lifecycle_end_to_end(tmp_path):
    store, fake, _, server, use_unix = _start_server_env(tmp_path)
    try:
        async def scenario():
            async with server:
                async with _make_client(server, use_unix) as client:
                    # 1. Initial config is masked and flags needs_setup
                    cfg = await client.get_config()
                    assert cfg["version"] == 1
                    assert cfg["needs_setup"] is True
                    assert cfg["using_default_passphrase"] is True
                    assert "passphrase" not in cfg["config"]["profiles"]["router"]["wifi"]
                    assert cfg["config"]["profiles"]["router"]["wifi"]["psk_set"] is True

                    # 2. Capabilities report router/bridge/station supported, iot unsupported
                    caps = await client.capabilities()
                    assert caps["modes"]["router"]["supported"] is True
                    assert caps["modes"]["bridge"]["supported"] is True
                    assert caps["modes"]["station"]["supported"] is True
                    assert caps["features"]["iot"]["supported"] is False
                    assert caps["wifi"]["country"] == "UA"

                    # 3. Validate invalid and valid patches
                    bad = await client.validate({"profiles": {"router": {"wifi": {"channel": 99}}}})
                    assert bad["valid"] is False
                    assert bad["problems"][0]["path"] == "profiles.router.wifi.channel"

                    good = await client.validate({"active_mode": "bridge"})
                    assert good["valid"] is True
                    assert good["risky"] == ["mode"]

                    # 4. Apply invalid patch raises typed ValidationError without leaking secrets
                    with pytest.raises(ValidationError) as exc_info:
                        await client.apply({"profiles": {"router": {"wifi": {"passphrase": "short"}}}})
                    assert exc_info.value.problems[0].path == "profiles.router.wifi.passphrase"
                    assert "short" not in str(exc_info.value.problems[0])

                    # 5. Apply non-risky change commits immediately
                    nr = await client.apply(
                        {"profiles": {"router": {"lan": {"dns": {"upstreams": ["1.1.1.1"]}}}}},
                        actor="webui:admin",
                        reason="set cloudflare dns",
                    )
                    assert nr["status"] == "committed"
                    assert nr["confirm_token"] is None

                    # 6. Apply risky change (wizard completion + custom passphrase + SSID)
                    risky = await client.apply(
                        {"profiles": {"router": {"wifi": {"ssid": "MyHome", "passphrase": "my-new-password"}}}},
                        complete_setup=True,
                        actor="webui:admin",
                        reason="quick setup wizard",
                    )
                    assert risky["status"] == "pending_confirm"
                    token = risky["confirm_token"]
                    assert token

                    # Status reflects pending_confirm with token for reconnect recovery
                    st = await client.status()
                    assert st["apply_state"] == "pending_confirm"
                    assert st["pending_confirm"]["token"] == token
                    assert st["needs_setup"] is False

                    # Second apply rejected with PendingConfirmError
                    with pytest.raises(PendingConfirmError):
                        await client.apply({"shared": {"hostname": "blocked"}})

                    # Wrong token raises InvalidTokenError
                    with pytest.raises(InvalidTokenError):
                        await client.confirm("bad-token")

                    # Confirm succeeds
                    conf = await client.confirm(token, actor="webui:admin")
                    assert conf == {"status": "committed", "version": risky["version"]}

                    # 7. History list, get (masked), and rollback
                    hist = await client.list_history(limit=10)
                    assert len(hist["snapshots"]) >= 3
                    snap_detail = await client.get_history(risky["version"])
                    assert "passphrase" not in snap_detail["config"]["profiles"]["router"]["wifi"]
                    assert snap_detail["config"]["profiles"]["router"]["wifi"]["ssid"] == "MyHome"

                    with pytest.raises(NotFoundError):
                        await client.get_history(9999)

                    # 8. Rollback to bridge then cancel immediately via config.rollback
                    br = await client.apply({"active_mode": "bridge"}, actor="webui:admin")
                    assert br["status"] == "pending_confirm"
                    rb = await client.rollback(actor="webui:admin", reason="revert bridge")
                    assert rb["status"] == "rolled_back"
                    assert (await client.status())["mode"] == "router"

                    # 9. Audit log contains recorded actors and actions
                    audit = await client.list_audit(limit=20)
                    actions = [e["action"] for e in audit["entries"]]
                    assert "confirm" in actions and "rollback" in actions

                    # 10. Factory reset applies immediately without confirm
                    rst = await client.reset(actor="webui:admin", reason="demo reset")
                    assert rst["status"] == "reset"
                    after_reset = await client.get_config()
                    assert after_reset["needs_setup"] is True
                    assert after_reset["using_default_passphrase"] is True

        asyncio.run(scenario())
    finally:
        store.close()


def test_rpc_protocol_errors_and_connection_error(tmp_path):
    store, _, _, server, use_unix = _start_server_env(tmp_path)
    try:
        async def scenario():
            async with server:
                # Unknown method -> JSON-RPC -32601
                async with _make_client(server, use_unix) as client:
                    with pytest.raises(ManagerError) as exc_info:
                        await client.call("nonexistent.method")
                    assert exc_info.value.code == -32601

                    # Missing required param -> JSON-RPC -32602
                    with pytest.raises(ManagerError) as exc_info:
                        await client.call("config.validate", {})
                    assert exc_info.value.code == -32602

            # After server closed -> ManagerConnectionError
            with pytest.raises(ManagerConnectionError):
                async with _make_client(server, use_unix) as client:
                    await client.status()

        asyncio.run(scenario())
    finally:
        store.close()


def test_cli_validate_and_boot_fake(tmp_path):
    val = subprocess.run(
        [sys.executable, "-m", "manager", "validate"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert val.returncode == 0, val.stderr
    assert "Config OK." in val.stdout

    boot = subprocess.run(
        [sys.executable, "-m", "manager", "--state-dir", str(tmp_path), "boot", "--fake"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert boot.returncode == 0, boot.stderr
    parsed = json.loads(boot.stdout)
    assert parsed["action"] == "boot_ok"
    assert parsed["mode"] == "router"
