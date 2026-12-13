"""Boot-time recovery and factory-reset flag handling."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from ..adapters.base import SystemAdapter
from ..core.document import load_json
from ..core.files import BY_PATH
from ..core.migrate import migrate
from ..core.plan import make_plan
from ..core.validate import validate
from ..errors import ApplyError, ConfigError
from ..paths import Paths
from ..storage.store import ConfigStore
from .apply import execute_plan

LOG = logging.getLogger("manager.boot")


def _try_apply_on_boot(
    doc: dict,
    adapter: SystemAdapter,
    *,
    dfs_startup_timeout: float,
    dfs_poll_interval: float,
) -> Optional[Dict[str, str]]:
    try:
        migrated = migrate(doc)
    except ConfigError as exc:
        LOG.error("boot candidate migration failed: %s", exc)
        return None
    problems = validate(migrated, adapter.read_capabilities())
    if problems:
        LOG.error("boot candidate invalid: %s", "; ".join(str(p) for p in problems))
        return None
    # Mark every managed file currently on disk as stale so required files are rewritten
    # and leftover files from an interrupted mode switch are removed cleanly.
    on_disk = adapter.read_files(BY_PATH.keys())
    stale_applied = {path: "" for path in on_disk}
    plan = make_plan(migrated, stale_applied, None)
    try:
        return execute_plan(
            migrated,
            plan,
            adapter,
            previous_doc=None,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
        )
    except ApplyError as exc:
        LOG.error("boot candidate apply failed at %s: %s", exc.stage, exc)
        return None


def boot_recover(
    store: ConfigStore,
    adapter: SystemAdapter,
    *,
    paths: Optional[Paths] = None,
    default_doc: Optional[dict] = None,
    dfs_startup_timeout: float = 90.0,
    dfs_poll_interval: float = 0.2,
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
        hashes = _try_apply_on_boot(
            defaults,
            adapter,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
        )
        if hashes is None:
            store.append_audit("boot_reset", "failed", actor="boot", reason="factory-reset flag")
            raise ApplyError("factory reset on boot failed", stage="boot_reset", rolled_back=False)
        snap = store.record_committed(
            defaults,
            hashes,
            actor="boot",
            reason="factory-reset flag",
            set_lkg=True,
            reset_setup=True,
        )
        store.append_audit("boot_reset", "reset", actor="boot", reason="factory-reset flag", details={"version": snap.id})
        return {"action": "boot_reset", "version": snap.id, "mode": snap.active_mode}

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

    # 3. Try current -> last-known-good -> default.json
    current = store.get_current()
    hashes = _try_apply_on_boot(
        current.document,
        adapter,
        dfs_startup_timeout=dfs_startup_timeout,
        dfs_poll_interval=dfs_poll_interval,
    )
    if hashes is not None:
        store.update_snapshot_hashes(current.id, hashes)
        store.append_audit("boot", "committed", actor="boot", details={"version": current.id})
        return {"action": "boot_ok", "version": current.id, "mode": current.active_mode}

    lkg = store.get_lkg()
    if lkg is not None and lkg.id != current.id:
        LOG.warning("boot apply of version %d failed; falling back to LKG %d", current.id, lkg.id)
        hashes = _try_apply_on_boot(
            lkg.document,
            adapter,
            dfs_startup_timeout=dfs_startup_timeout,
            dfs_poll_interval=dfs_poll_interval,
        )
        if hashes is not None:
            store.restore_pointer(lkg.id, clear_pending=True, file_hashes=hashes)
            store.append_audit(
                "boot_fallback_lkg",
                "rolled_back",
                actor="boot",
                reason="current config failed boot health check",
                details={"version": lkg.id, "failed_version": current.id},
            )
            return {"action": "boot_fallback_lkg", "version": lkg.id, "mode": lkg.active_mode}

    LOG.warning("falling back to factory defaults on boot")
    hashes = _try_apply_on_boot(
        defaults,
        adapter,
        dfs_startup_timeout=dfs_startup_timeout,
        dfs_poll_interval=dfs_poll_interval,
    )
    if hashes is not None:
        snap = store.record_committed(
            defaults,
            hashes,
            actor="boot",
            reason="boot fallback to defaults",
            set_lkg=True,
            reset_setup=True,
        )
        store.append_audit(
            "boot_fallback_default",
            "reset",
            actor="boot",
            reason="saved configs failed boot health check",
            details={"version": snap.id},
        )
        return {"action": "boot_fallback_default", "version": snap.id, "mode": snap.active_mode}

    store.append_audit("boot", "failed", actor="boot", reason="all boot candidates failed")
    raise ApplyError("all boot candidates failed", stage="boot", rolled_back=False)
