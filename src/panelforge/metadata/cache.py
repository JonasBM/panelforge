"""Persistent series-level metadata cache."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

CACHE_SCHEMA_VERSION = 1


class MetadataCache:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _ensure(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cache_entries ("
                "provider TEXT NOT NULL, cache_key TEXT NOT NULL, "
                "payload_json TEXT NOT NULL, fetched_at TEXT NOT NULL, "
                "expires_at TEXT NOT NULL, etag TEXT, "
                "schema_version INTEGER NOT NULL, "
                "PRIMARY KEY(provider, cache_key))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS cache_entries_expiry_idx "
                "ON cache_entries(expires_at)"
            )
            conn.commit()

    def get(
        self, provider: str, key: str, *, allow_stale: bool = False
    ) -> tuple[Any, bool] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM cache_entries "
                "WHERE provider=? AND cache_key=?",
                (provider, key),
            ).fetchone()
        if row is None:
            return None
        stale = float(row["expires_at"]) < time.time()
        if stale and not allow_stale:
            return None
        try:
            return json.loads(row["payload_json"]), stale
        except json.JSONDecodeError:
            return None

    def set(
        self, provider: str, key: str, payload: Any, *, ttl_seconds: float,
        etag: str | None = None,
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cache_entries"
                "(provider,cache_key,payload_json,fetched_at,expires_at,etag,"
                "schema_version) VALUES(?,?,?,?,?,?,?)",
                (
                    provider, key, json.dumps(payload, ensure_ascii=False),
                    str(now), str(now + ttl_seconds), etag, CACHE_SCHEMA_VERSION,
                ),
            )
            conn.commit()

    def delete(self, provider: str, key: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM cache_entries WHERE provider=? AND cache_key=?",
                (provider, key),
            )
            conn.commit()

    def clear_provider(self, provider: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM cache_entries WHERE provider=?", (provider,)
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_expired(self, *, max_age_seconds: float = 30 * 86400) -> int:
        cutoff = time.time() - max_age_seconds
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM cache_entries WHERE CAST(expires_at AS REAL) < ?",
                (cutoff,),
            )
            conn.commit()
            return int(cur.rowcount or 0)
