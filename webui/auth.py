"""Single-admin authentication store, session manager, and login rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

DEFAULT_ADMIN_PASSWORD = "admin"
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


class AuthStoreError(RuntimeError):
    """Raised when the persistent admin credential store is damaged or unreadable."""


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hash_password(password: str, salt: Optional[bytes] = None) -> tuple[str, str]:
    """Derive a salted scrypt hash using the Python standard library."""
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt_bytes,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return salt_bytes.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    """Constant-time verification of a password against a stored scrypt hash."""
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(actual, expected)


class AuthStore:
    """Persistent single-admin credential store (0600 JSON file)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _write_record(self, password: str, *, is_default: bool) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        salt_hex, hash_hex = hash_password(password)
        record = {
            "version": 1,
            "salt": salt_hex,
            "hash": hash_hex,
            "is_default": is_default,
            "updated_at": _utc_iso(),
        }
        raw = (json.dumps(record, indent=2) + "\n").encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), prefix=".auth-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name == "posix":
                os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.path)
            if os.name == "posix":
                os.chmod(self.path, 0o600)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return record

    def _load_or_init(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self._write_record(DEFAULT_ADMIN_PASSWORD, is_default=True)
        except OSError as exc:
            raise AuthStoreError("Cannot read authentication store %s: %s" % (self.path, exc)) from exc

        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise AuthStoreError("Authentication store %s contains invalid JSON" % self.path) from exc

        if not isinstance(data, dict):
            raise AuthStoreError("Authentication store %s must contain a JSON object" % self.path)

        salt_hex = data.get("salt")
        hash_hex = data.get("hash")
        if not isinstance(salt_hex, str) or not isinstance(hash_hex, str) or not salt_hex or not hash_hex:
            raise AuthStoreError("Authentication store %s is missing valid credentials" % self.path)
        try:
            salt_bytes = bytes.fromhex(salt_hex)
            hash_bytes = bytes.fromhex(hash_hex)
        except ValueError as exc:
            raise AuthStoreError("Authentication store %s has malformed credential hashes" % self.path) from exc
        if not salt_bytes or not hash_bytes:
            raise AuthStoreError("Authentication store %s has empty credentials" % self.path)

        return data

    def ensure_initialized(self) -> None:
        with self._lock:
            self._load_or_init()

    def is_default_password(self) -> bool:
        with self._lock:
            record = self._load_or_init()
            return bool(record.get("is_default", False))

    def credential_fingerprint(self) -> str:
        """Return a stable fingerprint of the currently stored credential record."""
        with self._lock:
            record = self._load_or_init()
            return "%s:%s" % (record["salt"], record["hash"])

    def verify(self, password: str) -> bool:
        if not isinstance(password, str) or not password:
            return False
        with self._lock:
            record = self._load_or_init()
            return verify_password(password, str(record["salt"]), str(record["hash"]))

    def set_password(self, new_password: str) -> None:
        if not isinstance(new_password, str):
            raise ValueError("Password must be a string")
        if len(new_password) < MIN_PASSWORD_LENGTH:
            raise ValueError("Password must be at least %d characters long" % MIN_PASSWORD_LENGTH)
        if len(new_password) > MAX_PASSWORD_LENGTH:
            raise ValueError("Password must be at most %d characters long" % MAX_PASSWORD_LENGTH)
        if new_password == DEFAULT_ADMIN_PASSWORD:
            raise ValueError("Password cannot be the default password")
        with self._lock:
            self._write_record(new_password, is_default=False)

    def reset_to_default(self) -> None:
        with self._lock:
            self._write_record(DEFAULT_ADMIN_PASSWORD, is_default=True)


@dataclass
class Session:
    """Authenticated Web UI session."""

    token: str
    username: str
    created_at: float
    expires_at: float
    credential_fingerprint: Optional[str] = None


class SessionManager:
    """In-memory session store with sliding expiration."""

    def __init__(self, *, ttl_seconds: int = 86400, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: Dict[str, Session] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [tok for tok, sess in self._sessions.items() if sess.expires_at <= now]
        for tok in expired:
            del self._sessions[tok]

    def create(self, username: str = "admin", *, credential_fingerprint: Optional[str] = None) -> Session:
        now = self._clock()
        token = secrets.token_urlsafe(32)
        sess = Session(
            token=token,
            username=username,
            created_at=now,
            expires_at=now + self.ttl_seconds,
            credential_fingerprint=credential_fingerprint,
        )
        with self._lock:
            self._prune_locked(now)
            self._sessions[token] = sess
        return sess

    def get(self, token: Optional[str]) -> Optional[Session]:
        if not token:
            return None
        now = self._clock()
        with self._lock:
            self._prune_locked(now)
            sess = self._sessions.get(token)
            if sess is None:
                return None
            sess.expires_at = now + self.ttl_seconds
            return sess

    def delete(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._sessions.pop(token, None)

    def clear_all(self) -> None:
        with self._lock:
            self._sessions.clear()


class LoginRateLimiter:
    """Simple per-client sliding-window login failure limiter."""

    def __init__(self, *, max_attempts: int = 5, window_seconds: float = 30.0, clock=time.monotonic):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: Dict[str, List[float]] = {}

    def retry_after(self, key: str) -> float:
        now = self._clock()
        with self._lock:
            attempts = [ts for ts in self._failures.get(key, []) if now - ts < self.window_seconds]
            if attempts:
                self._failures[key] = attempts
            else:
                self._failures.pop(key, None)
            if len(attempts) < self.max_attempts:
                return 0.0
            oldest = attempts[0]
            return max(1.0, self.window_seconds - (now - oldest))

    def record_failure(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            attempts = [ts for ts in self._failures.get(key, []) if now - ts < self.window_seconds]
            attempts.append(now)
            self._failures[key] = attempts

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
