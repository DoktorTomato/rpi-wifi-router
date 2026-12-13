import asyncio

import pytest

from conftest import DEFAULT, bridge, router
from manager.adapters import FakeAdapter, LinuxAdapter, update_etc_hosts
from manager.core.channels import Capabilities
from manager.core.render import Rendered
from manager.errors import (
    ApplyError,
    BusyError,
    InvalidTokenError,
    NoPendingConfirmError,
    PendingConfirmError,
    ValidationError,
)
from manager.paths import Paths
from manager.runtime.boot import boot_recover
from manager.runtime.guard import ConfigManager
from manager.storage.store import ConfigStore


def _make_manager(tmp_path, *, adapter=None, confirm_timeout_override=None, dfs_timeout=1.0):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = adapter or FakeAdapter()
    boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
    mgr = ConfigManager(
        store,
        fake,
        paths=paths,
        default_doc=DEFAULT,
        dfs_startup_timeout=dfs_timeout,
        dfs_poll_interval=0.01,
        confirm_timeout_override=confirm_timeout_override,
        health_timeout=0.05,
    )
    return store, fake, paths, mgr


def test_update_etc_hosts():
    text = "127.0.0.1\tlocalhost\n127.0.1.1\told-host\n"
    assert update_etc_hosts(text, "new-host") == "127.0.0.1\tlocalhost\n127.0.1.1\tnew-host\n"
    assert update_etc_hosts("127.0.0.1\tlocalhost\n", "my-pi") == "127.0.0.1\tlocalhost\n127.0.1.1\tmy-pi\n"


def test_linux_adapter_atomic_file_ops(tmp_path):
    adapter = LinuxAdapter(root=tmp_path)
    adapter.write_files([Rendered("/etc/test.conf", 0o600, b"hello\n")])
    assert (tmp_path / "etc" / "test.conf").read_bytes() == b"hello\n"
    snapshot = adapter.read_files(["/etc/test.conf", "/etc/missing.conf"])
    assert "/etc/test.conf" in snapshot and "/etc/missing.conf" not in snapshot
    adapter.remove_files(["/etc/test.conf"])
    assert not (tmp_path / "etc" / "test.conf").exists()


def test_non_risky_apply_commits_immediately(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        fake.actions.clear()
        res = asyncio.run(
            mgr.apply(
                {"profiles": {"router": {"port_forwards": [{"protocol": "tcp", "external_port": 8080, "internal_ip": "192.168.10.20"}]}}},
                actor="webui:admin",
                reason="add web forward",
            )
        )
        assert res["status"] == "committed"
        assert res["confirm_token"] is None
        assert res["risky"] == []
        assert ("nftables", "reload") in fake.actions
        assert ("hostapd", "restart") not in fake.actions
        assert store.get_state().lkg_snapshot_id == res["version"]
    finally:
        store.close()


def test_risky_mode_switch_confirm_and_blocks_second_apply(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        async def scenario():
            res = await mgr.apply({"active_mode": "bridge"}, complete_setup=True, actor="webui:admin")
            assert res["status"] == "pending_confirm"
            assert res["risky"] == ["mode"]
            assert res["confirm_token"]
            assert mgr.apply_state == "pending_confirm"
            # Router-only files removed, wlan0 flushed, dnsmasq disabled
            assert "/etc/dnsmasq.d/router.conf" not in fake.files
            assert ("lan-address", "flush", "wlan0") in fake.actions
            assert ("dnsmasq", "disable") in fake.actions
            assert fake.service_states["dnsmasq"] == "inactive"

            # Second apply blocked until confirmed or rolled back
            with pytest.raises(PendingConfirmError):
                await mgr.apply({"shared": {"hostname": "other"}})

            # Wrong token rejected
            with pytest.raises(InvalidTokenError):
                await mgr.confirm("wrong-token")

            # Correct token commits and updates LKG
            confirmed = await mgr.confirm(res["confirm_token"], actor="webui:admin")
            assert confirmed == {"status": "committed", "version": res["version"]}
            assert mgr.apply_state == "idle"
            assert store.get_state().lkg_snapshot_id == res["version"]
            assert store.get_state().setup_completed is True

            # Confirm again fails
            with pytest.raises(NoPendingConfirmError):
                await mgr.confirm(res["confirm_token"])
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


def test_manual_rollback_restores_previous_mode_and_setup_flag(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        async def scenario():
            v1 = store.get_current().id
            assert store.get_state().setup_completed is False

            res = await mgr.apply({"active_mode": "bridge"}, complete_setup=True, actor="webui:admin")
            assert res["status"] == "pending_confirm"
            assert store.get_state().setup_completed is True

            rolled = await mgr.rollback(actor="webui:admin", reason="changed my mind")
            assert rolled == {"status": "rolled_back", "version": v1}
            assert mgr.apply_state == "idle"
            assert store.get_current().active_mode == "router"
            assert store.get_state().setup_completed is False
            assert "/etc/dnsmasq.d/router.conf" in fake.files
            assert fake.service_states["dnsmasq"] == "active"
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


def test_auto_rollback_on_confirm_timeout(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path, confirm_timeout_override=0.05)
    try:
        async def scenario():
            v1 = store.get_current().id
            res = await mgr.apply({"profiles": {"router": {"wifi": {"ssid": "Temporary"}}}})
            assert res["status"] == "pending_confirm"
            assert store.get_current().id != v1

            await asyncio.sleep(0.15)
            assert store.get_current().id == v1
            assert store.get_state().pending is None
            assert mgr.apply_state == "idle"
            audit = store.list_audit(limit=5)
            assert audit[0].action == "auto_rollback"
            assert audit[0].result == "rolled_back"
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


def test_dry_check_failure_never_touches_disk(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        before_nft = fake.files["/etc/nftables.conf"]
        fake.fail_nft_check = "syntax error in nftables.conf"
        with pytest.raises(ApplyError) as caught:
            asyncio.run(mgr.apply({"profiles": {"router": {"wan_ssh": True}}}))
        assert caught.value.stage == "dry_check"
        assert caught.value.rolled_back is False
        assert fake.files["/etc/nftables.conf"] == before_nft
    finally:
        store.close()


def test_health_check_failure_triggers_automatic_rollback(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        v1 = store.get_current().id
        fake.fail_health_services.add("hostapd")
        with pytest.raises(ApplyError) as caught:
            asyncio.run(mgr.apply({"profiles": {"router": {"wifi": {"ssid": "Broken"}}}}))
        assert caught.value.stage == "health_check"
        assert caught.value.rolled_back is True
        assert store.get_current().id == v1
        assert b"ssid=RPi-Router-Setup" in fake.files["/etc/hostapd/hostapd.conf"][0]
    finally:
        store.close()


def test_dfs_channel_waits_for_ap_before_confirm_timer(tmp_path):
    fake = FakeAdapter(capabilities=Capabilities(ap=True, dfs=True))
    store, fake, _, mgr = _make_manager(tmp_path, adapter=fake, dfs_timeout=0.5)
    try:
        async def scenario():
            fake.ap_ready_after_checks = 3
            res = await mgr.apply({"profiles": {"router": {"wifi": {"band": "5", "channel": 52}}}})
            assert res["status"] == "pending_confirm"
            assert res["waits_for_dfs"] is True
            assert res["expires_at"] is not None
            await mgr.confirm(res["confirm_token"])

            # If AP never comes up on DFS, apply fails and rolls back
            fake.ap_operational = False
            with pytest.raises(ApplyError) as caught:
                await mgr.apply({"profiles": {"router": {"wifi": {"band": "5", "channel": 56}}}})
            assert caught.value.stage == "dfs_wait"
            assert caught.value.rolled_back is True
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


def test_concurrent_apply_raises_busy(tmp_path):
    store, _, _, mgr = _make_manager(tmp_path)
    try:
        async def scenario():
            async with mgr._lock:
                with pytest.raises(BusyError):
                    await mgr.apply({"shared": {"hostname": "concurrent"}})
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


def test_history_rollback_restores_secrets_and_factory_reset_is_immediate(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        async def scenario():
            r1 = await mgr.apply(
                {"profiles": {"router": {"wifi": {"ssid": "HomeNet", "passphrase": "secret-pass-1"}}}},
                complete_setup=True,
                actor="webui:admin",
            )
            await mgr.confirm(r1["confirm_token"])
            snap_home = r1["version"]

            r2 = await mgr.apply(
                {"profiles": {"router": {"wifi": {"ssid": "OtherNet", "passphrase": "secret-pass-2"}}}},
                actor="webui:admin",
            )
            await mgr.confirm(r2["confirm_token"])

            # Roll back to snap_home -> risky -> pending_confirm, and restores secret-pass-1!
            rb = await mgr.history_rollback(snap_home, actor="webui:admin")
            assert rb["status"] == "pending_confirm"
            assert b"wpa_passphrase=secret-pass-1" in fake.files["/etc/hostapd/hostapd.conf"][0]

            # Factory reset cancels pending_confirm and resets immediately without confirm
            rst = await mgr.reset(actor="webui:admin")
            assert rst["status"] == "reset"
            assert store.get_state().pending is None
            assert store.get_state().setup_completed is False
            assert b"ssid=RPi-Router-Setup" in fake.files["/etc/hostapd/hostapd.conf"][0]
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


def test_boot_recovery_scenarios(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    try:
        # 1. Fresh boot applies defaults
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert res["action"] == "boot_ok"
        assert store.get_current().active_mode == "router"

        # 2. Reboot during pending_confirm rolls back to previous snapshot and removes bridge files
        mgr = ConfigManager(store, fake, paths=paths, default_doc=DEFAULT)
        async def start_pending():
            await mgr.apply({"active_mode": "bridge"}, complete_setup=True)
            await mgr.shutdown()
        asyncio.run(start_pending())
        assert "/etc/NetworkManager/system-connections/bridge-br0.nmconnection" in fake.files

        boot_res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert boot_res["action"] == "boot_ok"
        assert store.get_current().active_mode == "router"
        assert store.get_state().pending is None
        assert store.get_state().setup_completed is False
        assert "/etc/NetworkManager/system-connections/bridge-br0.nmconnection" not in fake.files

        # 3. Current snapshot invalid/corrupt -> falls back to LKG
        lkg_id = store.get_current().id
        store.record_committed(
            {"schema_version": 1, "active_mode": "station", "shared": DEFAULT["shared"], "profiles": DEFAULT["profiles"]},
            {},
            set_lkg=False,
        )
        fb = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert fb["action"] == "boot_fallback_lkg"
        assert fb["version"] == lkg_id

        # 4. Factory-reset flag file on SD card boot partition
        paths.reset_flag.write_text("reset\n", encoding="utf-8")
        rst = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert rst["action"] == "boot_reset"
        assert not paths.reset_flag.exists()
        assert store.get_state().setup_completed is False
    finally:
        store.close()


def test_validate_patch_reports_problems_and_risky(tmp_path):
    store, _, _, mgr = _make_manager(tmp_path)
    try:
        bad = mgr.validate_patch({"profiles": {"router": {"wifi": {"channel": 99}}}})
        assert bad["valid"] is False
        assert bad["problems"][0]["path"] == "profiles.router.wifi.channel"

        good = mgr.validate_patch({"active_mode": "bridge"})
        assert good["valid"] is True
        assert good["changed"] is True
        assert good["risky"] == ["mode"]
    finally:
        store.close()
