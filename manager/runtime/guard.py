"""Async config manager coordinator: locking, commit-confirm guard, history, and reset."""
from __future__ import annotations

import asyncio
import logging
import secrets
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from ..adapters.base import SystemAdapter
from ..core.document import load_json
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
from ..paths import Paths
from ..storage.secrets import apply_config_input, is_using_default_passphrase, mask_secrets
from ..storage.store import ConfigStore, PendingConfirm, Snapshot, format_iso, utc_now
from .apply import execute_plan
from .capabilities import build_capabilities
from .status import collect_status

LOG = logging.getLogger("manager.guard")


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
    ):
        self.store = store
        self.adapter = adapter
        self.paths = paths or Paths.resolve()
        self.default_doc = default_doc if default_doc is not None else load_json(self.paths.default_config)
        self.dfs_startup_timeout = dfs_startup_timeout
        self.dfs_poll_interval = dfs_poll_interval
        self.confirm_timeout_override = confirm_timeout_override
        self.health_timeout = health_timeout

        self.store.ensure_initialized(self.default_doc)
        self._lock = asyncio.Lock()
        self._confirm_task: Optional[asyncio.Task] = None
        self.apply_state: str = "pending_confirm" if self.store.get_state().pending else "idle"

    def _acquire_exclusive(self) -> None:
        if self._lock.locked():
            raise BusyError()

    def _cancel_timer(self) -> None:
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()
        self._confirm_task = None

    async def shutdown(self) -> None:
        self._cancel_timer()

    def _prepare_document(self, current_doc: dict, payload: Any, *, replace: bool) -> dict:
        candidate = apply_config_input(current_doc, payload, replace=replace)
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

        async def _timer() -> None:
            try:
                await asyncio.sleep(max(0.0, delay_seconds))
                await self._auto_rollback(token)
            except asyncio.CancelledError:
                return

        self._confirm_task = asyncio.create_task(_timer())

    async def _auto_rollback(self, token: str) -> None:
        async with self._lock:
            state = self.store.get_state()
            if state.pending is None or state.pending.token != token:
                return
            LOG.warning("confirm timeout reached for version=%d; rolling back", state.pending.target_snapshot_id)
            await self._rollback_pending_locked(
                state.pending,
                action="auto_rollback",
                actor="system",
                reason="confirm timeout expired",
            )

    async def _rollback_pending_locked(
        self,
        pending: PendingConfirm,
        *,
        action: str,
        actor: Optional[str],
        reason: Optional[str],
    ) -> Snapshot:
        self.apply_state = "rolling_back"
        current = self.store.get_current()
        previous = self.store.get_snapshot(pending.previous_snapshot_id)
        if previous is None:
            self.apply_state = "failed"
            raise ApplyError("previous snapshot %d missing" % pending.previous_snapshot_id, stage="rollback")

        prev_doc = migrate(previous.document)
        rollback_plan = make_plan(prev_doc, current.file_hashes, current.document)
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
        using_default = is_using_default_passphrase(current.document, self.default_doc)
        return {
            "version": current.id,
            "config": mask_secrets(current.document),
            "setup_completed": state.setup_completed,
            "using_default_passphrase": using_default,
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
        prev_doc = current.document if current.file_hashes else None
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
            "config": mask_secrets(snap.document),
        }

    def list_audit(self, *, limit: int = 50) -> Dict[str, Any]:
        return {"entries": [e.to_dict() for e in self.store.list_audit(limit=limit)]}

    def get_capabilities(self, *, country: Optional[str] = None) -> Dict[str, Any]:
        current = self.store.get_current()
        target_country = country or str((current.document.get("shared") or {}).get("country", "UA"))
        return build_capabilities(self.adapter.read_capabilities(), target_country)

    def get_status(self) -> Dict[str, Any]:
        current = self.store.get_current()
        state = self.store.get_state()
        return collect_status(
            current=current,
            default_doc=self.default_doc,
            setup_completed=state.setup_completed,
            apply_state=self.apply_state,
            pending=state.pending,
            adapter=self.adapter,
        )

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
            prev_doc = current.document if current.file_hashes else None
            plan = make_plan(migrated, current.file_hashes, prev_doc)

            if plan.empty:
                if complete_setup and not state.setup_completed:
                    self.store.set_setup_completed(True)
                # Even if active files didn't change, an inactive profile might have changed!
                if migrated != current.document:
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
                    previous_doc=current.document if current.file_hashes else None,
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
            if not secrets.compare_digest(state.pending.token, str(token)):
                raise InvalidTokenError()
            self._cancel_timer()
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
            restored = await self._rollback_pending_locked(
                state.pending,
                action="rollback",
                actor=actor,
                reason=reason,
            )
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
            current = self.store.get_current()
            self.apply_state = "applying"
            plan = make_plan(self.default_doc, current.file_hashes, current.document if current.file_hashes else None)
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
                details={"version": snap.id},
            )
            return {"status": "reset", "version": snap.id}
