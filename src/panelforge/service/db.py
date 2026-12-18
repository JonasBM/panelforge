"""SQLite schema, migrations and the persistent queue repository."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..errors import InputError
from .settings import LibraryConfig

ACTIVE_JOB_STATES = ("queued", "detecting", "exporting", "validating", "publishing")
TERMINAL_JOB_STATES = (
    "completed", "completed_with_warnings", "needs_review", "failed",
    "cancelled", "interrupted",
)
BOOK_STATES = (
    "discovered", "queued", "detecting", "exporting", "validating", "publishing",
    "completed", "completed_with_warnings", "needs_review", "failed",
    "cancelled", "interrupted", "outdated", "source_missing",
)

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS libraries (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    default_direction TEXT NOT NULL DEFAULT 'rtl',
    automation TEXT NOT NULL DEFAULT 'manual',
    enabled INTEGER NOT NULL DEFAULT 1,
    automation_since_ns INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id TEXT NOT NULL REFERENCES libraries(id),
    relative_path TEXT NOT NULL,
    source_size INTEGER NOT NULL,
    source_mtime_ns INTEGER NOT NULL,
    source_sha256 TEXT,
    series TEXT,
    volume TEXT,
    chapter TEXT,
    title TEXT,
    direction TEXT NOT NULL DEFAULT 'ltr',
    page_count INTEGER,
    availability TEXT NOT NULL DEFAULT 'present',
    job_state TEXT NOT NULL DEFAULT 'discovered',
    review_required INTEGER NOT NULL DEFAULT 0,
    review_reasons TEXT NOT NULL DEFAULT '[]',
    output_relpath TEXT,
    output_sha256 TEXT,
    output_size INTEGER,
    metadata_relpath TEXT,
    detector_version TEXT,
    exporter_version TEXT,
    profile TEXT NOT NULL DEFAULT 'default',
    error TEXT,
    first_seen_ns INTEGER NOT NULL DEFAULT 0,
    discovered_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(library_id, relative_path)
);
CREATE INDEX IF NOT EXISTS books_state_idx ON books(job_state);
CREATE INDEX IF NOT EXISTS books_library_idx ON books(library_id);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    state TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT 'convert',
    stage TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    profile TEXT NOT NULL DEFAULT 'default',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT,
    error TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    worker TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_active_unique ON jobs(book_id)
    WHERE state IN ('queued','detecting','exporting','validating','publishing');
CREATE INDEX IF NOT EXISTS jobs_state_idx ON jobs(state);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER REFERENCES books(id) ON DELETE SET NULL,
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    level TEXT NOT NULL DEFAULT 'info',
    event TEXT NOT NULL,
    message TEXT,
    data TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_created_idx ON events(created_at);
CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS book_settings (
    book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    review_policy TEXT
);
CREATE TABLE IF NOT EXISTS series_settings (
    library_id TEXT NOT NULL,
    series TEXT NOT NULL,
    review_policy TEXT,
    alias_of TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (library_id, series)
);
CREATE INDEX IF NOT EXISTS series_settings_alias_idx
    ON series_settings(library_id, alias_of);
"""

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS book_metadata (
    book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    display_title TEXT NOT NULL DEFAULT '',
    title_sort TEXT NOT NULL DEFAULT '',
    series TEXT NOT NULL DEFAULT '',
    series_key TEXT NOT NULL DEFAULT '',
    series_sort TEXT NOT NULL DEFAULT '',
    volume TEXT NOT NULL DEFAULT '',
    volume_sort REAL,
    chapter TEXT NOT NULL DEFAULT '',
    chapter_sort REAL,
    chapter_kind TEXT NOT NULL DEFAULT 'none',
    authors_json TEXT NOT NULL DEFAULT '[]',
    author_sort TEXT NOT NULL DEFAULT '',
    publisher TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    year INTEGER,
    genres_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT '',
    cover_page INTEGER,
    cover_source TEXT NOT NULL DEFAULT '',
    comicinfo_sha256 TEXT,
    comicinfo_present INTEGER NOT NULL DEFAULT 0,
    mangarr_series_id TEXT,
    anilist_id TEXT,
    mangaupdates_id TEXT,
    match_method TEXT,
    match_confidence REAL,
    metadata_source TEXT NOT NULL DEFAULT 'none',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS book_metadata_series_idx
    ON book_metadata(series_sort, volume_sort, chapter_sort);
CREATE INDEX IF NOT EXISTS book_metadata_ids_idx
    ON book_metadata(mangarr_series_id, anilist_id, mangaupdates_id);
CREATE TABLE IF NOT EXISTS series_links (
    library_id TEXT NOT NULL,
    series_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    confidence REAL,
    method TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (library_id, series_key, provider)
);
CREATE INDEX IF NOT EXISTS series_links_id_idx ON series_links(provider, provider_id);
"""

SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS cwa_handoff (
    book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    kfx_sha256 TEXT NOT NULL,
    ingest_name TEXT NOT NULL,
    sidecar_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    cwa_book_id INTEGER,
    submitted_at TEXT,
    confirmed_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS cwa_handoff_status_idx ON cwa_handoff(status, updated_at);
"""

SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS logical_books (
    book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    logical_id TEXT NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'archive',
    edition TEXT NOT NULL DEFAULT '',
    publication_type TEXT NOT NULL DEFAULT 'manga',
    language TEXT NOT NULL DEFAULT '',
    plan_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS logical_books_id_idx ON logical_books(logical_id);
CREATE INDEX IF NOT EXISTS logical_books_kind_idx ON logical_books(source_kind);
CREATE TABLE IF NOT EXISTS book_sources (
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    source_book_id INTEGER REFERENCES books(id) ON DELETE SET NULL,
    source_relative_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    page_start INTEGER NOT NULL DEFAULT 0,
    page_end INTEGER NOT NULL DEFAULT 0,
    source_page_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (book_id, ordinal)
);
CREATE INDEX IF NOT EXISTS book_sources_source_idx ON book_sources(source_book_id);
CREATE TABLE IF NOT EXISTS source_suppressions (
    source_book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    logical_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS source_suppressions_logical_idx
    ON source_suppressions(logical_id);
"""

SCHEMA_V6 = """
ALTER TABLE series_settings ADD COLUMN publication_mode TEXT NOT NULL DEFAULT 'volume';
"""

MIGRATIONS = [
    (1, SCHEMA_V1), (2, SCHEMA_V2), (3, SCHEMA_V3), (4, SCHEMA_V4),
    (5, SCHEMA_V5), (6, SCHEMA_V6),
]


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def migrate(self) -> int:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            current = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
            for version, sql in MIGRATIONS:
                if version <= current:
                    continue
                # executescript manages its own transaction boundary. Most
                # schema statements are idempotent; SQLite has no ADD COLUMN IF
                # NOT EXISTS, so tolerate the duplicate-column retry for v6.
                try:
                    conn.executescript(sql)
                except sqlite3.OperationalError as exc:
                    if version != 6 or "duplicate column name" not in str(exc):
                        raise
                conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES(?, ?)",
                    (version, utcnow()),
                )
                current = version
            return int(current)
        finally:
            conn.close()

    def backup(self, destination: Path | str) -> Path:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        src = self.connect()
        dst = sqlite3.connect(destination)
        try:
            src.execute("PRAGMA wal_checkpoint(FULL)")
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
            src.close()
        return destination

    # ---- libraries -------------------------------------------------

    def sync_libraries(self, libraries: list[LibraryConfig]) -> None:
        now = utcnow()
        with self.transaction() as conn:
            keep = set()
            for lib in libraries:
                keep.add(lib.id)
                conn.execute(
                    "INSERT INTO libraries(id,path,default_direction,automation,enabled,"
                    "automation_since_ns,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET path=excluded.path, "
                    "default_direction=excluded.default_direction, automation=excluded.automation, "
                    "enabled=excluded.enabled, automation_since_ns=excluded.automation_since_ns, "
                    "updated_at=excluded.updated_at",
                    (lib.id, str(lib.path), lib.default_direction, lib.automation,
                     int(lib.enabled), lib.automation_since_ns, now, now),
                )
            # Library rows are retained if removed from settings so their books
            # and history are not orphaned; an absent library is simply not
            # scanned. This also avoids deleting source-owned data implicitly.

    def list_libraries(self) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM libraries ORDER BY id").fetchall()]
        finally:
            conn.close()

    def get_library(self, library_id: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM libraries WHERE id=?", (library_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    # ---- app state -------------------------------------------------

    def get_state(self, key: str, default: str | None = None) -> str | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default
        finally:
            conn.close()

    def set_state(self, key: str, value: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO app_state(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # ---- books -----------------------------------------------------

    def get_book(self, book_id: int) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT b.*, l.path AS library_path, l.default_direction AS library_direction "
                "FROM books b JOIN libraries l ON l.id=b.library_id WHERE b.id=?",
                (book_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def find_book(self, library_id: str, relative_path: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM books WHERE library_id=? AND relative_path=?",
                (library_id, relative_path),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_books(
        self,
        *,
        library_id: str | None = None,
        job_state: str | None = None,
        review: bool | None = None,
        search: str | None = None,
        series: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if library_id:
            where.append("b.library_id=?"); params.append(library_id)
        if job_state:
            where.append("b.job_state=?"); params.append(job_state)
        if review is not None:
            where.append("b.review_required=?"); params.append(int(review))
        if series:
            where.append("b.series=?"); params.append(series)
        if search:
            where.append("(b.title LIKE ? OR b.series LIKE ? OR b.relative_path LIKE ?)")
            pattern = f"%{search}%"
            params.extend([pattern, pattern, pattern])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT b.*, l.default_direction AS library_direction FROM books b "
                "JOIN libraries l ON l.id=b.library_id "
                f"{clause} ORDER BY b.series IS NULL, b.series, b.volume, b.chapter, "
                "b.relative_path LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def count_books(
        self,
        *,
        library_id: str | None = None,
        job_state: str | None = None,
        review: bool | None = None,
        review_state: str | None = None,
        search: str | None = None,
        series: str | None = None,
    ) -> int:
        where: list[str] = []
        params: list[Any] = []
        if library_id:
            where.append("b.library_id=?"); params.append(library_id)
        if job_state:
            where.append("b.job_state=?"); params.append(job_state)
        if review is not None:
            where.append("b.review_required=?"); params.append(int(review))
        if review_state == "blocking":
            where.append("b.review_required=1")
        elif review_state == "advisory":
            where.append("b.review_required=0 AND b.review_reasons NOT IN ('', '[]')")
        if series:
            where.append("b.series=?"); params.append(series)
        if search:
            where.append("(b.title LIKE ? OR b.series LIKE ? OR b.relative_path LIKE ?)")
            pattern = f"%{search}%"
            params.extend([pattern, pattern, pattern])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        conn = self.connect()
        try:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM books b {clause}", params
            ).fetchone()[0])
        finally:
            conn.close()

    def list_review_books(self, *, severity: str = "blocking", limit: int = 50,
                          offset: int = 0) -> list[dict[str, Any]]:
        if severity == "advisory":
            clause = "b.review_required=0 AND b.review_reasons NOT IN ('', '[]')"
        else:
            clause = "b.review_required=1"
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT b.*, l.default_direction AS library_direction FROM books b "
                "JOIN libraries l ON l.id=b.library_id "
                f"WHERE {clause} ORDER BY b.series IS NULL, b.series, b.volume, "
                "b.chapter, b.relative_path LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def list_series_names(self, *, library_id: str | None = None) -> list[str]:
        """Distinct non-empty series names, without loading every book row."""
        clause = "WHERE series IS NOT NULL AND series!=''"
        params: list[Any] = []
        if library_id:
            clause += " AND library_id=?"
            params.append(library_id)
        conn = self.connect()
        try:
            rows = conn.execute(
                f"SELECT DISTINCT series FROM books {clause} ORDER BY series",
                params,
            ).fetchall()
            return [str(row["series"]) for row in rows]
        finally:
            conn.close()

    def list_series_provider_ids(self) -> dict[str, set[str]]:
        """Verified provider IDs recorded per source series name."""
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT DISTINCT b.series, m.mangarr_series_id, m.anilist_id, "
                "m.mangaupdates_id FROM books b "
                "JOIN book_metadata m ON m.book_id=b.id "
                "WHERE b.series IS NOT NULL AND b.series!=''"
            ).fetchall()
        finally:
            conn.close()
        result: dict[str, set[str]] = {}
        for row in rows:
            values = {
                str(row[name]) for name in
                ("mangarr_series_id", "anilist_id", "mangaupdates_id")
                if row[name]
            }
            if values:
                result.setdefault(str(row["series"]), set()).update(values)
        return result

    def list_plan_books(self, *, library_id: str | None = None,
                        limit: int = 1_000_000) -> list[dict[str, Any]]:
        """Books plus logical kind and metadata needed by the planner.

        The join avoids two queries per book when planning a large library.
        Virtual source rows are excluded; they are outputs of a prior plan.
        """
        clause = "WHERE COALESCE(l.source_kind, '') != 'virtual'"
        params: list[Any] = []
        if library_id:
            clause += " AND b.library_id=?"
            params.append(library_id)
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT b.id, b.library_id, b.relative_path, b.source_sha256, "
                "b.source_size, b.page_count, b.direction, b.series, b.volume, "
                "b.chapter, b.title, m.metadata_json, m.mangarr_series_id, "
                "m.anilist_id, m.mangaupdates_id "
                "FROM books b "
                "LEFT JOIN logical_books l ON l.book_id=b.id "
                "LEFT JOIN book_metadata m ON m.book_id=b.id "
                f"{clause} ORDER BY b.relative_path, b.id LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def list_reexport_candidates(self, *, limit: int = 100000) -> list[dict[str, Any]]:
        """Books that can be re-exported from existing cached detection.

        Only books with durable panel metadata and a present source are
        eligible. Active jobs are excluded so a bulk action cannot enqueue the
        same book twice; the per-book enqueue check remains the final guard.
        """
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT b.*, l.default_direction AS library_direction FROM books b "
                "JOIN libraries l ON l.id=b.library_id "
                "WHERE b.availability='present' "
                "AND b.metadata_relpath IS NOT NULL "
                "AND b.metadata_relpath != '' "
                "AND b.job_state IN ('completed','completed_with_warnings','needs_review') "
                "ORDER BY b.series IS NULL, b.series, b.volume, b.chapter, "
                "b.relative_path LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def get_book_review_policy(self, book_id: int) -> str | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT review_policy FROM book_settings WHERE book_id=?", (book_id,)
            ).fetchone()
            return str(row["review_policy"]) if row and row["review_policy"] else None
        finally:
            conn.close()

    def set_book_review_policy(self, book_id: int, policy: str | None) -> None:
        with self.transaction() as conn:
            if conn.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone() is None:
                raise InputError(f"book {book_id} does not exist")
            if policy:
                conn.execute(
                    "INSERT INTO book_settings(book_id, review_policy) VALUES(?,?) "
                    "ON CONFLICT(book_id) DO UPDATE SET review_policy=excluded.review_policy",
                    (book_id, policy),
                )
            else:
                conn.execute("DELETE FROM book_settings WHERE book_id=?", (book_id,))
            conn.execute("UPDATE books SET updated_at=? WHERE id=?", (utcnow(), book_id))

    def get_series_setting(self, library_id: str, series: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM series_settings WHERE library_id=? AND series=?",
                (library_id, series),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def set_series_review_policy(
        self, library_id: str, series: str, policy: str | None
    ) -> None:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT alias_of, publication_mode FROM series_settings "
                "WHERE library_id=? AND series=?",
                (library_id, series),
            ).fetchone()
            alias_of = row["alias_of"] if row else None
            mode = str(row["publication_mode"]) if row else "volume"
            if policy or alias_of or mode != "volume":
                conn.execute(
                    "INSERT INTO series_settings(library_id, series, review_policy, "
                    "alias_of, publication_mode, updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(library_id, series) DO UPDATE SET "
                    "review_policy=excluded.review_policy, updated_at=excluded.updated_at",
                    (library_id, series, policy, alias_of, mode, utcnow()),
                )
            else:
                conn.execute(
                    "DELETE FROM series_settings WHERE library_id=? AND series=?",
                    (library_id, series),
                )

    def set_series_publication_mode(
        self, library_id: str, series: str, mode: str | None
    ) -> None:
        if mode not in {None, "", "volume", "chapter", "mixed"}:
            raise InputError("publication mode must be volume, mixed or chapter")
        mode = "volume" if mode in {None, ""} else str(mode)
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT review_policy, alias_of FROM series_settings "
                "WHERE library_id=? AND series=?",
                (library_id, series),
            ).fetchone()
            review_policy = row["review_policy"] if row else None
            alias_of = row["alias_of"] if row else None
            conn.execute(
                "INSERT INTO series_settings(library_id, series, review_policy, "
                "alias_of, publication_mode, updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(library_id, series) DO UPDATE SET "
                "publication_mode=excluded.publication_mode, updated_at=excluded.updated_at",
                (library_id, series, review_policy, alias_of, mode, utcnow()),
            )

    def series_publication_modes(self) -> dict[str, str]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT series, publication_mode FROM series_settings "
                "WHERE publication_mode IN ('volume', 'mixed', 'chapter')"
            ).fetchall()
            return {str(row["series"]): str(row["publication_mode"]) for row in rows}
        finally:
            conn.close()

    def chapter_first_series(self) -> set[str]:
        return {series for series, mode in self.series_publication_modes().items()
                if mode == "chapter"}

    def get_series_publication_mode(self, library_id: str, series: str) -> str:
        setting = self.get_series_setting(library_id, series) or {}
        mode = str(setting.get("publication_mode") or "volume")
        return mode if mode in {"volume", "mixed", "chapter"} else "volume"

    def find_book_by_logical_id(self, logical_id: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT b.*, l.logical_id, l.source_kind AS logical_source_kind "
                "FROM logical_books l JOIN books b ON b.id=l.book_id "
                "WHERE l.logical_id=? ORDER BY CASE WHEN l.source_kind='virtual' "
                "THEN 0 ELSE 1 END, b.id LIMIT 1",
                (logical_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def resolve_series_alias(self, library_id: str, series: str | None) -> str | None:
        if not series:
            return series
        conn = self.connect()
        try:
            seen: set[str] = set()
            current = series
            while current and current not in seen:
                seen.add(current)
                row = conn.execute(
                    "SELECT alias_of FROM series_settings WHERE library_id=? AND series=?",
                    (library_id, current),
                ).fetchone()
                target = str(row["alias_of"]).strip() if row and row["alias_of"] else ""
                if not target or target == current:
                    break
                current = target
            return current
        finally:
            conn.close()

    def set_series_alias(
        self, library_id: str, alias: str, canonical: str | None
    ) -> None:
        alias = alias.strip()
        canonical = (canonical or "").strip() or None
        if not alias:
            raise InputError("series alias cannot be empty")
        if canonical and canonical == alias:
            canonical = None
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT review_policy, publication_mode FROM series_settings "
                "WHERE library_id=? AND series=?",
                (library_id, alias),
            ).fetchone()
            policy = row["review_policy"] if row else None
            mode = str(row["publication_mode"]) if row else "volume"
            if policy or canonical or mode != "volume":
                conn.execute(
                    "INSERT INTO series_settings(library_id, series, review_policy, "
                    "alias_of, publication_mode, updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(library_id, series) DO UPDATE SET "
                    "alias_of=excluded.alias_of, updated_at=excluded.updated_at",
                    (library_id, alias, policy, canonical, mode, utcnow()),
                )
            else:
                conn.execute(
                    "DELETE FROM series_settings WHERE library_id=? AND series=?",
                    (library_id, alias),
                )
            if canonical:
                conn.execute(
                    "UPDATE books SET series=?, updated_at=? "
                    "WHERE library_id=? AND series=?",
                    (canonical, utcnow(), library_id, alias),
                )
            conn.execute(
                "UPDATE books SET updated_at=? WHERE library_id=? AND series=?",
                (utcnow(), library_id, canonical or alias),
            )

    def effective_review_policy(
        self, book: dict[str, Any], global_policy: str
    ) -> str:
        book_policy = self.get_book_review_policy(int(book["id"]))
        if book_policy in {"require", "warn", "full-page"}:
            return book_policy
        series = book.get("series") or ""
        if series:
            setting = self.get_series_setting(str(book["library_id"]), str(series))
            policy = setting.get("review_policy") if setting else None
            if policy in {"require", "warn", "full-page"}:
                return str(policy)
        return global_policy

    def series_overview(self, library_id: str | None = None) -> list[dict[str, Any]]:
        where = "WHERE b.library_id=?" if library_id else ""
        params: tuple[Any, ...] = (library_id,) if library_id else ()
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT b.library_id, COALESCE(b.series, b.title, b.relative_path) AS series, "
                "COUNT(*) AS books, "
                "SUM(CASE WHEN b.review_required=1 THEN 1 ELSE 0 END) AS review, "
                "MAX(s.review_policy) AS review_policy, MAX(s.alias_of) AS alias_of "
                "FROM books b LEFT JOIN series_settings s "
                "ON s.library_id=b.library_id AND s.series=COALESCE(b.series, b.title, b.relative_path) "
                f"{where} GROUP BY b.library_id, "
                "COALESCE(b.series, b.title, b.relative_path) "
                "ORDER BY 2 COLLATE NOCASE",
                params,
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def list_series_aliases(self, library_id: str | None = None) -> list[dict[str, Any]]:
        where = "WHERE library_id=?" if library_id else ""
        params: tuple[Any, ...] = (library_id,) if library_id else ()
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT library_id, series AS alias, alias_of AS canonical "
                f"FROM series_settings {where} "
                "AND alias_of IS NOT NULL AND alias_of != '' "
                "ORDER BY library_id, series COLLATE NOCASE"
                if where else
                "SELECT library_id, series AS alias, alias_of AS canonical "
                "FROM series_settings WHERE alias_of IS NOT NULL AND alias_of != '' "
                "ORDER BY library_id, series COLLATE NOCASE",
                params,
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def list_series(self, library_id: str | None = None) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            where = "WHERE b.library_id=?" if library_id else ""
            params = (library_id,) if library_id else ()
            rows = conn.execute(
                "SELECT COALESCE(b.series, b.title, b.relative_path) AS series, "
                "COUNT(*) AS books, "
                "SUM(CASE WHEN b.job_state IN ('completed','completed_with_warnings','needs_review') "
                "THEN 1 ELSE 0 END) AS converted, "
                "SUM(CASE WHEN b.review_required=1 THEN 1 ELSE 0 END) AS review "
                f"FROM books b {where} GROUP BY series ORDER BY series",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def overview_counts(self) -> dict[str, int]:
        conn = self.connect()
        try:
            total = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
            converted = conn.execute(
                "SELECT COUNT(*) FROM books WHERE job_state IN ('completed','completed_with_warnings','needs_review')"
            ).fetchone()[0]
            failed = conn.execute("SELECT COUNT(*) FROM books WHERE job_state='failed'").fetchone()[0]
            review = conn.execute("SELECT COUNT(*) FROM books WHERE review_required=1").fetchone()[0]
            queued = conn.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0]
            active = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE state IN ('detecting','exporting','validating','publishing')"
            ).fetchone()[0]
            missing = conn.execute("SELECT COUNT(*) FROM books WHERE availability='missing'").fetchone()[0]
            discovered = conn.execute(
                "SELECT COUNT(*) FROM books WHERE job_state IN ('discovered','outdated')"
            ).fetchone()[0]
            eligible = conn.execute(
                "SELECT COUNT(*) FROM books WHERE availability='present' AND job_state NOT IN "
                "('completed','completed_with_warnings','needs_review','queued','detecting',"
                "'exporting','validating','publishing','failed','cancelled')"
            ).fetchone()[0]
            return {
                "books": total, "converted": converted, "failed": failed,
                "review": review, "queued": queued, "active": active,
                "missing": missing, "discovered": discovered, "eligible": eligible,
            }
        finally:
            conn.close()

    def upsert_book_metadata(self, book_id: int, data: dict[str, Any]) -> None:
        fields = data.get("fields") or {}
        values = {name: (fields.get(name) or {}).get("value") for name in fields}
        now = utcnow()
        with self.transaction() as conn:
            if conn.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone() is None:
                raise InputError(f"book {book_id} does not exist")
            conn.execute(
                "INSERT INTO book_metadata(book_id,title,display_title,title_sort,series,"
                "series_key,series_sort,volume,volume_sort,chapter,chapter_sort,chapter_kind,"
                "authors_json,author_sort,publisher,language,description,year,genres_json,"
                "status,cover_page,cover_source,comicinfo_sha256,comicinfo_present,"
                "mangarr_series_id,anilist_id,mangaupdates_id,match_method,match_confidence,"
                "metadata_source,metadata_json,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(book_id) DO UPDATE SET title=excluded.title,display_title=excluded.display_title,"
                "title_sort=excluded.title_sort,series=excluded.series,series_key=excluded.series_key,"
                "series_sort=excluded.series_sort,volume=excluded.volume,volume_sort=excluded.volume_sort,"
                "chapter=excluded.chapter,chapter_sort=excluded.chapter_sort,chapter_kind=excluded.chapter_kind,"
                "authors_json=excluded.authors_json,author_sort=excluded.author_sort,publisher=excluded.publisher,"
                "language=excluded.language,description=excluded.description,year=excluded.year,"
                "genres_json=excluded.genres_json,status=excluded.status,cover_page=excluded.cover_page,"
                "cover_source=excluded.cover_source,comicinfo_sha256=excluded.comicinfo_sha256,"
                "comicinfo_present=excluded.comicinfo_present,mangarr_series_id=excluded.mangarr_series_id,"
                "anilist_id=excluded.anilist_id,mangaupdates_id=excluded.mangaupdates_id,"
                "match_method=excluded.match_method,match_confidence=excluded.match_confidence,"
                "metadata_source=excluded.metadata_source,metadata_json=excluded.metadata_json,"
                "updated_at=excluded.updated_at",
                (
                    book_id, values.get("title", ""), data.get("display_title", ""),
                    values.get("title", "").casefold(), values.get("series", ""),
                    normalize_metadata_key(values.get("series", "")), values.get("series", "").casefold(),
                    values.get("volume", ""), data.get("volume_sort"),
                    values.get("chapter", ""), data.get("chapter_sort"),
                    data.get("chapter_kind", "none"),
                    json.dumps(values.get("authors", []), ensure_ascii=False),
                    ", ".join(values.get("authors", [])).casefold(),
                    values.get("publisher", ""), values.get("language", ""),
                    values.get("description", ""), values.get("year"),
                    json.dumps(values.get("genres", []), ensure_ascii=False),
                    "", data.get("cover", {}).get("page_index"),
                    data.get("cover", {}).get("source", ""),
                    data.get("comicinfo", {}).get("sha256"),
                    1 if data.get("comicinfo", {}).get("present") else 0,
                    (data.get("external_ids") or {}).get("mangarr"),
                    (data.get("external_ids") or {}).get("anilist"),
                    (data.get("external_ids") or {}).get("mangaupdates"),
                    (data.get("match") or {}).get("method"),
                    (data.get("match") or {}).get("confidence"),
                    data.get("metadata_source", "local"),
                    json.dumps(data, ensure_ascii=False), now,
                ),
            )
            conn.execute(
                "UPDATE books SET series=COALESCE(NULLIF(?,''),series),"
                "volume=COALESCE(NULLIF(?,''),volume),chapter=COALESCE(NULLIF(?,''),chapter),"
                "title=COALESCE(NULLIF(?,''),title),updated_at=? WHERE id=?",
                (values.get("series", ""), values.get("volume", ""),
                 values.get("chapter", ""), values.get("display_title", ""), now, book_id),
            )

    def get_book_metadata(self, book_id: int) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT metadata_json FROM book_metadata WHERE book_id=?", (book_id,)
            ).fetchone()
            return json.loads(row["metadata_json"]) if row else None
        finally:
            conn.close()

    def book_metadata_map(self) -> dict[int, dict[str, Any]]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT book_id, metadata_json FROM book_metadata"
            ).fetchall()
            out: dict[int, dict[str, Any]] = {}
            for row in rows:
                try:
                    data = json.loads(row["metadata_json"])
                except (TypeError, ValueError):
                    continue
                if isinstance(data, dict):
                    out[int(row["book_id"])] = data
            return out
        finally:
            conn.close()

    # ---- logical books and virtual sources ------------------------

    def upsert_logical_book(self, book_id: int, *, logical_id: str,
                            source_kind: str = "archive", edition: str = "",
                            publication_type: str = "manga", language: str = "",
                            plan: dict[str, Any] | None = None) -> None:
        now = utcnow()
        payload = json.dumps(plan or {}, ensure_ascii=False, default=str)
        with self.transaction() as conn:
            if conn.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone() is None:
                raise InputError(f"book {book_id} does not exist")
            conn.execute(
                "INSERT INTO logical_books(book_id,logical_id,source_kind,edition,"
                "publication_type,language,plan_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(book_id) DO UPDATE SET "
                "logical_id=excluded.logical_id,source_kind=excluded.source_kind,"
                "edition=excluded.edition,publication_type=excluded.publication_type,"
                "language=excluded.language,plan_json=excluded.plan_json,"
                "updated_at=excluded.updated_at",
                (book_id, logical_id, source_kind, edition, publication_type,
                 language, payload, now, now),
            )

    def get_logical_book(self, book_id: int) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM logical_books WHERE book_id=?", (book_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_logical_books(self, *, source_kind: str | None = None,
                           limit: int = 100000) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            if source_kind:
                rows = conn.execute(
                    "SELECT l.*, b.relative_path, b.title, b.series, b.volume, b.chapter, "
                    "b.job_state, b.output_relpath FROM logical_books l "
                    "JOIN books b ON b.id=l.book_id WHERE l.source_kind=? "
                    "ORDER BY b.series, b.volume, b.chapter LIMIT ?",
                    (source_kind, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT l.*, b.relative_path, b.title, b.series, b.volume, b.chapter, "
                    "b.job_state, b.output_relpath FROM logical_books l "
                    "JOIN books b ON b.id=l.book_id "
                    "ORDER BY b.series, b.volume, b.chapter LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def set_book_sources(self, book_id: int, sources: list[dict[str, Any]]) -> None:
        now = utcnow()
        with self.transaction() as conn:
            conn.execute("DELETE FROM book_sources WHERE book_id=?", (book_id,))
            for ordinal, source in enumerate(sources):
                conn.execute(
                    "INSERT INTO book_sources(book_id,ordinal,source_book_id,"
                    "source_relative_path,source_sha256,page_start,page_end,"
                    "source_page_count) VALUES(?,?,?,?,?,?,?,?)",
                    (book_id, ordinal, source.get("source_book_id"),
                     str(source.get("source_relative_path") or ""),
                     str(source.get("source_sha256") or ""),
                     int(source.get("page_start") or 0),
                     int(source.get("page_end") or 0),
                     int(source.get("source_page_count") or 0)),
                )
            conn.execute("UPDATE books SET updated_at=? WHERE id=?", (now, book_id))

    def get_book_sources(self, book_id: int) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM book_sources WHERE book_id=? ORDER BY ordinal",
                (book_id,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def set_source_suppressions(self, items: list[dict[str, Any]]) -> None:
        now = utcnow()
        with self.transaction() as conn:
            conn.execute("DELETE FROM source_suppressions")
            for item in items:
                conn.execute(
                    "INSERT OR REPLACE INTO source_suppressions(source_book_id,"
                    "logical_id,reason,updated_at) VALUES(?,?,?,?)",
                    (int(item["source_book_id"]), str(item["logical_id"]),
                     str(item.get("reason") or ""), now),
                )

    def is_source_suppressed(self, book_id: int) -> bool:
        conn = self.connect()
        try:
            return conn.execute(
                "SELECT 1 FROM source_suppressions WHERE source_book_id=?", (book_id,)
            ).fetchone() is not None
        finally:
            conn.close()

    def list_source_suppressions(self) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT s.*, b.relative_path, b.series, b.volume, b.chapter "
                "FROM source_suppressions s JOIN books b ON b.id=s.source_book_id "
                "ORDER BY b.series, b.volume, b.chapter"
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    # ---- CWA handoff ----------------------------------------------

    def get_cwa_handoff(self, book_id: int) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM cwa_handoff WHERE book_id=?", (book_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_cwa_handoffs(self, *, status: str | None = None,
                          limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        clause = "WHERE c.status=?" if status else ""
        params: tuple[Any, ...] = (status,) if status else ()
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT c.*, b.title AS book_title, b.series AS book_series, "
                "b.volume AS book_volume, b.chapter AS book_chapter, "
                "b.relative_path, b.output_relpath, l.logical_id "
                "FROM cwa_handoff c JOIN books b ON b.id=c.book_id "
                "LEFT JOIN logical_books l ON l.book_id=b.id "
                f"{clause} ORDER BY c.updated_at DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def count_cwa_handoffs(self, *, status: str | None = None) -> int:
        clause = "WHERE status=?" if status else ""
        params: tuple[Any, ...] = (status,) if status else ()
        conn = self.connect()
        try:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM cwa_handoff {clause}", params
            ).fetchone()[0])
        finally:
            conn.close()

    def cwa_counts(self) -> dict[str, int]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM cwa_handoff GROUP BY status"
            ).fetchall()
            counts = {str(row["status"]): int(row["n"]) for row in rows}
            return {
                "pending": counts.get("pending", 0),
                "submitted": counts.get("submitted", 0),
                "confirmed": counts.get("confirmed", 0),
                "failed": counts.get("failed", 0),
                "uncertain": counts.get("uncertain", 0),
                "total": sum(counts.values()),
            }
        finally:
            conn.close()

    def upsert_cwa_handoff(self, book_id: int, *, kfx_sha256: str,
                           ingest_name: str, sidecar_name: str) -> None:
        now = utcnow()
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT kfx_sha256, status FROM cwa_handoff WHERE book_id=?", (book_id,)
            ).fetchone()
            if existing and existing["kfx_sha256"] == kfx_sha256 and existing["status"] == "confirmed":
                return
            reset = not existing or existing["kfx_sha256"] != kfx_sha256
            conn.execute(
                "INSERT INTO cwa_handoff(book_id,kfx_sha256,ingest_name,sidecar_name,status,"
                "attempts,last_error,updated_at) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(book_id) DO UPDATE SET kfx_sha256=excluded.kfx_sha256,"
                "ingest_name=excluded.ingest_name,sidecar_name=excluded.sidecar_name,"
                "status=CASE WHEN cwa_handoff.kfx_sha256=excluded.kfx_sha256 "
                "THEN cwa_handoff.status ELSE 'pending' END,"
                "attempts=CASE WHEN cwa_handoff.kfx_sha256=excluded.kfx_sha256 "
                "THEN cwa_handoff.attempts ELSE 0 END,"
                "last_error=CASE WHEN cwa_handoff.kfx_sha256=excluded.kfx_sha256 "
                "THEN cwa_handoff.last_error ELSE NULL END,"
                "submitted_at=CASE WHEN cwa_handoff.kfx_sha256=excluded.kfx_sha256 "
                "THEN cwa_handoff.submitted_at ELSE NULL END,"
                "confirmed_at=CASE WHEN cwa_handoff.kfx_sha256=excluded.kfx_sha256 "
                "THEN cwa_handoff.confirmed_at ELSE NULL END,updated_at=excluded.updated_at",
                (book_id, kfx_sha256, ingest_name, sidecar_name,
                 "pending" if reset or not existing else existing["status"],
                 0, None, now),
            )

    def mark_cwa_submitted(self, book_id: int, *, ingest_name: str) -> None:
        now = utcnow()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE cwa_handoff SET status='submitted', ingest_name=?, "
                "attempts=attempts+1, last_error=NULL, submitted_at=?, updated_at=? "
                "WHERE book_id=?",
                (ingest_name, now, now, book_id),
            )

    def mark_cwa_confirmed(self, book_id: int, *, cwa_book_id: int,
                           ingest_name: str | None = None) -> None:
        now = utcnow()
        with self.transaction() as conn:
            if ingest_name:
                conn.execute(
                    "UPDATE cwa_handoff SET status='confirmed', cwa_book_id=?, "
                    "ingest_name=?, confirmed_at=?, last_error=NULL, updated_at=? "
                    "WHERE book_id=?",
                    (cwa_book_id, ingest_name, now, now, book_id),
                )
            else:
                conn.execute(
                    "UPDATE cwa_handoff SET status='confirmed', cwa_book_id=?, "
                    "confirmed_at=?, last_error=NULL, updated_at=? WHERE book_id=?",
                    (cwa_book_id, now, now, book_id),
                )

    def mark_cwa_uncertain(self, book_id: int, error: str) -> None:
        now = utcnow()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE cwa_handoff SET status='uncertain', last_error=?, updated_at=? "
                "WHERE book_id=?",
                (error[:2000], now, book_id),
            )

    def mark_cwa_failed(self, book_id: int, error: str) -> None:
        now = utcnow()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE cwa_handoff SET status='failed', last_error=?, updated_at=? "
                "WHERE book_id=?",
                (error[:2000], now, book_id),
            )

    def set_series_link(self, library_id: str, series_key: str, provider: str,
                        provider_id: str, *, method: str, confidence: float | None = None,
                        confirmed: bool = False) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO series_links(library_id,series_key,provider,provider_id,"
                "confidence,method,confirmed,updated_at) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(library_id,series_key,provider) DO UPDATE SET "
                "provider_id=excluded.provider_id,confidence=excluded.confidence,"
                "method=excluded.method,confirmed=excluded.confirmed,updated_at=excluded.updated_at",
                (library_id, series_key, provider, provider_id, confidence, method,
                 1 if confirmed else 0, utcnow()),
            )

    def clear_series_links(self) -> int:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM series_links")
            return int(cur.rowcount or 0)

    def get_series_link(self, library_id: str, series_key: str,
                        provider: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM series_links WHERE library_id=? AND series_key=? AND provider=?",
                (library_id, series_key, provider),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def upsert_book(self, data: dict[str, Any], *, preserve: bool = True) -> tuple[int, bool, bool]:
        """Insert or update a discovered book. Returns (book_id, created, changed)."""
        now = utcnow()
        conn = self.connect()
        try:
            existing = conn.execute(
                "SELECT * FROM books WHERE library_id=? AND relative_path=?",
                (data["library_id"], data["relative_path"]),
            ).fetchone()
            if existing is None:
                cur = conn.execute(
                    "INSERT INTO books(library_id,relative_path,source_size,source_mtime_ns,"
                    "source_sha256,series,volume,chapter,title,direction,page_count,"
                    "availability,job_state,profile,first_seen_ns,discovered_at,last_seen_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?, 'present', 'discovered', ?, ?, ?, ?, ?)",
                    (
                        data["library_id"], data["relative_path"], data["source_size"],
                        data["source_mtime_ns"], data.get("source_sha256"),
                        data.get("series"), data.get("volume"), data.get("chapter"),
                        data.get("title"), data.get("direction", "ltr"),
                        data.get("page_count"), data.get("profile", "default"),
                        int(data.get("first_seen_ns", 0)), now, now, now,
                    ),
                )
                return int(cur.lastrowid), True, True
            changed = (
                existing["source_size"] != data["source_size"]
                or existing["source_mtime_ns"] != data["source_mtime_ns"]
                or existing["source_sha256"] != data.get("source_sha256")
            )
            fields = {
                "source_size": data["source_size"],
                "source_mtime_ns": data["source_mtime_ns"],
                "source_sha256": data.get("source_sha256"),
                "series": data.get("series"),
                "volume": data.get("volume"),
                "chapter": data.get("chapter"),
                "title": data.get("title"),
                "direction": data.get("direction", existing["direction"]),
                "page_count": data.get("page_count"),
                "availability": "present",
                "last_seen_at": now,
                "updated_at": now,
            }
            if changed:
                # Any modified source needs review/reprocessing, with or without
                # an existing output; the old output is preserved until then.
                fields["job_state"] = "outdated"
            if preserve and changed:
                fields["output_relpath"] = existing["output_relpath"]
                fields["output_sha256"] = existing["output_sha256"]
                fields["output_size"] = existing["output_size"]
                fields["metadata_relpath"] = existing["metadata_relpath"]
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE books SET {sets} WHERE id=?", (*fields.values(), existing["id"]))
            return int(existing["id"]), False, changed
        finally:
            conn.close()

    def touch_book(self, book_id: int, *, source_size: int, source_mtime_ns: int) -> None:
        now = utcnow()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE books SET availability='present', source_size=?, source_mtime_ns=?, "
                "last_seen_at=?, updated_at=? WHERE id=?",
                (source_size, source_mtime_ns, now, now, book_id),
            )

    def mark_book_availability(self, book_id: int, availability: str, *, state: str | None = None) -> None:
        with self.transaction() as conn:
            if state:
                conn.execute(
                    "UPDATE books SET availability=?, job_state=?, updated_at=? WHERE id=?",
                    (availability, state, utcnow(), book_id),
                )
            else:
                conn.execute(
                    "UPDATE books SET availability=?, updated_at=? WHERE id=?",
                    (availability, utcnow(), book_id),
                )

    def merge_moved(self, old_id: int, duplicate_id: int, relative_path: str) -> bool:
        """Treat a new path as the moved old book; remove the duplicate row."""
        with self.transaction() as conn:
            old = conn.execute("SELECT * FROM books WHERE id=?", (old_id,)).fetchone()
            dup = conn.execute("SELECT * FROM books WHERE id=?", (duplicate_id,)).fetchone()
            if old is None or dup is None:
                return False
            active = conn.execute(
                "SELECT 1 FROM jobs WHERE book_id=? AND state IN "
                "('queued','detecting','exporting','validating','publishing')",
                (duplicate_id,),
            ).fetchone()
            if active or dup["output_relpath"]:
                return False
            conn.execute("DELETE FROM books WHERE id=?", (duplicate_id,))
            conn.execute(
                "UPDATE books SET relative_path=?, availability='present', "
                "job_state=CASE WHEN output_relpath IS NULL THEN 'discovered' ELSE 'outdated' END, "
                "updated_at=? WHERE id=?",
                (relative_path, utcnow(), old_id),
            )
            self._event(conn, old_id, None, "info", "moved",
                        f"source moved to {relative_path}")
            return True

    def move_book(self, book_id: int, library_id: str, relative_path: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE books SET library_id=?, relative_path=?, availability='present', "
                "job_state=CASE WHEN output_relpath IS NULL THEN 'discovered' ELSE 'outdated' END, "
                "updated_at=? WHERE id=?",
                (library_id, relative_path, utcnow(), book_id),
            )

    # ---- queue -----------------------------------------------------

    def active_job_for(self, book_id: int) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM jobs WHERE book_id=? AND state IN "
                "('queued','detecting','exporting','validating','publishing') "
                "ORDER BY id DESC LIMIT 1",
                (book_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def enqueue(self, book_id: int, *, priority: int = 0, action: str = "convert",
                max_attempts: int = 3, profile: str = "default") -> tuple[int, bool]:
        now = utcnow()
        with self.transaction() as conn:
            book = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
            if book is None:
                raise InputError(f"book {book_id} does not exist")
            if book["availability"] == "missing":
                raise InputError(f"book {book_id} source is missing")
            existing = conn.execute(
                "SELECT id FROM jobs WHERE book_id=? AND state IN "
                "('queued','detecting','exporting','validating','publishing') LIMIT 1",
                (book_id,),
            ).fetchone()
            if existing:
                return int(existing["id"]), False
            cur = conn.execute(
                "INSERT INTO jobs(book_id,state,action,priority,max_attempts,profile,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (book_id, "queued", action, priority, max_attempts, profile, now, now),
            )
            conn.execute("UPDATE books SET job_state='queued', updated_at=? WHERE id=?", (now, book_id))
            self._event(conn, book_id, int(cur.lastrowid), "info", "queued",
                        f"{action} queued")
            return int(cur.lastrowid), True
        return 0, False

    def claim_next(self, worker: str) -> dict[str, Any] | None:
        now = utcnow()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE state='queued' ORDER BY priority DESC, id ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE jobs SET state='detecting', stage='detecting', worker=?, "
                "started_at=COALESCE(started_at, ?), attempts=attempts+1, updated_at=? "
                "WHERE id=?",
                (worker, now, now, row["id"]),
            )
            conn.execute("UPDATE books SET job_state='detecting', updated_at=? WHERE id=?",
                         (now, row["book_id"]))
            self._event(conn, row["book_id"], row["id"], "info", "started", "job claimed")
            return dict(conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def set_stage(self, job_id: int, stage: str, *, progress: float | None = None,
                  message: str | None = None, event: bool = True) -> None:
        state = stage if stage in {"detecting", "exporting", "validating", "publishing"} else "detecting"
        now = utcnow()
        with self.transaction() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                return
            conn.execute(
                "UPDATE jobs SET state=?, stage=?, progress=COALESCE(?, progress), "
                "message=COALESCE(?, message), updated_at=? WHERE id=?",
                (state, stage, progress, message, now, job_id),
            )
            conn.execute("UPDATE books SET job_state=?, updated_at=? WHERE id=?",
                         (state, now, job["book_id"]))
            if message and event:
                self._event(conn, job["book_id"], job_id, "info", stage, message)

    def finish_job(self, job_id: int, *, review_required: bool, review_reasons: list[str],
                   output_relpath: str, output_sha256: str, output_size: int,
                   metadata_relpath: str, detector_version: str, exporter_version: str,
                   page_count: int, message: str | None = None) -> None:
        now = utcnow()
        state = "completed_with_warnings" if review_required else "completed"
        with self.transaction() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise InputError(f"job {job_id} does not exist")
            conn.execute(
                "UPDATE jobs SET state=?, stage='done', progress=1.0, message=?, error=NULL, "
                "finished_at=?, updated_at=? WHERE id=?",
                (state, message, now, now, job_id),
            )
            conn.execute(
                "UPDATE books SET job_state=?, review_required=?, review_reasons=?, "
                "output_relpath=?, output_sha256=?, output_size=?, metadata_relpath=?, "
                "detector_version=?, exporter_version=?, page_count=?, error=NULL, updated_at=? "
                "WHERE id=?",
                (state, int(review_required), _json(review_reasons), output_relpath,
                 output_sha256, output_size, metadata_relpath, detector_version,
                 exporter_version, page_count, now, job["book_id"]),
            )
            self._event(conn, job["book_id"], job_id, "info", state,
                        message or f"published {output_relpath}")

    def fail_job(self, job_id: int, error: str, *, retryable: bool = True) -> str:
        now = utcnow()
        with self.transaction() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                return "missing"
            cancel = bool(job["cancel_requested"])
            if cancel:
                state = "cancelled"
            elif retryable and job["attempts"] < job["max_attempts"]:
                state = "queued"
            else:
                state = "failed"
            conn.execute(
                "UPDATE jobs SET state=?, error=?, updated_at=?, "
                "finished_at=CASE WHEN ? IN ('failed','cancelled') THEN ? ELSE finished_at END "
                "WHERE id=?",
                (state, error, now, state, now, job_id),
            )
            conn.execute("UPDATE books SET job_state=?, error=?, updated_at=? WHERE id=?",
                         (state, error if state == "failed" else None, now, job["book_id"]))
            self._event(conn, job["book_id"], job_id, "error" if state == "failed" else "warning",
                        state, error)
            return state

    def cancel_job(self, job_id: int) -> str:
        now = utcnow()
        with self.transaction() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise InputError(f"job {job_id} does not exist")
            if job["state"] in ACTIVE_JOB_STATES:
                if job["state"] == "queued":
                    conn.execute(
                        "UPDATE jobs SET state='cancelled', cancel_requested=1, finished_at=?, "
                        "updated_at=? WHERE id=?",
                        (now, now, job_id),
                    )
                    conn.execute("UPDATE books SET job_state='cancelled', updated_at=? WHERE id=?",
                                 (now, job["book_id"]))
                else:
                    conn.execute(
                        "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                        (now, job_id),
                    )
                self._event(conn, job["book_id"], job_id, "warning", "cancelled",
                            "cancellation requested")
                return "cancelled"
            return str(job["state"])

    def cancel_requested(self, job_id: int) -> bool:
        conn = self.connect()
        try:
            row = conn.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
            return bool(row and row["cancel_requested"])
        finally:
            conn.close()

    def retry_job(self, job_id: int) -> int:
        now = utcnow()
        with self.transaction() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise InputError(f"job {job_id} does not exist")
            if job["state"] not in {"failed", "cancelled", "interrupted"}:
                raise InputError(f"job {job_id} in state {job['state']} cannot be retried")
            existing = conn.execute(
                "SELECT id FROM jobs WHERE book_id=? AND state IN "
                "('queued','detecting','exporting','validating','publishing') LIMIT 1",
                (job["book_id"],),
            ).fetchone()
            if existing:
                return int(existing["id"])
            conn.execute(
                "UPDATE jobs SET state='queued', stage=NULL, attempts=0, progress=0, "
                "error=NULL, message=NULL, cancel_requested=0, worker=NULL, started_at=NULL, "
                "finished_at=NULL, updated_at=? WHERE id=?",
                (now, job_id),
            )
            conn.execute("UPDATE books SET job_state='queued', error=NULL, updated_at=? WHERE id=?",
                         (now, job["book_id"]))
            self._event(conn, job["book_id"], job_id, "info", "retry", "job requeued")
            return job_id

    def recover_interrupted(self) -> list[int]:
        """Requeue jobs left active by a previous process."""
        recovered: list[int] = []
        now = utcnow()
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE state IN "
                "('detecting','exporting','validating','publishing')"
            ).fetchall()
            for job in rows:
                if job["attempts"] < job["max_attempts"]:
                    conn.execute(
                        "UPDATE jobs SET state='queued', stage=NULL, worker=NULL, "
                        "message='recovered after restart', error=NULL, updated_at=? WHERE id=?",
                        (now, job["id"]),
                    )
                    conn.execute("UPDATE books SET job_state='queued', updated_at=? WHERE id=?",
                                 (now, job["book_id"]))
                    self._event(conn, job["book_id"], job["id"], "warning", "recovered",
                                "interrupted job requeued after restart")
                    recovered.append(int(job["id"]))
                else:
                    conn.execute(
                        "UPDATE jobs SET state='failed', error='interrupted after restart', "
                        "finished_at=?, updated_at=? WHERE id=?",
                        (now, now, job["id"]),
                    )
                    conn.execute("UPDATE books SET job_state='failed', error=?, updated_at=? "
                                 "WHERE id=?",
                                 ("interrupted after restart", now, job["book_id"]))
        return recovered

    def clear_terminal_jobs(self) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM jobs WHERE state IN "
                "('completed','completed_with_warnings','needs_review','failed',"
                "'cancelled','interrupted')"
            )
            return int(cur.rowcount or 0)

    def _jobs_where(self, *, state: str | None, states: tuple[str, ...] | None,
                    search: str | None) -> tuple[str, list[Any]]:
        where: list[str] = []
        params: list[Any] = []
        if state:
            where.append("j.state=?"); params.append(state)
        if states:
            marks = ",".join("?" for _ in states)
            where.append(f"j.state IN ({marks})"); params.extend(states)
        if search:
            where.append("(b.title LIKE ? OR b.relative_path LIKE ? OR j.error LIKE ?)")
            pattern = f"%{search}%"
            params.extend([pattern, pattern, pattern])
        return (("WHERE " + " AND ".join(where)) if where else ""), params

    def count_jobs(self, *, state: str | None = None,
                   states: tuple[str, ...] | None = None,
                   search: str | None = None) -> int:
        clause, params = self._jobs_where(state=state, states=states, search=search)
        conn = self.connect()
        try:
            return int(conn.execute(
                "SELECT COUNT(*) FROM jobs j JOIN books b ON b.id=j.book_id "
                f"{clause}", params
            ).fetchone()[0])
        finally:
            conn.close()

    def list_jobs(self, *, state: str | None = None, limit: int = 100,
                  offset: int = 0, states: tuple[str, ...] | None = None,
                  search: str | None = None) -> list[dict[str, Any]]:
        clause, params = self._jobs_where(state=state, states=states, search=search)
        order = "j.priority DESC, j.id ASC" if state in {
            "queued", "detecting", "exporting", "validating", "publishing"
        } or states else "j.id DESC"
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT j.*, b.relative_path, b.title, b.library_id, "
                "l.logical_id FROM jobs j JOIN books b ON b.id=j.book_id "
                "LEFT JOIN logical_books l ON l.book_id=b.id "
                f"{clause} ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def set_job_priority(self, job_id: int, priority: int) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE jobs SET priority=?, updated_at=? WHERE id=? AND state='queued'",
                (priority, utcnow(), job_id),
            )

    def get_job(self, job_id: int) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT j.*, b.relative_path, b.title, b.library_id FROM jobs j "
                "JOIN books b ON b.id=j.book_id WHERE j.id=?",
                (job_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _events_where(self, *, book_id: int | None, level: str | None,
                      search: str | None) -> tuple[str, list[Any]]:
        where: list[str] = []
        params: list[Any] = []
        if book_id is not None:
            where.append("book_id=?"); params.append(book_id)
        if level:
            where.append("level=?"); params.append(level)
        if search:
            where.append("(event LIKE ? OR message LIKE ?)")
            pattern = f"%{search}%"
            params.extend([pattern, pattern])
        return (("WHERE " + " AND ".join(where)) if where else ""), params

    def count_events(self, *, book_id: int | None = None, level: str | None = None,
                     search: str | None = None) -> int:
        clause, params = self._events_where(book_id=book_id, level=level, search=search)
        conn = self.connect()
        try:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM events {clause}", params
            ).fetchone()[0])
        finally:
            conn.close()

    def events(self, *, limit: int = 50, book_id: int | None = None,
               offset: int = 0, level: str | None = None,
               search: str | None = None) -> list[dict[str, Any]]:
        clause, params = self._events_where(book_id=book_id, level=level, search=search)
        conn = self.connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM events {clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def output_path_owner(self, relpath: str, book_id: int) -> int | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT id FROM books WHERE output_relpath=? AND id<>? LIMIT 1",
                (relpath, book_id),
            ).fetchone()
            return int(row["id"]) if row else None
        finally:
            conn.close()

    def metadata_path_owner(self, relpath: str, book_id: int) -> int | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT id FROM books WHERE metadata_relpath=? AND id<>? LIMIT 1",
                (relpath, book_id),
            ).fetchone()
            return int(row["id"]) if row else None
        finally:
            conn.close()

    def record_publication(
        self, book_id: int, *, job_id: int | None, review_required: bool,
        review_reasons: list[str], output_relpath: str, output_sha256: str,
        output_size: int, metadata_relpath: str, detector_version: str,
        exporter_version: str, page_count: int, state_override: str | None = None,
    ) -> None:
        now = utcnow()
        state = state_override or ("completed_with_warnings" if review_required else "completed")
        with self.transaction() as conn:
            conn.execute(
                "UPDATE books SET job_state=?, review_required=?, review_reasons=?, "
                "output_relpath=?, output_sha256=?, output_size=?, metadata_relpath=?, "
                "detector_version=?, exporter_version=?, page_count=?, error=NULL, updated_at=? "
                "WHERE id=?",
                (state, int(review_required), _json(review_reasons), output_relpath,
                 output_sha256, output_size, metadata_relpath, detector_version,
                 exporter_version, page_count, now, book_id),
            )
            event_job_id = None
            if job_id is not None:
                job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                if job is not None:
                    event_job_id = int(job_id)
                    if job["state"] in {
                        "queued", "detecting", "exporting", "validating", "publishing",
                        "interrupted",
                    }:
                        conn.execute(
                            "UPDATE jobs SET state=?, stage='done', progress=1.0, "
                            "finished_at=?, updated_at=? WHERE id=?",
                            (state, now, now, job_id),
                        )
            if state == "needs_review":
                self._event(
                    conn, book_id, event_job_id, "warning", "review_blocked",
                    "detection saved; publication blocked pending review",
                )
            else:
                self._event(
                    conn, book_id, event_job_id, "info", "published",
                    f"published {output_relpath}",
                )

    def mark_output_missing(self, book_id: int, reason: str) -> None:
        now = utcnow()
        with self.transaction() as conn:
            book = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
            if book is None:
                return
            reasons = []
            try:
                reasons = json.loads(book["review_reasons"] or "[]")
            except json.JSONDecodeError:
                pass
            if reason not in reasons:
                reasons.append(reason)
            conn.execute(
                "UPDATE books SET review_required=1, review_reasons=?, job_state='needs_review', "
                "error=?, updated_at=? WHERE id=?",
                (_json(reasons), reason, now, book_id),
            )
            self._event(conn, book_id, None, "error", "output_missing", reason)

    def _event(self, conn: sqlite3.Connection, book_id: int | None, job_id: int | None,
               level: str, event: str, message: str | None = None,
               data: Any = None) -> None:
        conn.execute(
            "INSERT INTO events(book_id,job_id,level,event,message,data,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (book_id, job_id, level, event, message,
             _json(data) if data is not None else None, utcnow()),
        )

    def log_event(self, level: str, event: str, message: str | None = None,
                  *, book_id: int | None = None, job_id: int | None = None,
                  data: Any = None) -> None:
        with self.transaction() as conn:
            self._event(conn, book_id, job_id, level, event, message, data)


def normalize_metadata_key(value: str | None) -> str:
    import re
    import unicodedata
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()
