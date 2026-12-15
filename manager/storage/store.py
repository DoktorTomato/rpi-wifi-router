"""SQLite storage for versioned configs, snapshots, pending confirm, and audit log."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

SNAPSHOT_RETENTION = 10

_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    raw_json TEXT NOT NULL,
    active_mode TEXT NOT NULL,
    file_hashes_json TEXT NOT NULL,
    actor TEXT,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    current_snapshot_id INTEGER REFERENCES snapshots(id),
    lkg_snapshot_id INTEGER REFERENCES snapshots(id),
    setup_completed INTEGER NOT NULL DEFAULT 0,
    pending_json TEXT,
    boot_failures INTEGER NOT NULL DEFAULT 0,
    boot_recovery_json TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT,
    reason TEXT,
    result TEXT NOT NULL,
    details_json TEXT NOT NULL
);
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> datetime:
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


@dataclass(frozen=True)
class Snapshot:
    id: int
    created_at: str
    schema_version: int
    document: dict
    active_mode: str
    file_hashes: Dict[str, str]
    actor: Optional[str] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class SnapshotSummary:
    id: int
    created_at: str
    active_mode: str
    is_current: bool
    is_lkg: bool
    actor: Optional[str]
    reason: Optional[str]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "active_mode": self.active_mode,
            "is_current": self.is_current,
            "is_lkg": self.is_lkg,
            "actor": self.actor,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PendingConfirm:
    token: str
    previous_snapshot_id: int
    target_snapshot_id: int
    previous_setup_completed: bool
    expires_at: Optional[str]  # ISO UTC; None while waiting for DFS AP startup
    risky: Tuple[str, ...]
    waits_for_dfs: bool = False
    rollback_attempted: bool = False

    def to_dict(self) -> dict:
        return {
            "token": self.token,
            "previous_snapshot_id": self.previous_snapshot_id,
            "target_snapshot_id": self.target_snapshot_id,
            "previous_setup_completed": self.previous_setup_completed,
            "expires_at": self.expires_at,
            "risky": list(self.risky),
            "waits_for_dfs": self.waits_for_dfs,
            "rollback_attempted": self.rollback_attempted,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PendingConfirm":
        return cls(
            token=str(data["token"]),
            previous_snapshot_id=int(data["previous_snapshot_id"]),
            target_snapshot_id=int(data["target_snapshot_id"]),
            previous_setup_completed=bool(data.get("previous_setup_completed", False)),
            expires_at=data.get("expires_at"),
            risky=tuple(data.get("risky", ())),
            waits_for_dfs=bool(data.get("waits_for_dfs", False)),
            rollback_attempted=bool(data.get("rollback_attempted", False)),
        )

    def remaining_seconds(self, now: Optional[datetime] = None) -> Optional[int]:
        if self.expires_at is None:
            return None
        current = now or utc_now()
        delta = (parse_iso(self.expires_at) - current).total_seconds()
        return max(0, int(round(delta)))

    def to_public_dict(self, now: Optional[datetime] = None) -> dict:
        return {
            "token": self.token,
            "expires_at": self.expires_at,
            "remaining_seconds": self.remaining_seconds(now),
            "risky": list(self.risky),
            "target_version": self.target_snapshot_id,
            "waits_for_dfs": self.waits_for_dfs,
        }


@dataclass(frozen=True)
class BootRecovery:
    """Tracks a saved snapshot to retry on the next boot after an emergency fallback."""

    restore_snapshot_id: int
    restore_setup_completed: bool

    def to_dict(self) -> dict:
        return {
            "restore_snapshot_id": self.restore_snapshot_id,
            "restore_setup_completed": self.restore_setup_completed,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BootRecovery":
        return cls(
            restore_snapshot_id=int(data["restore_snapshot_id"]),
            restore_setup_completed=bool(data.get("restore_setup_completed", False)),
        )


@dataclass(frozen=True)
class StoreState:
    current_snapshot_id: Optional[int]
    lkg_snapshot_id: Optional[int]
    setup_completed: bool
    pending: Optional[PendingConfirm]
    boot_failures: int = 0
    boot_recovery: Optional[BootRecovery] = None


@dataclass(frozen=True)
class AuditEntry:
    id: int
    timestamp: str
    action: str
    actor: Optional[str]
    reason: Optional[str]
    result: str
    details: dict

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "action": self.action,
            "actor": self.actor,
            "reason": self.reason,
            "result": self.result,
            "details": self.details,
        }


def _row_to_snapshot(row: sqlite3.Row) -> Snapshot:
    return Snapshot(
        id=int(row["id"]),
        created_at=str(row["created_at"]),
        schema_version=int(row["schema_version"]),
        document=json.loads(row["raw_json"]),
        active_mode=str(row["active_mode"]),
        file_hashes=json.loads(row["file_hashes_json"]),
        actor=row["actor"],
        reason=row["reason"],
    )


class ConfigStore:
    """Transactional SQLite store for config snapshots, state, and audit entries."""

    def __init__(self, db_path: str | Path, *, retention: int = SNAPSHOT_RETENTION):
        self.db_path = Path(db_path)
        self.retention = max(1, retention)
        self._lock = threading.RLock()
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                os.chmod(self.db_path.parent, 0o700)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if str(db_path) != ":memory:" and os.name == "posix":
            os.chmod(self.db_path, 0o600)
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(_SCHEMA)
            cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(state)").fetchall()}
            if "boot_failures" not in cols:
                self._conn.execute("ALTER TABLE state ADD COLUMN boot_failures INTEGER NOT NULL DEFAULT 0")
            if "boot_recovery_json" not in cols:
                self._conn.execute("ALTER TABLE state ADD COLUMN boot_recovery_json TEXT")
            self._conn.execute(
                "INSERT OR IGNORE INTO state (id, current_snapshot_id, lkg_snapshot_id, setup_completed, pending_json) "
                "VALUES (1, NULL, NULL, 0, NULL)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "ConfigStore":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def _get_state_unlocked(self) -> StoreState:
        row = self._conn.execute("SELECT * FROM state WHERE id = 1").fetchone()
        pending = PendingConfirm.from_dict(json.loads(row["pending_json"])) if row["pending_json"] else None
        recovery = (
            BootRecovery.from_dict(json.loads(row["boot_recovery_json"]))
            if row["boot_recovery_json"]
            else None
        )
        return StoreState(
            current_snapshot_id=row["current_snapshot_id"],
            lkg_snapshot_id=row["lkg_snapshot_id"],
            setup_completed=bool(row["setup_completed"]),
            pending=pending,
            boot_failures=int(row["boot_failures"] or 0),
            boot_recovery=recovery,
        )

    def _insert_snapshot_unlocked(
        self,
        doc: dict,
        file_hashes: Mapping[str, str],
        *,
        actor: Optional[str],
        reason: Optional[str],
        now: Optional[datetime] = None,
    ) -> Snapshot:
        created_at = format_iso(now or utc_now())
        schema_version = int(doc.get("schema_version", 1))
        active_mode = str(doc.get("active_mode", "router"))
        raw_json = json.dumps(doc, sort_keys=True, ensure_ascii=False)
        hashes_json = json.dumps(dict(sorted(file_hashes.items())), sort_keys=True)
        cur = self._conn.execute(
            "INSERT INTO snapshots (created_at, schema_version, raw_json, active_mode, file_hashes_json, actor, reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (created_at, schema_version, raw_json, active_mode, hashes_json, actor, reason),
        )
        return Snapshot(
            id=int(cur.lastrowid),
            created_at=created_at,
            schema_version=schema_version,
            document=json.loads(raw_json),
            active_mode=active_mode,
            file_hashes=dict(file_hashes),
            actor=actor,
            reason=reason,
        )

    def _prune_unlocked(self) -> None:
        state = self._get_state_unlocked()
        protected = {sid for sid in (state.current_snapshot_id, state.lkg_snapshot_id) if sid is not None}
        if state.pending is not None:
            protected.add(state.pending.previous_snapshot_id)
            protected.add(state.pending.target_snapshot_id)
        if state.boot_recovery is not None:
            protected.add(state.boot_recovery.restore_snapshot_id)

        rows = self._conn.execute("SELECT id FROM snapshots ORDER BY id DESC").fetchall()
        keep = {int(r["id"]) for r in rows[: self.retention]} | protected
        to_delete = [int(r["id"]) for r in rows if int(r["id"]) not in keep]
        if to_delete:
            placeholders = ",".join("?" for _ in to_delete)
            self._conn.execute(f"DELETE FROM snapshots WHERE id IN ({placeholders})", to_delete)

    def ensure_initialized(self, default_doc: dict, *, file_hashes: Optional[Mapping[str, str]] = None) -> Snapshot:
        """Seed snapshot #1 from default.json when the store is empty."""
        with self._lock:
            state = self._get_state_unlocked()
            if state.current_snapshot_id is not None:
                snap = self.get_snapshot(state.current_snapshot_id)
                assert snap is not None
                return snap
            snap = self._insert_snapshot_unlocked(
                default_doc,
                file_hashes or {},
                actor="system",
                reason="initial default",
            )
            self._conn.execute(
                "UPDATE state SET current_snapshot_id = ?, lkg_snapshot_id = ?, setup_completed = 0, pending_json = NULL "
                "WHERE id = 1",
                (snap.id, snap.id),
            )
            self._conn.commit()
            return snap

    def get_state(self) -> StoreState:
        with self._lock:
            return self._get_state_unlocked()

    def get_snapshot(self, snapshot_id: int) -> Optional[Snapshot]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
            return _row_to_snapshot(row) if row is not None else None

    def get_current(self) -> Snapshot:
        with self._lock:
            state = self._get_state_unlocked()
            if state.current_snapshot_id is None:
                raise RuntimeError("ConfigStore is not initialized")
            snap = self.get_snapshot(state.current_snapshot_id)
            assert snap is not None
            return snap

    def get_lkg(self) -> Optional[Snapshot]:
        with self._lock:
            state = self._get_state_unlocked()
            if state.lkg_snapshot_id is None:
                return None
            return self.get_snapshot(state.lkg_snapshot_id)

    def list_snapshots(self, limit: int = 10) -> List[SnapshotSummary]:
        with self._lock:
            state = self._get_state_unlocked()
            rows = self._conn.execute(
                "SELECT id, created_at, active_mode, actor, reason FROM snapshots ORDER BY id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            return [
                SnapshotSummary(
                    id=int(r["id"]),
                    created_at=str(r["created_at"]),
                    active_mode=str(r["active_mode"]),
                    is_current=int(r["id"]) == state.current_snapshot_id,
                    is_lkg=int(r["id"]) == state.lkg_snapshot_id,
                    actor=r["actor"],
                    reason=r["reason"],
                )
                for r in rows
            ]

    def update_snapshot_hashes(self, snapshot_id: int, file_hashes: Mapping[str, str]) -> None:
        with self._lock:
            hashes_json = json.dumps(dict(sorted(file_hashes.items())), sort_keys=True)
            self._conn.execute(
                "UPDATE snapshots SET file_hashes_json = ? WHERE id = ?",
                (hashes_json, snapshot_id),
            )
            self._conn.commit()

    def record_committed(
        self,
        doc: dict,
        file_hashes: Mapping[str, str],
        *,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        set_lkg: bool = True,
        complete_setup: bool = False,
        reset_setup: bool = False,
        now: Optional[datetime] = None,
    ) -> Snapshot:
        with self._lock:
            state = self._get_state_unlocked()
            snap = self._insert_snapshot_unlocked(doc, file_hashes, actor=actor, reason=reason, now=now)
            setup = False if reset_setup else (True if complete_setup else state.setup_completed)
            lkg_id = snap.id if set_lkg else state.lkg_snapshot_id
            if set_lkg:
                self._conn.execute(
                    "UPDATE state SET current_snapshot_id = ?, lkg_snapshot_id = ?, setup_completed = ?, "
                    "pending_json = NULL, boot_failures = 0, boot_recovery_json = NULL WHERE id = 1",
                    (snap.id, lkg_id, int(setup)),
                )
            else:
                self._conn.execute(
                    "UPDATE state SET current_snapshot_id = ?, lkg_snapshot_id = ?, setup_completed = ?, pending_json = NULL "
                    "WHERE id = 1",
                    (snap.id, lkg_id, int(setup)),
                )
            self._prune_unlocked()
            self._conn.commit()
            return snap

    def record_pending(
        self,
        doc: dict,
        file_hashes: Mapping[str, str],
        *,
        token: str,
        expires_at: Optional[str],
        risky: Tuple[str, ...],
        waits_for_dfs: bool = False,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        complete_setup: bool = False,
        now: Optional[datetime] = None,
    ) -> Tuple[Snapshot, PendingConfirm]:
        with self._lock:
            state = self._get_state_unlocked()
            if state.current_snapshot_id is None:
                raise RuntimeError("ConfigStore is not initialized")
            snap = self._insert_snapshot_unlocked(doc, file_hashes, actor=actor, reason=reason, now=now)
            pending = PendingConfirm(
                token=token,
                previous_snapshot_id=state.current_snapshot_id,
                target_snapshot_id=snap.id,
                previous_setup_completed=state.setup_completed,
                expires_at=expires_at,
                risky=tuple(risky),
                waits_for_dfs=waits_for_dfs,
            )
            setup = True if complete_setup else state.setup_completed
            self._conn.execute(
                "UPDATE state SET current_snapshot_id = ?, setup_completed = ?, pending_json = ? WHERE id = 1",
                (snap.id, int(setup), json.dumps(pending.to_dict(), sort_keys=True)),
            )
            self._prune_unlocked()
            self._conn.commit()
            return snap, pending

    def update_pending(self, pending: Optional[PendingConfirm]) -> None:
        with self._lock:
            payload = json.dumps(pending.to_dict(), sort_keys=True) if pending is not None else None
            self._conn.execute("UPDATE state SET pending_json = ? WHERE id = 1", (payload,))
            self._conn.commit()

    def commit_pending(self) -> Snapshot:
        with self._lock:
            state = self._get_state_unlocked()
            if state.pending is None:
                raise RuntimeError("No pending confirmation to commit")
            target_id = state.pending.target_snapshot_id
            self._conn.execute(
                "UPDATE state SET current_snapshot_id = ?, lkg_snapshot_id = ?, pending_json = NULL, "
                "boot_failures = 0, boot_recovery_json = NULL WHERE id = 1",
                (target_id, target_id),
            )
            self._prune_unlocked()
            self._conn.commit()
            snap = self.get_snapshot(target_id)
            assert snap is not None
            return snap

    def restore_pointer(
        self,
        snapshot_id: int,
        *,
        clear_pending: bool = True,
        setup_completed: Optional[bool] = None,
        file_hashes: Optional[Mapping[str, str]] = None,
        set_lkg: bool = False,
        clear_recovery: bool = False,
    ) -> Snapshot:
        with self._lock:
            snap = self.get_snapshot(snapshot_id)
            if snap is None:
                raise KeyError(snapshot_id)
            state = self._get_state_unlocked()
            if file_hashes is not None:
                hashes_json = json.dumps(dict(sorted(file_hashes.items())), sort_keys=True)
                self._conn.execute(
                    "UPDATE snapshots SET file_hashes_json = ? WHERE id = ?",
                    (hashes_json, snapshot_id),
                )
            next_setup = state.setup_completed if setup_completed is None else setup_completed
            next_lkg = snapshot_id if set_lkg else state.lkg_snapshot_id
            next_pending = None if clear_pending else (
                json.dumps(state.pending.to_dict(), sort_keys=True) if state.pending else None
            )
            next_recovery = None if clear_recovery else (
                json.dumps(state.boot_recovery.to_dict(), sort_keys=True) if state.boot_recovery else None
            )
            self._conn.execute(
                "UPDATE state SET current_snapshot_id = ?, lkg_snapshot_id = ?, setup_completed = ?, "
                "pending_json = ?, boot_recovery_json = ? WHERE id = 1",
                (snapshot_id, next_lkg, int(next_setup), next_pending, next_recovery),
            )
            self._prune_unlocked()
            self._conn.commit()
            restored = self.get_snapshot(snapshot_id)
            assert restored is not None
            return restored

    def increment_boot_failures(self) -> int:
        with self._lock:
            self._conn.execute("UPDATE state SET boot_failures = COALESCE(boot_failures, 0) + 1 WHERE id = 1")
            row = self._conn.execute("SELECT boot_failures FROM state WHERE id = 1").fetchone()
            self._conn.commit()
            return int(row["boot_failures"])

    def reset_boot_failures(self) -> None:
        with self._lock:
            self._conn.execute("UPDATE state SET boot_failures = 0 WHERE id = 1")
            self._conn.commit()

    def set_boot_recovery(self, recovery: Optional[BootRecovery]) -> None:
        with self._lock:
            payload = json.dumps(recovery.to_dict(), sort_keys=True) if recovery is not None else None
            self._conn.execute("UPDATE state SET boot_recovery_json = ? WHERE id = 1", (payload,))
            self._prune_unlocked()
            self._conn.commit()

    def set_setup_completed(self, completed: bool) -> None:
        with self._lock:
            self._conn.execute("UPDATE state SET setup_completed = ? WHERE id = 1", (int(completed),))
            self._conn.commit()

    def append_audit(
        self,
        action: str,
        result: str,
        *,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> AuditEntry:
        with self._lock:
            timestamp = format_iso(now or utc_now())
            details_dict = dict(details or {})
            cur = self._conn.execute(
                "INSERT INTO audit_log (timestamp, action, actor, reason, result, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (timestamp, action, actor, reason, result, json.dumps(details_dict, sort_keys=True)),
            )
            self._conn.commit()
            return AuditEntry(
                id=int(cur.lastrowid),
                timestamp=timestamp,
                action=action,
                actor=actor,
                reason=reason,
                result=result,
                details=details_dict,
            )

    def list_audit(self, limit: int = 50) -> List[AuditEntry]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            return [
                AuditEntry(
                    id=int(r["id"]),
                    timestamp=str(r["timestamp"]),
                    action=str(r["action"]),
                    actor=r["actor"],
                    reason=r["reason"],
                    result=str(r["result"]),
                    details=json.loads(r["details_json"]),
                )
                for r in rows
            ]
