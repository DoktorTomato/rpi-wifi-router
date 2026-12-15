from datetime import datetime, timedelta, timezone
from pathlib import Path

from conftest import DEFAULT, bridge, iot_router, router, station
from manager.paths import DEFAULT_DB, DEFAULT_RESET_FLAG, DEFAULT_SOCKET, Paths
from manager.storage.secrets import (
    apply_config_input,
    is_using_default_passphrase,
    mask_secrets,
    strip_masked_markers,
)
from manager.storage.store import ConfigStore, format_iso


def test_paths_defaults_and_state_dir(monkeypatch, tmp_path):
    for var in ("RPI_ROUTER_STATE_DIR", "RPI_ROUTER_SOCKET", "RPI_ROUTER_DB", "RPI_ROUTER_RESET_FLAG"):
        monkeypatch.delenv(var, raising=False)

    default_paths = Paths.resolve()
    assert default_paths.socket == DEFAULT_SOCKET
    assert default_paths.db == DEFAULT_DB
    assert default_paths.reset_flag == DEFAULT_RESET_FLAG

    local = Paths.resolve(state_dir=tmp_path)
    assert local.socket == tmp_path / "manager.sock"
    assert local.db == tmp_path / "state.db"
    assert local.reset_flag == DEFAULT_RESET_FLAG

    monkeypatch.setenv("RPI_ROUTER_SOCKET", str(tmp_path / "custom.sock"))
    env_paths = Paths.resolve(state_dir=tmp_path)
    assert env_paths.socket == tmp_path / "custom.sock"


def test_mask_and_preserve_secrets():
    doc = router(wifi={"passphrase": "super-secret-pass"})
    masked = mask_secrets(doc)

    assert "passphrase" not in masked["profiles"]["router"]["wifi"]
    assert masked["profiles"]["router"]["wifi"]["psk_set"] is True
    assert "passphrase" not in masked["profiles"]["bridge"]["wifi"]
    assert masked["profiles"]["bridge"]["wifi"]["psk_set"] is True
    # Original untouched
    assert doc["profiles"]["router"]["wifi"]["passphrase"] == "super-secret-pass"

    # Merge patch omitting passphrase keeps current secret, even if psk_set echoed back
    patched = apply_config_input(doc, {"profiles": {"router": {"wifi": {"ssid": "Home", "psk_set": True}}}})
    assert patched["profiles"]["router"]["wifi"]["ssid"] == "Home"
    assert patched["profiles"]["router"]["wifi"]["passphrase"] == "super-secret-pass"
    assert "psk_set" not in patched["profiles"]["router"]["wifi"]

    # Full replace using masked copy preserves secrets from current
    masked["profiles"]["router"]["wifi"]["ssid"] = "NewSSID"
    replaced = apply_config_input(doc, masked, replace=True)
    assert replaced["profiles"]["router"]["wifi"]["ssid"] == "NewSSID"
    assert replaced["profiles"]["router"]["wifi"]["passphrase"] == "super-secret-pass"
    assert "psk_set" not in replaced["profiles"]["router"]["wifi"]
    assert strip_masked_markers(masked)["profiles"]["router"]["wifi"].get("psk_set") is None


def test_uplink_passphrase_is_masked_and_preserved():
    doc = station(uplink={"ssid": "Home", "security": "wpa2-psk", "passphrase": "uplink-secret"})
    masked = mask_secrets(doc)
    uplink = masked["profiles"]["station"]["uplink"]
    assert uplink["psk_set"] is True and "passphrase" not in uplink
    assert "uplink-secret" not in str(masked)

    replaced = apply_config_input(doc, masked, replace=True)
    assert replaced["profiles"]["station"]["uplink"]["passphrase"] == "uplink-secret"

    masked["profiles"]["station"]["uplink"]["security"] = "open"
    reopened = apply_config_input(doc, masked, replace=True)
    assert "passphrase" not in reopened["profiles"]["station"]["uplink"]

    merged = apply_config_input(doc, {"profiles": {"station": {"uplink": {"security": "open"}}}})
    assert "passphrase" not in merged["profiles"]["station"]["uplink"]


def test_iot_passphrase_is_masked_and_kept():
    doc = iot_router()
    masked = mask_secrets(doc)["profiles"]["router"]["iot"]
    assert "passphrase" not in masked and masked["psk_set"] is True
    same = apply_config_input(doc, mask_secrets(doc), replace=True)
    assert same["profiles"]["router"]["iot"]["passphrase"] == "iot-passphrase"


def test_is_using_default_passphrase():
    assert is_using_default_passphrase(DEFAULT, DEFAULT) is True
    assert is_using_default_passphrase(router(wifi={"passphrase": "my-custom-pass"}), DEFAULT) is False
    assert is_using_default_passphrase(bridge(), DEFAULT) is True
    assert is_using_default_passphrase(bridge(wifi={"passphrase": "bridge-custom"}), DEFAULT) is False


def test_store_init_and_reopen_persists_state(tmp_path):
    db = tmp_path / "state.db"
    with ConfigStore(db) as store:
        snap1 = store.ensure_initialized(DEFAULT)
        assert snap1.id == 1
        assert store.ensure_initialized(DEFAULT).id == 1  # idempotent
        state = store.get_state()
        assert state.current_snapshot_id == 1
        assert state.lkg_snapshot_id == 1
        assert state.setup_completed is False
        assert state.pending is None

        expires = format_iso(datetime.now(timezone.utc) + timedelta(seconds=60))
        snap2, pending = store.record_pending(
            bridge(),
            {"/etc/hostname": "abc"},
            token="tok-123",
            expires_at=expires,
            risky=("mode",),
            actor="webui:admin",
            reason="try bridge",
            complete_setup=True,
        )
        assert snap2.id == 2
        assert pending.previous_snapshot_id == 1
        assert pending.previous_setup_completed is False

    # Reopen from disk
    with ConfigStore(db) as store:
        state = store.get_state()
        assert state.current_snapshot_id == 2
        assert state.lkg_snapshot_id == 1
        assert state.setup_completed is True
        assert state.pending is not None
        assert state.pending.token == "tok-123"
        assert state.pending.risky == ("mode",)

        committed = store.commit_pending()
        assert committed.id == 2
        state2 = store.get_state()
        assert state2.lkg_snapshot_id == 2
        assert state2.pending is None


def test_store_retention_never_prunes_lkg_or_pending(tmp_path):
    db = tmp_path / "state.db"
    with ConfigStore(db, retention=3) as store:
        lkg = store.ensure_initialized(DEFAULT)
        # Write 5 non-LKG snapshots so snapshot #1 (LKG) would normally be pruned
        for i in range(5):
            store.record_committed(
                router(wifi={"ssid": f"Net-{i}"}),
                {"/etc/hostapd/hostapd.conf": f"hash-{i}"},
                set_lkg=False,
                actor="webui:admin",
            )
        # LKG snapshot #1 must still exist
        assert store.get_snapshot(lkg.id) is not None
        summaries = store.list_snapshots(limit=20)
        ids = [s.id for s in summaries]
        assert lkg.id in ids
        assert len(ids) == 4  # 3 newest + protected LKG #1
        assert summaries[0].is_current is True
        assert any(s.id == lkg.id and s.is_lkg for s in summaries)


def test_store_rollback_pointer_and_audit_log(tmp_path):
    db = tmp_path / "state.db"
    with ConfigStore(db) as store:
        snap1 = store.ensure_initialized(DEFAULT)
        snap2, pending = store.record_pending(
            router(wifi={"ssid": "Changed"}),
            {"/etc/hostapd/hostapd.conf": "h2"},
            token="tok",
            expires_at=None,
            risky=("wifi",),
            waits_for_dfs=True,
            complete_setup=True,
        )
        assert store.get_state().setup_completed is True
        assert snap2.id == 2

        restored = store.restore_pointer(
            pending.previous_snapshot_id,
            clear_pending=True,
            setup_completed=pending.previous_setup_completed,
        )
        assert restored.id == snap1.id
        state = store.get_state()
        assert state.current_snapshot_id == snap1.id
        assert state.pending is None
        assert state.setup_completed is False

        store.append_audit("apply", "pending_confirm", actor="webui:admin", reason="dfs test", details={"version": 2})
        store.append_audit("rollback", "rolled_back", actor="webui:admin", reason="user cancelled", details={"version": 1})
        entries = store.list_audit(limit=10)
        assert len(entries) == 2
        assert entries[0].action == "rollback"
        assert entries[1].action == "apply"
        assert entries[1].details == {"version": 2}
