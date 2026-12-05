"""Restricted application credential storage.

Credentials live in `/config/credentials.json` (mode 0600), separate from
`settings.json` so they are never returned by the settings API or rendered in
the WebUI. The file is written atomically and preserves its existing owner when
a console/root process updates it.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

CREDENTIALS_FILE = "credentials.json"
CREDENTIALS_SCHEMA = "panelforge.credentials"


class CredentialStore:
    def __init__(self, config_dir: Path | str) -> None:
        self.root = Path(config_dir)
        self.path = self.root / CREDENTIALS_FILE

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict) or data.get("schema") != CREDENTIALS_SCHEMA:
            return {}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            previous = self.path.stat()
        except OSError:
            previous = None
        tmp = self.path.with_name(
            f".{self.path.name}.{secrets.token_hex(6)}.tmp"
        )
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, 0o600)
            if previous is not None:
                try:
                    os.chown(tmp, previous.st_uid, previous.st_gid)
                except OSError:
                    pass
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    @property
    def mangarr_api_key(self) -> str:
        return str(self._load().get("mangarr_api_key") or "")

    def set_mangarr_api_key(self, value: str) -> None:
        key = value.strip()
        data = self._load()
        if key:
            data = {
                "schema": CREDENTIALS_SCHEMA,
                "version": 1,
                "mangarr_api_key": key,
            }
            self._write(data)
        else:
            self.path.unlink(missing_ok=True)
