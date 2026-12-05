"""Application-managed administrator authentication.

Passwords are stored only as salted Argon2id hashes under /config. The legacy
PANELFORGE_AUTH_TOKEN remains accepted for explicitly configured installations.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from ..errors import InputError
from .settings import ServiceSettings

AUTH_SCHEMA = "panelforge.auth"
AUTH_VERSION = 1
SESSION_SECRET_FILE = "session-secret"
# RC8 and earlier used a one-time setup token. It is no longer generated; any
# file left by an older installation is removed on startup.
LEGACY_SETUP_TOKEN_FILE = "setup-token"
AUTH_FILE = "auth.json"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024
SESSION_COOKIE = "panelforge_session"


def _atomic_write(path: Path, data: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = path.stat()
    except OSError:
        previous = None
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, mode)
    # A console command may run as root while the service runs as PUID/PGID.
    # Preserve the existing file owner so the service can still read it.
    if previous is not None:
        try:
            os.chown(tmp, previous.st_uid, previous.st_gid)
        except OSError:
            pass
    os.replace(tmp, path)


def _exclusive_write(path: Path, data: str, mode: int = 0o600) -> None:
    """Create ``path`` atomically, failing if it already exists.

    A complete temporary file is hard-linked into place. ``os.link`` is atomic
    and fails with ``FileExistsError`` when the target exists, so concurrent
    first-run requests cannot both create an administrator.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def validate_password(password: str, *, enforce_strong: bool = True) -> None:
    if not password:
        raise InputError("password must not be empty")
    if enforce_strong and len(password) < MIN_PASSWORD_LENGTH:
        raise InputError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise InputError("password is too long")


class AuthManager:
    def __init__(self, settings: ServiceSettings) -> None:
        self.settings = settings
        self.root = Path(settings.config_dir)
        self.auth_path = self.root / AUTH_FILE
        self.hasher = PasswordHasher(
            time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16
        )

    @property
    def legacy_token(self) -> str:
        return str(self.settings.auth_token or "")

    @property
    def admin_exists(self) -> bool:
        return self._load() is not None

    @property
    def setup_required(self) -> bool:
        return not self.admin_exists and not self.legacy_token

    @property
    def username(self) -> str | None:
        record = self._load()
        return str(record.get("username")) if record else None

    @property
    def enforce_strong_passwords(self) -> bool:
        record = self._load()
        if not record:
            return True
        return bool(record.get("enforce_strong_passwords", True))

    def _load(self) -> dict[str, Any] | None:
        if not self.auth_path.is_file():
            return None
        try:
            data = json.loads(self.auth_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("schema") != AUTH_SCHEMA:
            return None
        if not data.get("password_hash") or not data.get("username"):
            return None
        return data

    def ensure_files(self) -> None:
        """Create the persistent session secret and remove obsolete tokens."""
        secret_path = self.root / SESSION_SECRET_FILE
        if not secret_path.is_file():
            _atomic_write(secret_path, secrets.token_urlsafe(48) + "\n")
        # RC8 generated a one-time setup token. First-run setup no longer uses
        # one, so remove any stale file without touching auth.json.
        (self.root / LEGACY_SETUP_TOKEN_FILE).unlink(missing_ok=True)

    @property
    def session_secret(self) -> str:
        path = self.root / SESSION_SECRET_FILE
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise InputError(f"cannot read session secret: {exc}") from exc
        if len(value) < 32:
            raise InputError("session secret is invalid")
        return value

    @property
    def session_epoch(self) -> int:
        record = self._load()
        try:
            return int((record or {}).get("session_epoch", 0))
        except (TypeError, ValueError):
            return 0

    def create_admin(
        self, username: str, password: str, *, enforce_strong_passwords: bool = True
    ) -> None:
        username = username.strip()
        if not username or len(username) > 64 or any(c.isspace() for c in username):
            raise InputError("username must be 1-64 characters without whitespace")
        validate_password(password, enforce_strong=enforce_strong_passwords)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        payload = {
            "schema": AUTH_SCHEMA,
            "version": AUTH_VERSION,
            "username": username,
            "password_hash": self.hasher.hash(password),
            "enforce_strong_passwords": bool(enforce_strong_passwords),
            "session_epoch": 0,
            "created_at": now,
            "updated_at": now,
        }
        try:
            _exclusive_write(self.auth_path, json.dumps(payload, indent=2) + "\n")
        except FileExistsError as exc:
            raise InputError("administrator already exists") from exc
        (self.root / LEGACY_SETUP_TOKEN_FILE).unlink(missing_ok=True)

    def verify_password(self, username: str, password: str) -> bool:
        record = self._load()
        if not record or not hmac.compare_digest(str(record["username"]), str(username)):
            return False
        try:
            return self.hasher.verify(str(record["password_hash"]), password)
        except (VerifyMismatchError, InvalidHashError, VerificationError):
            return False

    @staticmethod
    def _next_epoch(record: dict[str, Any]) -> int:
        try:
            current = int(record.get("session_epoch", 0))
        except (TypeError, ValueError):
            current = 0
        return current + 1

    def change_password(self, current_password: str, new_password: str) -> None:
        record = self._load()
        if not record:
            raise InputError("administrator account does not exist")
        if not self.verify_password(str(record["username"]), current_password):
            raise InputError("current password is incorrect")
        validate_password(
            new_password, enforce_strong=self.enforce_strong_passwords
        )
        record["password_hash"] = self.hasher.hash(new_password)
        record["session_epoch"] = self._next_epoch(record)
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(self.auth_path, json.dumps(record, indent=2) + "\n")

    def reset_password(self, new_password: str) -> None:
        record = self._load()
        if not record:
            raise InputError("administrator account does not exist")
        validate_password(
            new_password, enforce_strong=self.enforce_strong_passwords
        )
        record["password_hash"] = self.hasher.hash(new_password)
        record["session_epoch"] = self._next_epoch(record)
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(self.auth_path, json.dumps(record, indent=2) + "\n")


    def set_password_policy(self, enforce_strong_passwords: bool) -> None:
        record = self._load()
        if not record:
            raise InputError("administrator account does not exist")
        record["enforce_strong_passwords"] = bool(enforce_strong_passwords)
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(self.auth_path, json.dumps(record, indent=2) + "\n")
