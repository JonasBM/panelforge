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
SETUP_TOKEN_FILE = "setup-token"
AUTH_FILE = "auth.json"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024
SESSION_COOKIE = "panelforge_session"


def _atomic_write(path: Path, data: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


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
        self.root = settings.config_dir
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
        """Create persistent session secret and, on first run, setup token."""
        secret_path = self.root / SESSION_SECRET_FILE
        if not secret_path.is_file():
            _atomic_write(secret_path, secrets.token_urlsafe(48) + "\n")
        if self.setup_required:
            token_path = self.root / SETUP_TOKEN_FILE
            env_token = os.environ.get("PANELFORGE_SETUP_TOKEN", "").strip()
            if not token_path.is_file():
                _atomic_write(token_path, (env_token or secrets.token_urlsafe(32)) + "\n")
        elif (self.root / SETUP_TOKEN_FILE).is_file():
            (self.root / SETUP_TOKEN_FILE).unlink(missing_ok=True)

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
    def setup_token(self) -> str | None:
        path = self.root / SETUP_TOKEN_FILE
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return value or None

    def verify_setup_token(self, supplied: str) -> bool:
        expected = self.setup_token
        return bool(expected and supplied and hmac.compare_digest(str(supplied), expected))

    def create_admin(
        self, username: str, password: str, *, enforce_strong_passwords: bool = True
    ) -> None:
        if self.admin_exists:
            raise InputError("administrator already exists")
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
            "created_at": now,
            "updated_at": now,
        }
        _atomic_write(self.auth_path, json.dumps(payload, indent=2) + "\n")
        (self.root / SETUP_TOKEN_FILE).unlink(missing_ok=True)

    def verify_password(self, username: str, password: str) -> bool:
        record = self._load()
        if not record or not hmac.compare_digest(str(record["username"]), str(username)):
            return False
        try:
            return self.hasher.verify(str(record["password_hash"]), password)
        except (VerifyMismatchError, InvalidHashError, VerificationError):
            return False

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
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(self.auth_path, json.dumps(record, indent=2) + "\n")


    def set_password_policy(self, enforce_strong_passwords: bool) -> None:
        record = self._load()
        if not record:
            raise InputError("administrator account does not exist")
        record["enforce_strong_passwords"] = bool(enforce_strong_passwords)
        record["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(self.auth_path, json.dumps(record, indent=2) + "\n")
