"""Incremental, read-only library discovery."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..cbz import open_archive, resolve_direction
from ..errors import InputError
from ..metadata.config import MetadataConfig
from ..metadata.enrich import resolve_metadata
from ..metadata.filenames import parse_filename
from .db import Database
from .settings import LibraryConfig, ServiceSettings

log = logging.getLogger("panelforge.scanner")

ARCHIVE_SUFFIXES = {".cbz", ".zip"}
SKIP_DIRS = {"@eadir", "#recycle", ".recycle", "__macosx", "$recycle.bin", ".trash"}
_scan_lock = threading.Lock()


@dataclass
class ScanSummary:
    started_at: str
    libraries: int = 0
    files_seen: int = 0
    new_books: int = 0
    changed_books: int = 0
    moved_books: int = 0
    missing_books: int = 0
    unstable_skipped: int = 0
    queued: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "libraries": self.libraries,
            "files_seen": self.files_seen,
            "new_books": self.new_books,
            "changed_books": self.changed_books,
            "moved_books": self.moved_books,
            "missing_books": self.missing_books,
            "unstable_skipped": self.unstable_skipped,
            "queued": self.queued,
            "errors": list(self.errors),
        }


def identify(archive, library: LibraryConfig, relative_path: str) -> dict[str, Any]:
    ci = archive.comicinfo
    stem = Path(relative_path).stem
    parent_path = Path(relative_path).parent
    parent = parent_path.name
    parent_parent = parent_path.parent.name
    parsed = parse_filename(stem, parent, parent_parent=parent_parent)
    series = ci.series or parsed.series or parent or stem
    volume = ci.volume or parsed.volume or None
    chapter = ci.number or parsed.chapter or None
    title = ci.title or parsed.title or stem
    direction, _source = resolve_direction(archive, default=library.default_direction)
    return {
        "series": series or None,
        "volume": str(volume) if volume else None,
        "chapter": str(chapter) if chapter else None,
        "title": title or stem,
        "direction": direction,
    }


def _excluded(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return True
    for root in roots:
        try:
            if resolved == root.resolve() or resolved.is_relative_to(root.resolve()):
                return True
        except (OSError, ValueError):
            continue
    return False


def _should_enqueue(settings: ServiceSettings, db: Database, library: LibraryConfig,
                    book: dict[str, Any], *, created: bool, changed: bool) -> bool:
    if not settings.automation_enabled:
        return False
    if db.is_source_suppressed(int(book["id"])):
        return False
    policy = library.automation
    if policy == "manual":
        return False
    state = book.get("job_state")
    if state in {"queued", "detecting", "exporting", "validating", "publishing",
                 "source_missing", "failed", "cancelled"}:
        return False
    if policy == "auto":
        return state in {"discovered", "outdated"} or changed
    if policy == "new":
        since = int(library.automation_since_ns or 0)
        return created and int(book.get("first_seen_ns") or 0) >= since
    return False


def scan_once(settings: ServiceSettings, db: Database, *, enqueue: bool = True) -> ScanSummary:
    """Discover new/changed/moved/missing archives and optionally queue work."""
    with _scan_lock:
        summary = ScanSummary(started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        settings.validate()
        db.sync_libraries(settings.libraries)
        excluded = [settings.output_dir, settings.metadata_dir, settings.work_dir,
                    settings.config_dir, settings.cwa.exchange_dir]
        for library in settings.libraries:
            if not library.enabled:
                continue
            summary.libraries += 1
            root = library.path
            if not root.is_dir():
                summary.errors.append(f"library {library.id}: path is not a directory: {root}")
                continue
            seen_ids: set[int] = set()
            scanned_by_sha: dict[str, tuple[int, str, bool]] = {}
            try:
                walker = os.walk(root, followlinks=False)
                for dir_path, dirs, files in walker:
                    dirs[:] = [
                        d for d in dirs
                        if not d.startswith(".") and d.casefold() not in SKIP_DIRS
                        and not _excluded(Path(dir_path) / d, excluded)
                    ]
                    for name in files:
                        if name.startswith("."):
                            continue
                        path = Path(dir_path) / name
                        if path.suffix.casefold() not in ARCHIVE_SUFFIXES or path.is_symlink():
                            continue
                        summary.files_seen += 1
                        try:
                            rel = path.relative_to(root).as_posix()
                            st = path.stat()
                            if time.time() - st.st_mtime < settings.min_file_age_seconds:
                                summary.unstable_skipped += 1
                                continue
                            existing = db.find_book(library.id, rel)
                            if (existing and existing["source_size"] == st.st_size
                                    and existing["source_mtime_ns"] == st.st_mtime_ns):
                                db.touch_book(existing["id"], source_size=st.st_size,
                                              source_mtime_ns=st.st_mtime_ns)
                                seen_ids.add(existing["id"])
                                if existing.get("source_sha256"):
                                    scanned_by_sha[existing["source_sha256"]] = (
                                        existing["id"], rel, False
                                    )
                                if enqueue and _should_enqueue(
                                    settings, db, library, existing, created=False, changed=False
                                ):
                                    try:
                                        _job, newly = db.enqueue(
                                            existing["id"],
                                            max_attempts=settings.max_attempts,
                                            profile=settings.profile,
                                        )
                                        if newly:
                                            summary.queued += 1
                                    except InputError as exc:
                                        summary.errors.append(f"{rel}: {exc}")
                                continue
                            archive = open_archive(path)
                            meta = identify(archive, library, rel)
                            meta["series"] = db.resolve_series_alias(
                                library.id, meta.get("series")
                            )
                            data = {
                                "library_id": library.id,
                                "relative_path": rel,
                                "source_size": st.st_size,
                                "source_mtime_ns": st.st_mtime_ns,
                                "source_sha256": archive.sha256,
                                "page_count": archive.page_count,
                                "profile": settings.profile,
                                "first_seen_ns": time.time_ns(),
                                **meta,
                            }
                            book_id, created, changed = db.upsert_book(data)
                            try:
                                local_meta = resolve_metadata(
                                    archive,
                                    parse_filename(
                                        Path(rel).stem, Path(rel).parent.name,
                                        parent_parent=Path(rel).parent.parent.name,
                                    ),
                                    parent=Path(rel).parent.name,
                                    parent_parent=Path(rel).parent.parent.name,
                                    config=MetadataConfig(enabled=False),
                                ).metadata
                                local_meta.series = str(meta.get("series") or local_meta.series)
                                db.upsert_book_metadata(book_id, local_meta.to_dict())
                            except Exception as exc:
                                log.warning("metadata scan failed for %s: %s", rel, exc)
                            st2 = path.stat()
                            if st2.st_size != st.st_size or st2.st_mtime_ns != st.st_mtime_ns:
                                summary.unstable_skipped += 1
                                continue
                            seen_ids.add(book_id)
                            scanned_by_sha[archive.sha256] = (book_id, rel, created)
                            if created:
                                summary.new_books += 1
                                db.log_event("info", "discovered",
                                             f"new archive {rel}", book_id=book_id)
                            elif changed:
                                summary.changed_books += 1
                                db.log_event("warning", "changed",
                                             f"source changed: {rel}", book_id=book_id)
                            book = db.get_book(book_id) or {}
                            if enqueue and _should_enqueue(
                                settings, db, library, book, created=created, changed=changed
                            ):
                                try:
                                    _job, newly = db.enqueue(
                                        book_id, max_attempts=settings.max_attempts,
                                        profile=settings.profile,
                                    )
                                    if newly:
                                        summary.queued += 1
                                except InputError as exc:
                                    summary.errors.append(f"{rel}: {exc}")
                        except (InputError, OSError) as exc:
                            summary.errors.append(f"{path}: {exc}")
                            log.warning("scan error %s: %s", path, exc)
            except OSError as exc:
                summary.errors.append(f"library {library.id}: {exc}")

            # Missing and moved detection. Output is never deleted.
            for book in db.list_books(library_id=library.id, limit=1_000_000):
                if book["id"] in seen_ids or book["availability"] == "missing":
                    continue
                logical = db.get_logical_book(int(book["id"]))
                if logical and logical.get("source_kind") == "virtual":
                    continue
                sha = book.get("source_sha256")
                moved = scanned_by_sha.get(sha) if sha else None
                if moved and moved[0] != book["id"]:
                    new_id, new_rel, created_new = moved
                    if created_new and db.merge_moved(book["id"], new_id, new_rel):
                        summary.moved_books += 1
                        seen_ids.add(book["id"])
                        seen_ids.add(new_id)
                        continue
                db.mark_book_availability(book["id"], "missing", state="source_missing")
                summary.missing_books += 1
                db.log_event("warning", "source_missing",
                             f"source archive missing: {book['relative_path']}",
                             book_id=book["id"])

        db.set_state("last_scan", summary.started_at)
        db.set_state("last_scan_summary", __import__("json").dumps(summary.to_dict()))
        return summary
