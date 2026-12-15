"""Boot-time recovery and factory-reset flag handling."""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

from ..adapters.base import AdapterError, SystemAdapter
from ..core.document import load_json
from ..core.files import BY_PATH
from ..core.migrate import migrate
from ..core.plan import make_plan
from ..core.validate import validate
from ..errors import ApplyError, ConfigError
from ..paths import Paths, reset_web_auth_file
from ..storage.store import BootRecovery, ConfigStore
from .apply import execute_plan

LOG = logging.getLogger("manager.boot")

IOT_DISABLED_REASON = "the Wi-Fi chip refused client isolation at boot"

DEFAULT_MAX_BOOT_FAILURES = 3


@dataclass(frozen=True)
class _BootAttempt:
    hashes: Optional[Dict[str, str]]
    invalid_config: bool = False
    error: Optional[str] = None


def _without_iot(doc: dict) -> Optional[dict]:
    """The same settings with the IoT segment off, or None when it is not in use."""
    if doc.get("active_mode") != "router" or not doc["profiles"]["router"].get("iot", {}).get("enabled"):
        return None
    changed = copy.deepcopy(doc)
    changed["profiles"]["router"]["iot"]["enabled"] = False
    return changed


def _chip_can_isolate(adapter: SystemAdapter) -> bool:
    """Ask the chip directly: a failed apply looks the same as any other hostapd start problem."""
    try:
        adapter.set_wifi_isolation(True)
        return adapter.is_wifi_isolation_enforced()
    except AdapterError as exc:
        LOG.error("the Wi-Fi chip refused client isolation: %s", exc)
        return False
    finally:
        # Whatever is applied next has no IoT segment, and its plan may not know that this is on.
        try:
            adapter.set_wifi_isolation(False)
        except AdapterError as exc:
            LOG.warning("could not turn Wi-Fi client isolation off: %s", exc)


def _try_apply_on_boot(
    doc: dict,
    adapter: SystemAdapter,
    *,
    dfs_startup_timeout: float,
    dfs_poll_interval: float,
    health_timeout: float,
) -> _BootAttempt:
    try:
        migrated = migrate(doc)
    except ConfigError as exc:
        LOG.error("boot candidate migration failed: %s", exc)
        return _BootAttempt(hashes=None, invalid_config=True, error=str(exc))
    problems = validate(migrated, adapter.read_capabilities())
    if problems:
        msg = "; ".join(str(p) for p in problems)
        LOG.error("boot candidate invalid: %s", msg)
        return _BootAttempt(hashes=None, invalid_config=True, error=msg)
    # Mark every managed file currently on disk as stale so required files are rewritten
    # and leftover files from an interrupted mode switch are removed cleanly.
    # force_enable=True ensures systemd units (such as nftables) are enabled and started
    # even when a package-shipped config file already exists on a fresh OS image.
    on_disk = adapter.read_files(BY_PATH.keys())
    stale_applied = {path: "" for path in on_disk}
    plan = make_plan(migrated, stale_applied, None, force_enable=True)
    try:
        applied_hashes = execute_plan(
            migrated,
            plan,
            adapter,
            previous_doc=None,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
            health_timeout=health_timeout,
        )
        return _BootAttempt(hashes=applied_hashes)
    except ApplyError as exc:
        LOG.error("boot candidate apply failed at %s: %s", exc.stage, exc)
        return _BootAttempt(hashes=None, invalid_config=False, error=str(exc))


def boot_recover(
    store: ConfigStore,
    adapter: SystemAdapter,
    *,
    paths: Optional[Paths] = None,
    default_doc: Optional[dict] = None,
    dfs_startup_timeout: float = 90.0,
    dfs_poll_interval: float = 0.2,
    health_timeout: float = 5.0,
    max_boot_failures: int = DEFAULT_MAX_BOOT_FAILURES,
) -> Dict[str, Any]:
    """Run once at boot before serving IPC: handle reset flag, pending rollback, and fallback."""
    resolved = paths or Paths.resolve()
    defaults = default_doc if default_doc is not None else load_json(resolved.default_config)
    store.ensure_initialized(defaults)

    # 1. SD card factory-reset flag takes highest priority
    if resolved.reset_flag.exists():
        LOG.warning("factory-reset flag found at %s; resetting to defaults", resolved.reset_flag)
        try:
            resolved.reset_flag.unlink()
        except OSError as exc:
            LOG.warning("could not remove factory-reset flag %s: %s", resolved.reset_flag, exc)
        attempt = _try_apply_on_boot(
            defaults,
            adapter,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
            health_timeout=health_timeout,
        )
        if attempt.hashes is None:
            store.append_audit("boot_reset", "failed", actor="boot", reason="factory-reset flag")
            raise ApplyError("factory reset on boot failed", stage="boot_reset", rolled_back=False)
        auth_reset = reset_web_auth_file(resolved.web_auth_file)
        snap = store.record_committed(
            defaults,
            attempt.hashes,
            actor="boot",
            reason="factory-reset flag",
            set_lkg=True,
            reset_setup=True,
        )
        store.append_audit(
            "boot_reset",
            "reset",
            actor="boot",
            reason="factory-reset flag",
            details={"version": snap.id, "auth_reset": auth_reset},
        )
        return {"action": "boot_reset", "version": snap.id, "mode": snap.active_mode, "auth_reset": auth_reset}

    # 2. Any pending_confirm interrupted by reboot counts as unconfirmed and is rolled back
    state = store.get_state()
    if state.pending is not None:
        LOG.warning(
            "unconfirmed pending change (version %d) found at boot; rolling back to %d",
            state.pending.target_snapshot_id,
            state.pending.previous_snapshot_id,
        )
        prev = store.get_snapshot(state.pending.previous_snapshot_id)
        if prev is not None:
            store.restore_pointer(
                prev.id,
                clear_pending=True,
                setup_completed=state.pending.previous_setup_completed,
            )
            store.append_audit(
                "boot_rollback_pending",
                "rolled_back",
                actor="boot",
                reason="unconfirmed change interrupted by reboot",
                details={"version": prev.id, "abandoned_version": state.pending.target_snapshot_id},
            )
        else:
            store.update_pending(None)
        state = store.get_state()

    # 3. If a previous boot fell back to emergency defaults, try restoring the preserved LKG first
    if state.boot_recovery is not None:
        saved = store.get_snapshot(state.boot_recovery.restore_snapshot_id)
        if saved is not None:
            LOG.info("attempting to restore preserved config version %d after previous boot fallback", saved.id)
            restore_attempt = _try_apply_on_boot(
                saved.document,
                adapter,
                dfs_startup_timeout=dfs_startup_timeout,
                dfs_poll_interval=dfs_poll_interval,
                health_timeout=health_timeout,
            )
            if restore_attempt.hashes is not None:
                store.restore_pointer(
                    saved.id,
                    clear_pending=True,
                    setup_completed=state.boot_recovery.restore_setup_completed,
                    file_hashes=restore_attempt.hashes,
                    clear_recovery=True,
                )
                store.reset_boot_failures()
                store.append_audit(
                    "boot_restore_lkg",
                    "committed",
                    actor="boot",
                    reason="restored saved config after previous emergency fallback",
                    details={"version": saved.id},
                )
                return {
                    "action": "boot_ok",
                    "version": saved.id,
                    "mode": saved.active_mode,
                    "restored_from_fallback": True,
                }
            LOG.warning(
                "preserved config version %d still failed on boot (%s); staying on fallback defaults",
                saved.id,
                restore_attempt.error,
            )

    # 4. Try current -> last-known-good -> bounded retries -> non-destructive default fallback
    current = store.get_current()
    current_attempt = _try_apply_on_boot(
        current.document,
        adapter,
        dfs_startup_timeout=dfs_startup_timeout,
        dfs_poll_interval=dfs_poll_interval,
        health_timeout=health_timeout,
    )
    if current_attempt.hashes is not None:
        store.update_snapshot_hashes(current.id, current_attempt.hashes)
        store.reset_boot_failures()
        store.append_audit("boot", "committed", actor="boot", details={"version": current.id})
        return {"action": "boot_ok", "version": current.id, "mode": current.active_mode}

    lkg = store.get_lkg()
    lkg_invalid = current_attempt.invalid_config
    if lkg is not None and lkg.id != current.id:
        LOG.warning("boot apply of version %d failed; falling back to LKG %d", current.id, lkg.id)
        lkg_attempt = _try_apply_on_boot(
            lkg.document,
            adapter,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
            health_timeout=health_timeout,
        )
        lkg_invalid = lkg_attempt.invalid_config
        if lkg_attempt.hashes is not None:
            store.restore_pointer(lkg.id, clear_pending=True, file_hashes=lkg_attempt.hashes, clear_recovery=True)
            store.reset_boot_failures()
            store.append_audit(
                "boot_fallback_lkg",
                "rolled_back",
                actor="boot",
                reason="current config failed boot health check",
                details={"version": lkg.id, "failed_version": current.id},
            )
            return {"action": "boot_fallback_lkg", "version": lkg.id, "mode": lkg.active_mode}

    # For transient runtime/health failures of a valid saved config, fail and let systemd retry
    # before dropping to factory defaults.
    threshold = max(1, int(max_boot_failures))
    if not lkg_invalid and threshold > 1:
        failures = store.increment_boot_failures()
        if failures < threshold:
            LOG.warning(
                "boot apply of version %d failed (attempt %d/%d); keeping saved config for retry",
                current.id,
                failures,
                threshold,
            )
            store.append_audit(
                "boot",
                "failed",
                actor="boot",
                reason="boot apply failed; retrying before fallback",
                details={
                    "version": current.id,
                    "attempt": failures,
                    "max_attempts": threshold,
                    "error": current_attempt.error,
                },
            )
            raise ApplyError(
                "boot apply failed (attempt %d/%d): %s" % (failures, threshold, current_attempt.error),
                stage="boot",
                rolled_back=False,
            )

    # The IoT segment needs a setting that a firmware or kernel update can break. Losing it must not cost
    # the user the whole configuration. Safe, because without the segment its password stops working.
    reduced = None if current_attempt.invalid_config else _without_iot(migrate(current.document))
    if reduced is not None and not _chip_can_isolate(adapter):
        LOG.warning("boot apply of version %d failed; trying it without the IoT segment", current.id)
        reduced_attempt = _try_apply_on_boot(
            reduced,
            adapter,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
            health_timeout=health_timeout,
        )
        if reduced_attempt.hashes is not None:
            # set_lkg also clears the boot failure counter
            snap = store.record_committed(
                reduced, reduced_attempt.hashes, actor="boot", reason=IOT_DISABLED_REASON, set_lkg=True
            )
            store.append_audit(
                "boot_iot_disabled",
                "committed",
                actor="boot",
                reason=IOT_DISABLED_REASON,
                details={"version": snap.id, "failed_version": current.id},
            )
            return {"action": "boot_iot_disabled", "version": snap.id, "mode": snap.active_mode}

    LOG.warning("falling back to factory defaults on boot after exhausting retries")
    default_attempt = _try_apply_on_boot(
        defaults,
        adapter,
        dfs_startup_timeout=dfs_startup_timeout,
        dfs_poll_interval=dfs_poll_interval,
        health_timeout=health_timeout,
    )
    if default_attempt.hashes is not None:
        preserve_saved = lkg is not None and not lkg_invalid and (state.setup_completed or lkg.document != defaults)
        snap = store.record_committed(
            defaults,
            default_attempt.hashes,
            actor="boot",
            reason="boot fallback to defaults",
            set_lkg=not preserve_saved,
            reset_setup=True,
        )
        store.reset_boot_failures()
        if preserve_saved and lkg is not None:
            store.set_boot_recovery(
                BootRecovery(
                    restore_snapshot_id=lkg.id,
                    restore_setup_completed=state.setup_completed,
                )
            )
        store.append_audit(
            "boot_fallback_default",
            "reset",
            actor="boot",
            reason="saved configs failed boot health check",
            details={"version": snap.id, "preserved_lkg": lkg.id if preserve_saved and lkg else None},
        )
        return {"action": "boot_fallback_default", "version": snap.id, "mode": snap.active_mode}

    store.append_audit("boot", "failed", actor="boot", reason="all boot candidates failed")
    raise ApplyError("all boot candidates failed", stage="boot", rolled_back=False)
