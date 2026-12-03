"""Rebuild the database index from source libraries and durable manifests."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .db import Database
from .publication import _sha256_file, read_manifest, safe_join
from .scanner import scan_once
from .settings import ServiceSettings

log = logging.getLogger("panelforge.reindex")


def reindex(settings: ServiceSettings, db: Database) -> dict[str, Any]:
    """Discover sources, then attach existing outputs from metadata manifests.

    Used after database loss or restore. No source archive is modified and no
    conversion is performed.
    """
    scan_once(settings, db, enqueue=False)
    index: dict[tuple[str, str, str], tuple[Path, dict[str, Any]]] = {}
    if settings.metadata_dir.is_dir():
        for manifest_path in settings.metadata_dir.rglob("manifest.json"):
            manifest = read_manifest(manifest_path.parent)
            if not manifest or not manifest.get("output_relpath"):
                continue
            key = (
                str(manifest.get("library_id")),
                str(manifest.get("relative_path")),
                str(manifest.get("source_sha256")),
            )
            index[key] = (manifest_path.parent, manifest)
    recovered = 0
    warnings: list[str] = []
    for book in db.list_books(limit=1_000_000):
        if book.get("output_relpath"):
            continue
        key = (book["library_id"], book["relative_path"], book.get("source_sha256") or "")
        found = index.get(key)
        if found is None:
            continue
        meta_dir, manifest = found
        try:
            output = safe_join(settings.output_dir, manifest["output_relpath"])
        except (KeyError, ValueError):
            warnings.append(f"{book['relative_path']}: invalid manifest output path")
            continue
        if not output.is_file():
            db.mark_output_missing(book["id"], "output missing during reindex")
            warnings.append(f"{book['relative_path']}: manifest output missing")
            continue
        sha, size = _sha256_file(output)
        if sha != manifest.get("output_sha256") or size != manifest.get("output_size"):
            db.mark_output_missing(book["id"], "output checksum mismatch during reindex")
            warnings.append(f"{book['relative_path']}: manifest output checksum mismatch")
            continue
        db.record_publication(
            book["id"], job_id=manifest.get("job_id"),
            review_required=bool(manifest.get("review_required")),
            review_reasons=list(manifest.get("review_reasons") or []),
            output_relpath=manifest["output_relpath"],
            output_sha256=manifest["output_sha256"],
            output_size=int(manifest["output_size"]),
            metadata_relpath=manifest.get("metadata_relpath")
            or str(meta_dir.relative_to(settings.metadata_dir)),
            detector_version=manifest.get("detector_version") or "",
            exporter_version=manifest.get("exporter_version") or "",
            page_count=int(manifest.get("page_count") or book["page_count"] or 0),
        )
        recovered += 1
    return {"recovered": recovered, "warnings": warnings}
