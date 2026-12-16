import asyncio
import copy

import pytest

from conftest import DEFAULT, IOT, bridge, iot_router, router
from manager.adapters import FakeAdapter, LinuxAdapter, update_etc_hosts
from manager.adapters.base import AdapterError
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
from manager.runtime.apply import health_check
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
            router(lan={"address": "192.168.10.0"}),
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


def test_apply_station_from_router(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        async def scenario():
            res = await mgr.apply({"active_mode": "station"})
            await mgr.shutdown()
            return res

        res = asyncio.run(scenario())
        assert res["status"] == "pending_confirm"
        assert res["risky"] == ["mode"]
        assert fake.service_states["hostapd"] == "inactive"
        assert fake.interface_ipv4_addresses("eth0") == ["192.168.77.1"]
        assert "192.168.77.1" in fake.dhcp_listening
        # The old LAN flush ran before NetworkManager, so the upstream address survives.
        assert fake.interface_ipv4_addresses("wlan0") == ["192.168.1.57"]
        assert "/etc/NetworkManager/conf.d/99-unmanaged-wlan0.conf" not in fake.files
    finally:
        store.close()


def test_station_apply_without_cable_passes_health(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    fake.carrier["eth0"] = False
    try:
        async def scenario():
            res = await mgr.apply({"active_mode": "station"})
            await mgr.shutdown()
            return res

        assert asyncio.run(scenario())["status"] == "pending_confirm"
        assert fake.interface_ipv4_addresses("eth0") == []
    finally:
        store.close()


def test_station_boot_without_cable_or_uplink(tmp_path):
    store, fake, paths, mgr = _make_manager(tmp_path)
    try:
        async def switch():
            res = await mgr.apply({"active_mode": "station"})
            await mgr.confirm(res["confirm_token"])
            await mgr.shutdown()

        asyncio.run(switch())
        fake.carrier["eth0"] = False
        fake.iw_link_output = "Not connected.\n"
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert res["action"] == "boot_ok"
        assert res["mode"] == "station"
    finally:
        store.close()


def test_station_health_fails_when_dnsmasq_down(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    fake.fail_health_services = {"dnsmasq"}
    try:
        with pytest.raises(ApplyError) as caught:
            asyncio.run(mgr.apply({"active_mode": "station"}))
        assert caught.value.stage == "health_check"
        assert caught.value.rolled_back is True
        assert store.get_current().active_mode == "router"
        assert fake.service_states["hostapd"] == "active"
    finally:
        store.close()


def test_wifi_scan_uses_temporary_interface_only_in_ap_modes(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    fake.wifi_scan_output = "Home:6:80:WPA2\n"
    try:
        async def scenario():
            first = await mgr.scan_wifi()
            res = await mgr.apply({"active_mode": "station"})
            await mgr.confirm(res["confirm_token"])
            await mgr.scan_wifi()
            await mgr.shutdown()
            return first

        first = asyncio.run(scenario())
        assert first == {"networks": [{"ssid": "Home", "channel": 6, "signal": 80, "security": "wpa2-psk"}]}
        scans = [a for a in fake.actions if a[:2] == ("wifi", "scan")]
        assert scans == [("wifi", "scan", "True"), ("wifi", "scan", "False")]
    finally:
        store.close()


def test_v1_store_on_disk_boots_switches_and_rolls_back(tmp_path):
    """The Pi's database holds v1 snapshots (current and LKG) when the v2 code first starts."""
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    old = copy.deepcopy(DEFAULT)
    old["schema_version"] = 1
    old["profiles"]["station"] = {}
    v1_id = store.ensure_initialized(old).id
    fake = FakeAdapter()
    try:
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert res["action"] == "boot_ok" and res["version"] == v1_id
        mgr = ConfigManager(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.05)

        async def scenario():
            pending = await mgr.apply({"active_mode": "station"})
            assert pending["status"] == "pending_confirm"
            await mgr.rollback()  # back to the v1 snapshot
            assert store.get_current().id == v1_id
            assert fake.service_states["hostapd"] == "active"

            res = await mgr.apply({"active_mode": "station"})
            await mgr.confirm(res["confirm_token"])
            back = await mgr.history_rollback(v1_id)  # restore the v1 snapshot from history
            assert back["status"] == "pending_confirm"
            await mgr.confirm(back["confirm_token"])
            await mgr.shutdown()

        asyncio.run(scenario())
        current = store.get_current()
        assert current.active_mode == "router" and current.document["schema_version"] == 2
    finally:
        store.close()


def test_v1_store_is_migrated_on_read(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    old = copy.deepcopy(DEFAULT)
    old["schema_version"] = 1
    old["profiles"]["station"] = {}
    store.ensure_initialized(old)
    try:
        mgr = ConfigManager(store, FakeAdapter(), paths=paths, default_doc=DEFAULT)
        cfg = mgr.get_config()["config"]
        assert cfg["schema_version"] == 2
        assert cfg["profiles"]["station"]["uplink"]["ssid"] == "Home-WiFi"
        assert mgr.validate_patch({"profiles": {"station": {"uplink": {"ssid": "Net"}}}})["valid"] is True
        assert mgr.get_history(store.get_current().id)["config"]["schema_version"] == 2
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


def test_boot_fresh_image_with_existing_nftables_conf_enables_service(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    # Simulate fresh Pi OS image: /etc/nftables.conf exists, but nftables.service is inactive/disabled
    fake.files["/etc/nftables.conf"] = (b"flush ruleset\n", 0o644)
    fake.service_states["nftables"] = "inactive"
    try:
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.05)
        assert res["action"] == "boot_ok"
        assert ("nftables", "enable") in fake.actions
        assert fake.service_states["nftables"] == "active"
        assert fake.nftables_loaded is True
    finally:
        store.close()


def test_boot_single_health_failure_preserves_saved_config_and_recovers(tmp_path):
    store, fake, paths, mgr = _make_manager(tmp_path)
    try:
        async def setup_custom():
            res = await mgr.apply(
                {"profiles": {"router": {"wifi": {"ssid": "PrivateHome", "passphrase": "SuperSecretPassword"}}}},
                complete_setup=True,
                actor="webui:admin",
            )
            await mgr.confirm(res["confirm_token"])
            await mgr.shutdown()

        asyncio.run(setup_custom())
        saved_id = store.get_current().id
        assert store.get_state().setup_completed is True

        # Transient health check failure on first boot attempt must NOT drop to factory defaults
        fake.fail_health_services.add("hostapd")
        with pytest.raises(ApplyError):
            boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.05, max_boot_failures=3)

        assert store.get_current().id == saved_id
        assert store.get_state().lkg_snapshot_id == saved_id
        assert store.get_state().setup_completed is True
        assert store.get_state().boot_failures == 1

        # Next restart (after transient issue clears) boots straight into the saved config
        fake.fail_health_services.clear()
        ok = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.05, max_boot_failures=3)
        assert ok["action"] == "boot_ok"
        assert ok["version"] == saved_id
        assert store.get_state().setup_completed is True
        assert store.get_state().boot_failures == 0
        assert b"ssid=PrivateHome" in fake.files["/etc/hostapd/hostapd.conf"][0]
    finally:
        store.close()


def test_boot_exhausted_failures_fallback_restores_saved_lkg_on_next_boot(tmp_path):
    store, fake, paths, mgr = _make_manager(tmp_path)
    try:
        async def setup_custom():
            res = await mgr.apply(
                {"profiles": {"router": {"wifi": {"ssid": "OfficeNet", "passphrase": "OfficeStrongPass"}}}},
                complete_setup=True,
                actor="webui:admin",
            )
            await mgr.confirm(res["confirm_token"])
            await mgr.shutdown()

        asyncio.run(setup_custom())
        saved_id = store.get_current().id

        # Simulate a failure that affects only the saved config (e.g. saved 5GHz/bridge config fails, defaults succeed)
        orig_is_active = fake.is_service_active

        def fail_custom_only(unit: str) -> bool:
            hostapd = fake.files.get("/etc/hostapd/hostapd.conf", (b"", 0))[0]
            if unit == "hostapd" and b"ssid=OfficeNet" in hostapd:
                return False
            return orig_is_active(unit)

        fake.is_service_active = fail_custom_only

        # Attempts 1 and 2 fail without dropping to defaults
        for expected_failures in (1, 2):
            with pytest.raises(ApplyError):
                boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.02, max_boot_failures=3)
            assert store.get_current().id == saved_id
            assert store.get_state().boot_failures == expected_failures

        # Attempt 3 falls back to defaults while preserving LKG and boot_recovery metadata
        fb = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.02, max_boot_failures=3)
        assert fb["action"] == "boot_fallback_default"
        assert store.get_state().lkg_snapshot_id == saved_id
        assert store.get_state().boot_recovery is not None
        assert store.get_state().boot_recovery.restore_snapshot_id == saved_id
        assert store.get_state().boot_recovery.restore_setup_completed is True

        # On the next reboot after the fault clears, the preserved config is automatically restored
        fake.is_service_active = orig_is_active
        restored = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.02, max_boot_failures=3)
        assert restored["action"] == "boot_ok"
        assert restored["version"] == saved_id
        assert restored.get("restored_from_fallback") is True
        assert store.get_current().id == saved_id
        assert store.get_state().setup_completed is True
        assert store.get_state().boot_recovery is None
        assert b"ssid=OfficeNet" in fake.files["/etc/hostapd/hostapd.conf"][0]
    finally:
        store.close()


def test_failed_auto_rollback_blocks_confirm_and_retries_until_restored(tmp_path):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.05)
    mgr = ConfigManager(
        store,
        fake,
        paths=paths,
        default_doc=DEFAULT,
        dfs_startup_timeout=1.0,
        dfs_poll_interval=0.01,
        confirm_timeout_override=0.04,
        health_timeout=0.02,
        rollback_retry_interval=0.15,
        rollback_retry_max_interval=0.30,
    )
    try:
        async def scenario():
            v1 = store.get_current().id
            res = await mgr.apply({"profiles": {"router": {"wifi": {"ssid": "TemporaryBad"}}}})
            assert res["status"] == "pending_confirm"
            token = res["confirm_token"]

            # Make rollback health check fail initially (after old files are already written back to disk)
            fake.fail_health_services.add("hostapd")
            for _ in range(40):
                if mgr.apply_state == "failed":
                    break
                await asyncio.sleep(0.01)

            # Rollback was attempted and failed; files on disk already reverted to old SSID
            assert mgr.apply_state == "failed"
            assert store.get_state().pending is not None
            assert store.get_state().pending.rollback_attempted is True
            assert b"ssid=RPi-Router-Setup" in fake.files["/etc/hostapd/hostapd.conf"][0]

            # Confirm MUST be rejected so the bad config cannot be committed as current/LKG
            with pytest.raises(NoPendingConfirmError):
                await mgr.confirm(token)
            assert store.get_state().lkg_snapshot_id == v1

            # Once the transient fault clears, the retry loop completes the rollback cleanly
            fake.fail_health_services.clear()
            for _ in range(50):
                if store.get_state().pending is None:
                    break
                await asyncio.sleep(0.02)

            assert store.get_state().pending is None
            assert store.get_current().id == v1
            assert mgr.apply_state == "idle"
            assert b"ssid=RPi-Router-Setup" in fake.files["/etc/hostapd/hostapd.conf"][0]
            await mgr.shutdown()

        asyncio.run(scenario())
    finally:
        store.close()


IOT_ON = {"profiles": {"router": {"iot": IOT}}}


def _with_iot(tmp_path, **kwargs):
    """A manager with the IoT segment enabled and confirmed."""
    store, fake, paths, mgr = _make_manager(tmp_path, **kwargs)

    async def enable():
        res = await mgr.apply(IOT_ON)
        await mgr.confirm(res["confirm_token"])

    asyncio.run(enable())
    return store, fake, paths, mgr


@pytest.mark.parametrize("patch", [{"profiles": {"router": {"iot": {"enabled": False}}}}, {"active_mode": "bridge"}])
def test_leaving_iot_turns_wifi_isolation_off(tmp_path, patch):
    store, fake, _, mgr = _with_iot(tmp_path)
    try:
        assert fake.wifi_isolation is True

        async def leave():
            await mgr.apply(patch)
            await mgr.shutdown()

        asyncio.run(leave())
        assert ("wifi-isolation", "off") in fake.actions
        assert fake.wifi_isolation is False
    finally:
        store.close()


PHONE = "ee:d0:78:0e:c8:3f"
FORWARD = {"profiles": {"router": {"port_forwards": [
    {"protocol": "tcp", "external_port": 8080, "internal_ip": "192.168.10.20"},
]}}}


def test_sets_are_refilled_after_nftables_reload(tmp_path):
    store, fake, _, mgr = _with_iot(tmp_path)
    fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    try:
        fake.actions.clear()
        assert asyncio.run(mgr.apply(FORWARD))["status"] == "committed"
        assert ("nftables", "reload") in fake.actions and ("hostapd", "restart") not in fake.actions
        assert fake.segments.main == {PHONE}
    finally:
        store.close()


def test_a_failed_device_list_does_not_fail_the_apply(tmp_path):
    store, fake, _, mgr = _with_iot(tmp_path)

    def broken():
        raise AdapterError("hostapd_cli failed")

    fake.read_ap_stations = broken
    try:
        assert asyncio.run(mgr.apply(FORWARD))["status"] == "committed"  # the watcher tries again
    finally:
        store.close()


def test_hosts_file_exists_before_dnsmasq_starts(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    try:
        fake.actions.clear()

        async def enable():
            await mgr.apply(IOT_ON)
            await mgr.shutdown()

        asyncio.run(enable())
        assert fake.actions.index(("iot-hosts", "write")) < fake.actions.index(("dnsmasq", "restart"))
    finally:
        store.close()


def test_iot_apply_fails_and_rolls_back_when_the_firmware_ignores_it(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)
    fake.fail_health_isolation = True
    fake.fail_on_action[("wifi-isolation", "off")] = "Operation not supported"  # must not stop the rollback
    try:
        with pytest.raises(ApplyError) as caught:
            asyncio.run(mgr.apply(IOT_ON))
        assert caught.value.rolled_back is True
        assert "Wi-Fi client isolation is not active" in str(caught.value)
        assert fake.segments is None
        assert b"wpa_passphrase=" in fake.files["/etc/hostapd/hostapd.conf"][0]
    finally:
        store.close()


def test_rollback_refills_the_sets(tmp_path):
    store, fake, _, mgr = _with_iot(tmp_path)
    fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    fake.fail_health_dhcp = True
    try:
        with pytest.raises(ApplyError) as caught:
            asyncio.run(mgr.apply(FORWARD))
        assert caught.value.rolled_back is True
        assert fake.segments.main == {PHONE}
    finally:
        store.close()


def test_iot_health_needs_both_addresses(tmp_path):
    store, fake, _, mgr = _with_iot(tmp_path)
    try:
        health_check(iot_router(), fake, timeout=0)
        fake.interface_ips["wlan0"].remove(("192.168.20.1", 24))
        with pytest.raises(AdapterError, match="192.168.20.1"):
            health_check(iot_router(), fake, timeout=0)
    finally:
        store.close()


def test_boot_turns_iot_off_instead_of_resetting_when_the_chip_refuses_isolation(tmp_path):
    store, fake, paths, mgr = _make_manager(tmp_path)
    try:
        async def enable():
            res = await mgr.apply({"profiles": {"router": {"iot": IOT, "wifi": {"ssid": "Home"}}}}, complete_setup=True)
            await mgr.confirm(res["confirm_token"])

        asyncio.run(enable())
        fake.fail_health_isolation = True  # for example after a firmware update
        for _ in range(2):  # the saved settings get the usual retries first
            with pytest.raises(ApplyError):
                boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.02)
            assert store.get_current().document["profiles"]["router"]["iot"]["enabled"] is True
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.02)
        assert res["action"] == "boot_iot_disabled"
        assert store.get_state().boot_failures == 0
        profile = store.get_current().document["profiles"]["router"]
        assert profile["wifi"]["ssid"] == "Home"
        assert profile["iot"] == dict(IOT, enabled=False, lease_time="12h", allow_device_to_device=False)  # the password is kept
        assert store.get_state().setup_completed is True
        assert "/etc/hostapd/hostapd.wpa_psk" not in fake.files  # IoT devices cannot join at all
        status = mgr.get_status()
        assert any("IoT isolation was turned off" in w for w in status["warnings"])

        fake.fail_health_isolation = False
        assert boot_recover(store, fake, paths=paths, default_doc=DEFAULT)["action"] == "boot_ok"
    finally:
        store.close()


def test_boot_turns_iot_off_when_hostapd_cannot_start_with_isolation(tmp_path):
    """The real failure: brcm.py exits 1 in ExecStartPost, so systemd reports hostapd as failed."""
    store, fake, paths, mgr = _with_iot(tmp_path)
    real = fake.service_action

    def service_action(unit, verb):
        if unit == "hostapd" and "/etc/systemd/system/hostapd.service.d/wifi-isolation.conf" in fake.files:
            raise AdapterError("command systemctl restart hostapd exited 1: Job for hostapd.service failed")
        real(unit, verb)

    fake.service_action = service_action
    fake.fail_on_action[("wifi-isolation", "on")] = "Operation not supported"
    try:
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, max_boot_failures=1)
        assert res["action"] == "boot_iot_disabled"
    finally:
        store.close()


def test_a_short_boot_problem_does_not_turn_iot_off(tmp_path):
    store, fake, paths, mgr = _with_iot(tmp_path)
    version = store.get_current().id
    real, calls = fake.service_action, []

    def service_action(unit, verb):
        calls.append(unit)
        if len(calls) == 1:
            raise AdapterError("hostapd was slow")
        real(unit, verb)

    fake.service_action = service_action
    try:
        with pytest.raises(ApplyError):  # systemd starts the manager again
            boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT)
        assert res["action"] == "boot_ok" and res["version"] == version
        assert store.get_current().document["profiles"]["router"]["iot"]["enabled"] is True
    finally:
        store.close()


def test_iot_stays_in_the_saved_settings_when_the_chip_is_fine(tmp_path):
    """Other failures keep the web-ui behaviour: emergency defaults now, the saved settings on a later boot."""
    store, fake, paths, mgr = _with_iot(tmp_path)
    version, real = store.get_current().id, fake.is_service_active

    def iot_config_fails(unit):
        return not (unit == "hostapd" and "/etc/hostapd/hostapd.wpa_psk" in fake.files) and real(unit)

    fake.is_service_active = iot_config_fails
    kwargs = dict(paths=paths, default_doc=DEFAULT, health_timeout=0.02, max_boot_failures=1)
    try:
        assert boot_recover(store, fake, **kwargs)["action"] == "boot_fallback_default"
        fake.is_service_active = real
        res = boot_recover(store, fake, **kwargs)
        assert res["action"] == "boot_ok" and res["version"] == version
        assert fake.wifi_isolation is True
    finally:
        store.close()


def test_the_boot_check_of_the_chip_leaves_isolation_off(tmp_path):
    """The emergency defaults have no IoT, so nothing later would turn it off again."""
    store, fake, paths, mgr = _make_manager(tmp_path)
    real = fake.is_service_active

    def only_defaults_work(unit):
        conf = fake.files.get("/etc/hostapd/hostapd.conf", (b"", 0))[0]
        return not (unit == "hostapd" and b"ssid=RPi-Router-Setup" not in conf) and real(unit)

    fake.is_service_active = only_defaults_work
    try:
        store.record_committed(router(wifi={"ssid": "Old"}), {}, set_lkg=True)
        store.record_committed(router(iot=IOT, wifi={"ssid": "New"}), {}, set_lkg=False)
        res = boot_recover(store, fake, paths=paths, default_doc=DEFAULT, health_timeout=0.02, max_boot_failures=1)
        assert res["action"] == "boot_fallback_default"
        assert fake.wifi_isolation is False
    finally:
        store.close()


def test_watcher_follows_the_restored_settings_while_a_rollback_is_retried(tmp_path):
    store, fake, _, mgr = _make_manager(tmp_path)

    async def failed_rollback():
        await mgr.apply(IOT_ON)
        fake.fail_health_services.add("hostapd")
        with pytest.raises(ApplyError):
            await mgr.rollback()
        await mgr.shutdown()

    try:
        asyncio.run(failed_rollback())
        assert store.get_state().pending.rollback_attempted is True
        assert fake.wifi_isolation is False
        mgr.segment_step()
        assert fake.wifi_isolation is False
    finally:
        store.close()


def test_boot_failure_without_iot_still_falls_back_to_defaults(tmp_path):
    store, fake, paths, mgr = _make_manager(tmp_path)
    try:
        store.record_committed(router(lan={"address": "192.168.10.0"}), {}, set_lkg=True)
        assert boot_recover(store, fake, paths=paths, default_doc=DEFAULT)["action"] == "boot_fallback_default"
    finally:
        store.close()
