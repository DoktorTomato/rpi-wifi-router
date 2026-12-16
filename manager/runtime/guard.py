"""Async config manager coordinator: locking, commit-confirm guard, history, and reset."""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import secrets
import time
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from ..adapters.base import AdapterError, SystemAdapter
from ..core.document import load_json
from ..core.files import BY_PATH
from ..core.migrate import migrate
from ..core.plan import make_plan
from ..core.validate import validate
from ..errors import (
    ApplyError,
    BusyError,
    ConfigError,
    InvalidTokenError,
    NoPendingConfirmError,
    NotFoundError,
    PendingConfirmError,
    ValidationError,
)
from ..paths import Paths, reset_web_auth_file
from ..storage.secrets import (
    apply_config_input,
    default_passphrase_profiles,
    is_using_default_passphrase,
    mask_secrets,
)
from ..storage.store import ConfigStore, PendingConfirm, Snapshot, format_iso, parse_iso, utc_now
from .apply import execute_plan
from .capabilities import build_capabilities
from ..core.derive import WIRELESS, derive
from .segments import isolation_lock, sync_segments
from .status import collect_status, parse_iw_link
from .wifi_scan import parse_scan

LOG = logging.getLogger("manager.guard")


def _upgrade(doc: dict) -> dict:
    """Snapshots stored before a schema change keep their old version until the next apply."""
    try:
        return migrate(doc)
    except ConfigError:
        return doc


class ConfigManager:
    """High-level async coordinator used by the JSON-RPC daemon and CLI."""

    def __init__(
        self,
        store: ConfigStore,
        adapter: SystemAdapter,
        *,
        paths: Optional[Paths] = None,
        default_doc: Optional[dict] = None,
        dfs_startup_timeout: float = 90.0,
        dfs_poll_interval: float = 0.2,
        confirm_timeout_override: Optional[float] = None,
        health_timeout: float = 5.0,
        rollback_retry_interval: float = 5.0,
        rollback_retry_max_interval: float = 30.0,
        uplink_check_interval: float = 30.0,
        uplink_down_grace: float = 180.0,
        segment_interval: float = 5.0,
    ):
        self.store = store
        self.adapter = adapter
        self.paths = paths or Paths.resolve()
        self.default_doc = default_doc if default_doc is not None else load_json(self.paths.default_config)
        self.dfs_startup_timeout = dfs_startup_timeout
        self.dfs_poll_interval = dfs_poll_interval
        self.confirm_timeout_override = confirm_timeout_override
        self.health_timeout = health_timeout
        self.rollback_retry_interval = max(0.01, float(rollback_retry_interval))
        self.rollback_retry_max_interval = max(self.rollback_retry_interval, float(rollback_retry_max_interval))
        self.uplink_check_interval = uplink_check_interval
        self.uplink_down_grace = uplink_down_grace
        self.segment_interval = segment_interval

        self.store.ensure_initialized(self.default_doc)
        self._lock = asyncio.Lock()
        self._confirm_task: Optional[asyncio.Task] = None
        self._confirm_deadline: Optional[float] = None
        initial_pending = self.store.get_state().pending
        if initial_pending is None:
            self.apply_state: str = "idle"
        elif initial_pending.rollback_attempted:
            self.apply_state = "failed"
        else:
            self.apply_state = "pending_confirm"
        self._uplink_task: Optional[asyncio.Task] = None
        self._segment_task: Optional[asyncio.Task] = None

    def _acquire_exclusive(self) -> None:
        if self._lock.locked():
            raise BusyError()

    def _cancel_timer(self) -> None:
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()
        self._confirm_task = None

    async def shutdown(self) -> None:
        self._cancel_timer()
        for task in (self._uplink_task, self._segment_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._uplink_task = self._segment_task = None

    # --- Station uplink watchdog ---
    #
    # After a few failed handshakes (wrong password, or an upstream router that is rebooting) NetworkManager
    # marks the uplink as "missing secrets" and stops autoconnecting until the settings change. Without
    # this watchdog, a router restart could leave the Pi offline until someone reboots it.

    def uplink_watchdog_step(self, down_since: Optional[float], *, now: float) -> Optional[float]:
        """One check. Returns when the uplink went down (None while connected or not in station mode)."""
        if _upgrade(self.store.get_current().document)["active_mode"] != "station":
            return None
        if self._lock.locked():
            return down_since  # an apply, rollback or scan is changing the network right now
        if parse_iw_link(self.adapter.read_iw_link(WIRELESS))["connected"]:
            return None
        if down_since is None:
            return now
        if now - down_since < self.uplink_down_grace:
            return down_since
        LOG.warning("station uplink down for %ds; asking NetworkManager to reconnect", now - down_since)
        self.adapter.reconnect_uplink()
        return now

    def start_uplink_watchdog(self) -> None:
        if self._uplink_task is not None and not self._uplink_task.done():
            return

        async def _watch() -> None:
            down_since: Optional[float] = None
            while True:
                await asyncio.sleep(self.uplink_check_interval)
                try:
                    down_since = await asyncio.to_thread(
                        self.uplink_watchdog_step, down_since, now=time.monotonic()
                    )
                except Exception:  # never let one failed probe stop the watchdog
                    LOG.exception("uplink watchdog check failed")

        self._uplink_task = asyncio.create_task(_watch())

    # --- IoT segment watcher ---
    #
    # The firewall blocks every Wi-Fi device until the manager has seen which password it used, so the
    # device list is followed all the time. hostapd events only make it faster; the interval is what
    # guarantees that a missed event is repaired.

    def segment_step(self) -> None:
        """One pass: sync the device sets, then check that the Wi-Fi chip still isolates clients."""
        try:
            sync_segments(self.adapter)
        except AdapterError as exc:
            LOG.warning("could not sync Wi-Fi segments: %s", exc)
        with isolation_lock:
            if self._lock.locked():
                return  # an apply or rollback is changing the same setting right now
            snapshot = self.store.get_current()
            pending = self.store.get_state().pending
            if pending is not None and pending.rollback_attempted:
                # A failed rollback is being retried: the previous settings are already on disk, although
                # the store still points at the rejected ones.
                snapshot = self.store.get_snapshot(pending.previous_snapshot_id)
            if snapshot is None or not derive(_upgrade(snapshot.document))["iot"]:
                return
            if not self.adapter.is_wifi_isolation_enforced():
                LOG.warning("Wi-Fi client isolation was lost; turning it on again")
                self.adapter.set_wifi_isolation(True)
            elif not self.adapter.is_arp_offload_off():
                # Expected once after every AP start: the driver resets it. Isolation itself is not affected,
                # but main devices cannot find each other through proxy ARP until it is off.
                LOG.info("the Wi-Fi driver turned ARP offload on; turning it off again")
                self.adapter.set_wifi_isolation(True)

    def start_segment_watcher(self) -> None:
        if self._segment_task is not None and not self._segment_task.done():
            return

        async def _watch() -> None:
            while True:
                try:
                    await asyncio.to_thread(self.adapter.wait_ap_event, self.segment_interval)
                    await asyncio.to_thread(self.segment_step)
                except Exception:  # never let one failed pass stop the watcher
                    LOG.exception("IoT segment check failed")
                    await asyncio.sleep(self.segment_interval)

        self._segment_task = asyncio.create_task(_watch())

    def _prepare_document(self, current_doc: dict, payload: Any, *, replace: bool) -> dict:
        # Upgrade before merging: a new-format patch on an old document could leave a partial section.
        candidate = apply_config_input(_upgrade(current_doc), payload, replace=replace)
        try:
            migrated = migrate(candidate)
        except ConfigError as exc:
            raise ValidationError(exc.problems) from exc
        problems = validate(migrated, self.adapter.read_capabilities())
        if problems:
            raise ValidationError(problems)
        return migrated

    def _schedule_confirm_timer(self, token: str, delay_seconds: float) -> None:
        self._cancel_timer()
        self._confirm_deadline = time.monotonic() + max(0.0, delay_seconds)

        async def _timer() -> None:
            try:
                await asyncio.sleep(max(0.0, delay_seconds))
                retry_delay = self.rollback_retry_interval
                while True:
                    try:
                        done = await self._auto_rollback(token)
                        if done:
                            return
                    except Exception:
                        LOG.exception(
                            "auto-rollback failed for token=%s; retrying in %.2fs",
                            token[:8],
                            retry_delay,
                        )
                    state = self.store.get_state()
                    if state.pending is None or state.pending.token != token:
                        return
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(retry_delay * 2.0, self.rollback_retry_max_interval)
            except asyncio.CancelledError:
                return

        self._confirm_task = asyncio.create_task(_timer())

    def _schedule_rollback_retry(self, token: str) -> None:
        self._cancel_timer()
        self._confirm_deadline = time.monotonic()

        async def _retry_loop() -> None:
            try:
                retry_delay = self.rollback_retry_interval
                while True:
                    await asyncio.sleep(retry_delay)
                    state = self.store.get_state()
                    if state.pending is None or state.pending.token != token:
                        return
                    try:
                        done = await self._auto_rollback(token)
                        if done:
                            return
                    except Exception:
                        LOG.exception(
                            "rollback retry failed for token=%s; retrying in %.2fs",
                            token[:8],
                            retry_delay,
                        )
                    retry_delay = min(retry_delay * 2.0, self.rollback_retry_max_interval)
            except asyncio.CancelledError:
                return

        self._confirm_task = asyncio.create_task(_retry_loop())

    async def _auto_rollback(self, token: str) -> bool:
        async with self._lock:
            state = self.store.get_state()
            if state.pending is None or state.pending.token != token:
                return True
            LOG.warning("confirm timeout reached for version=%d; rolling back", state.pending.target_snapshot_id)
            await self._rollback_pending_locked(
                state.pending,
                action="auto_rollback",
                actor="system",
                reason="confirm timeout expired",
            )
            return True

    async def _rollback_pending_locked(
        self,
        pending: PendingConfirm,
        *,
        action: str,
        actor: Optional[str],
        reason: Optional[str],
    ) -> Snapshot:
        was_retry = pending.rollback_attempted
        if not pending.rollback_attempted:
            pending = dataclasses.replace(pending, rollback_attempted=True)
            self.store.update_pending(pending)

        self.apply_state = "rolling_back"
        current = self.store.get_current()
        previous = self.store.get_snapshot(pending.previous_snapshot_id)
        if previous is None:
            self.apply_state = "failed"
            raise ApplyError("previous snapshot %d missing" % pending.previous_snapshot_id, stage="rollback")

        prev_doc = migrate(previous.document)
        if was_retry:
            on_disk = self.adapter.read_files(BY_PATH.keys())
            stale_applied = {path: "" for path in on_disk}
            rollback_plan = make_plan(prev_doc, stale_applied, None, force_enable=True)
        else:
            rollback_plan = make_plan(prev_doc, current.file_hashes, _upgrade(current.document))
        try:
            restored_hashes = await asyncio.to_thread(
                execute_plan,
                prev_doc,
                rollback_plan,
                self.adapter,
                previous_doc=None,
                dfs_startup_timeout=self.dfs_startup_timeout,
                dfs_poll_interval=self.dfs_poll_interval,
                health_timeout=self.health_timeout,
            )
        except ApplyError:
            self.apply_state = "failed"
            self.store.append_audit(
                action,
                "failed",
                actor=actor,
                reason=reason,
                details={"target_version": previous.id},
            )
            raise

        restored = self.store.restore_pointer(
            previous.id,
            clear_pending=True,
            setup_completed=pending.previous_setup_completed,
            file_hashes=restored_hashes,
        )
        self._confirm_deadline = None
        self.apply_state = "idle"
        self.store.append_audit(
            action,
            "rolled_back",
            actor=actor,
            reason=reason,
            details={"version": restored.id, "from_version": current.id},
        )
        return restored

    # --- Read-only methods (side-effect free, run concurrently) ---

    def get_config(self) -> Dict[str, Any]:
        current = self.store.get_current()
        state = self.store.get_state()
        document = _upgrade(current.document)
        using_default = is_using_default_passphrase(document, self.default_doc)
        default_profiles = default_passphrase_profiles(document, self.default_doc)
        return {
            "version": current.id,
            "config": mask_secrets(document),
            "setup_completed": state.setup_completed,
            "using_default_passphrase": using_default,
            "default_passphrase_profiles": default_profiles,
            "needs_setup": (not state.setup_completed) or using_default,
        }

    def validate_patch(self, patch: Any, *, replace: bool = False) -> Dict[str, Any]:
        current = self.store.get_current()
        try:
            migrated = self._prepare_document(current.document, patch, replace=replace)
        except ValidationError as exc:
            return {
                "valid": False,
                "problems": [p.to_dict() for p in exc.problems],
                "changed": False,
                "risky": [],
                "waits_for_dfs": False,
            }
        prev_doc = _upgrade(current.document) if current.file_hashes else None
        plan = make_plan(migrated, current.file_hashes, prev_doc)
        return {
            "valid": True,
            "problems": [],
            "changed": not plan.empty,
            "risky": list(plan.risky),
            "waits_for_dfs": plan.waits_for_dfs,
        }

    def list_history(self, *, limit: int = 10) -> Dict[str, Any]:
        return {"snapshots": [s.to_dict() for s in self.store.list_snapshots(limit=limit)]}

    def get_history(self, snapshot_id: int) -> Dict[str, Any]:
        snap = self.store.get_snapshot(snapshot_id)
        if snap is None:
            raise NotFoundError("Snapshot %d not found" % snapshot_id)
        state = self.store.get_state()
        return {
            "id": snap.id,
            "created_at": snap.created_at,
            "active_mode": snap.active_mode,
            "is_current": snap.id == state.current_snapshot_id,
            "is_lkg": snap.id == state.lkg_snapshot_id,
            "actor": snap.actor,
            "reason": snap.reason,
            "config": mask_secrets(_upgrade(snap.document)),
        }

    def list_audit(self, *, limit: int = 50) -> Dict[str, Any]:
        return {"entries": [e.to_dict() for e in self.store.list_audit(limit=limit)]}

    def get_capabilities(self, *, country: Optional[str] = None) -> Dict[str, Any]:
        current = self.store.get_current()
        target_country = country or str((_upgrade(current.document).get("shared") or {}).get("country", "UA"))
        return build_capabilities(self.adapter.read_capabilities(), target_country)

    def get_status(self) -> Dict[str, Any]:
        current = self.store.get_current()
        state = self.store.get_state()
        return collect_status(
            current=dataclasses.replace(current, document=_upgrade(current.document)),
            default_doc=self.default_doc,
            setup_completed=state.setup_completed,
            apply_state=self.apply_state,
            pending=state.pending,
            adapter=self.adapter,
        )

    async def scan_wifi(self) -> Dict[str, Any]:
        """Nearby Wi-Fi networks for the station uplink picker. Exclusive: it touches the radio."""
        self._acquire_exclusive()
        async with self._lock:
            station_mode = _upgrade(self.store.get_current().document)["active_mode"] == "station"
            raw = await asyncio.to_thread(self.adapter.scan_wifi_raw, temporary_interface=not station_mode)
            return {"networks": parse_scan(raw)}

    # --- Mutating methods (serialized via lock) ---

    async def apply(
        self,
        patch: Any,
        *,
        replace: bool = False,
        complete_setup: bool = False,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        audit_action: str = "apply",
    ) -> Dict[str, Any]:
        self._acquire_exclusive()
        async with self._lock:
            state = self.store.get_state()
            if state.pending is not None:
                raise PendingConfirmError()

            current = self.store.get_current()
            self.apply_state = "validating"
            try:
                migrated = self._prepare_document(current.document, patch, replace=replace)
            except ValidationError:
                self.apply_state = "idle"
                raise

            self.apply_state = "rendering"
            current_doc = _upgrade(current.document)
            prev_doc = current_doc if current.file_hashes else None
            plan = make_plan(migrated, current.file_hashes, prev_doc)

            if plan.empty:
                if complete_setup and not state.setup_completed:
                    self.store.set_setup_completed(True)
                # Even if active files didn't change, an inactive profile might have changed!
                if migrated != current_doc:
                    snap = self.store.record_committed(
                        migrated,
                        current.file_hashes,
                        actor=actor,
                        reason=reason,
                        set_lkg=True,
                        complete_setup=complete_setup,
                    )
                    self.store.append_audit(
                        audit_action,
                        "committed",
                        actor=actor,
                        reason=reason,
                        details={"version": snap.id, "inactive_profile_only": True},
                    )
                    self.apply_state = "idle"
                    return {
                        "status": "committed",
                        "version": snap.id,
                        "risky": [],
                        "waits_for_dfs": False,
                        "confirm_token": None,
                        "expires_at": None,
                        "remaining_seconds": None,
                    }
                self.apply_state = "idle"
                return {
                    "status": "no_changes",
                    "version": current.id,
                    "risky": [],
                    "waits_for_dfs": False,
                    "confirm_token": None,
                    "expires_at": None,
                    "remaining_seconds": None,
                }

            self.apply_state = "applying"
            try:
                new_hashes = await asyncio.to_thread(
                    execute_plan,
                    migrated,
                    plan,
                    self.adapter,
                    previous_doc=prev_doc,
                    dfs_startup_timeout=self.dfs_startup_timeout,
                    dfs_poll_interval=self.dfs_poll_interval,
                    health_timeout=self.health_timeout,
                )
            except ApplyError as exc:
                self.apply_state = "idle" if exc.rolled_back else "failed"
                self.store.append_audit(
                    audit_action,
                    "failed",
                    actor=actor,
                    reason=reason,
                    details={"stage": exc.stage, "rolled_back": exc.rolled_back, "error": str(exc)},
                )
                raise

            if plan.risky:
                timeout_s = (
                    float(self.confirm_timeout_override)
                    if self.confirm_timeout_override is not None
                    else float(migrated["shared"]["confirm_timeout"])
                )
                now = utc_now()
                expires = now + timedelta(seconds=timeout_s)
                token = secrets.token_hex(16)
                snap, pending = self.store.record_pending(
                    migrated,
                    new_hashes,
                    token=token,
                    expires_at=format_iso(expires),
                    risky=plan.risky,
                    waits_for_dfs=plan.waits_for_dfs,
                    actor=actor,
                    reason=reason,
                    complete_setup=complete_setup,
                    now=now,
                )
                self.apply_state = "pending_confirm"
                self._schedule_confirm_timer(token, timeout_s)
                self.store.append_audit(
                    audit_action,
                    "pending_confirm",
                    actor=actor,
                    reason=reason,
                    details={"version": snap.id, "risky": list(plan.risky), "waits_for_dfs": plan.waits_for_dfs},
                )
                return {
                    "status": "pending_confirm",
                    "version": snap.id,
                    "risky": list(plan.risky),
                    "waits_for_dfs": plan.waits_for_dfs,
                    "confirm_token": pending.token,
                    "expires_at": pending.expires_at,
                    "remaining_seconds": pending.remaining_seconds(now),
                }

            snap = self.store.record_committed(
                migrated,
                new_hashes,
                actor=actor,
                reason=reason,
                set_lkg=True,
                complete_setup=complete_setup,
            )
            self.apply_state = "idle"
            self.store.append_audit(
                audit_action,
                "committed",
                actor=actor,
                reason=reason,
                details={"version": snap.id, "risky": []},
            )
            return {
                "status": "committed",
                "version": snap.id,
                "risky": [],
                "waits_for_dfs": False,
                "confirm_token": None,
                "expires_at": None,
                "remaining_seconds": None,
            }

    async def confirm(self, token: str, *, actor: Optional[str] = None) -> Dict[str, Any]:
        self._acquire_exclusive()
        async with self._lock:
            state = self.store.get_state()
            if state.pending is None:
                raise NoPendingConfirmError()
            if state.pending.rollback_attempted or self.apply_state != "pending_confirm":
                raise NoPendingConfirmError("Pending change is being rolled back and can no longer be confirmed")
            if self._confirm_deadline is not None and time.monotonic() >= self._confirm_deadline:
                raise NoPendingConfirmError("Confirmation window has expired; rollback is pending")
            if (
                self._confirm_deadline is None
                and state.pending.expires_at is not None
                and utc_now() >= parse_iso(state.pending.expires_at)
            ):
                raise NoPendingConfirmError("Confirmation window has expired; rollback is pending")
            if not secrets.compare_digest(state.pending.token, str(token)):
                raise InvalidTokenError()
            self._cancel_timer()
            self._confirm_deadline = None
            snap = self.store.commit_pending()
            self.apply_state = "idle"
            self.store.append_audit(
                "confirm",
                "committed",
                actor=actor,
                details={"version": snap.id},
            )
            return {"status": "committed", "version": snap.id}

    async def rollback(self, *, actor: Optional[str] = None, reason: Optional[str] = None) -> Dict[str, Any]:
        self._acquire_exclusive()
        async with self._lock:
            state = self.store.get_state()
            if state.pending is None:
                raise NoPendingConfirmError()
            self._cancel_timer()
            try:
                restored = await self._rollback_pending_locked(
                    state.pending,
                    action="rollback",
                    actor=actor,
                    reason=reason,
                )
            except ApplyError:
                self._schedule_rollback_retry(state.pending.token)
                raise
            return {"status": "rolled_back", "version": restored.id}

    async def history_rollback(
        self,
        snapshot_id: int,
        *,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        snap = self.store.get_snapshot(snapshot_id)
        if snap is None:
            raise NotFoundError("Snapshot %d not found" % snapshot_id)
        return await self.apply(
            snap.document,
            replace=True,
            actor=actor,
            reason=reason or ("rollback to snapshot %d" % snapshot_id),
            audit_action="history_rollback",
        )

    async def reset(self, *, actor: Optional[str] = None, reason: Optional[str] = None) -> Dict[str, Any]:
        """Immediate factory reset to default.json (no commit-confirm)."""
        self._acquire_exclusive()
        async with self._lock:
            self._cancel_timer()
            self._confirm_deadline = None
            current = self.store.get_current()
            self.apply_state = "applying"
            plan = make_plan(self.default_doc, current.file_hashes, _upgrade(current.document) if current.file_hashes else None)
            try:
                new_hashes = await asyncio.to_thread(
                    execute_plan,
                    self.default_doc,
                    plan,
                    self.adapter,
                    previous_doc=None,
                    dfs_startup_timeout=self.dfs_startup_timeout,
                    dfs_poll_interval=self.dfs_poll_interval,
                )
            except ApplyError as exc:
                self.apply_state = "failed"
                self.store.append_audit(
                    "reset",
                    "failed",
                    actor=actor,
                    reason=reason,
                    details={"stage": exc.stage, "error": str(exc)},
                )
                raise

            auth_reset = reset_web_auth_file(self.paths.web_auth_file)
            snap = self.store.record_committed(
                self.default_doc,
                new_hashes,
                actor=actor,
                reason=reason or "factory reset",
                set_lkg=True,
                reset_setup=True,
            )
            self.apply_state = "idle"
            self.store.append_audit(
                "reset",
                "reset",
                actor=actor,
                reason=reason or "factory reset",
                details={"version": snap.id, "auth_reset": auth_reset},
            )
            return {"status": "reset", "version": snap.id, "auth_reset": auth_reset}
