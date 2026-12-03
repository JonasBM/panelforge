"""Safe cross-filesystem publication and restart reconciliation.

Output and metadata may live on different filesystems, so a single atomic
rename cannot cover both. A conversion is staged next to its metadata, the KFX
is copied to a temporary file on the output filesystem and renamed, then the
staged metadata is promoted. A manifest records the intended output hash; a
restart finalizes a publication whose output exists and matches, and never
deletes the last valid output.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .db import Database
from .settings import ServiceSettings

log = logging.getLogger("panelforge.publication")

MANIFEST_SCHEMA = "panelforge.manifest"
MANIFEST_VERSION = 1


@dataclass
class Publication:
    output_relpath: str
    output_path: Path
    output_sha256: str
    output_size: int
    metadata_relpath: str
    metadata_dir: Path
    manifest: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_relpath": self.output_relpath,
            "output_path": str(self.output_path),
            "output_sha256": self.output_sha256,
            "output_size": self.output_size,
            "metadata_relpath": self.metadata_relpath,
        }


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def safe_join(root: Path, relative: str) -> Path:
    root = root.resolve()
    path = (root / relative).resolve()
    if path != root and not path.is_relative_to(root):
        raise ValueError(f"path escapes root: {relative!r}")
    return path


def output_relpath(settings: ServiceSettings, db: Database, *, library_id: str,
                   relative_path: str, sha256: str, book_id: int) -> str:
    base = Path(relative_path).with_suffix(".kfx")
    if len(settings.libraries) > 1:
        base = Path(library_id) / base
    rel = base.as_posix()
    if db.output_path_owner(rel, book_id) is not None:
        base = base.with_name(f"{base.stem}-{sha256[:8]}.kfx")
        rel = base.as_posix()
    return rel


def metadata_relpath(db: Database, *, library_id: str, relative_path: str,
                     sha256: str, book_id: int) -> str:
    base = Path(library_id) / Path(relative_path).with_suffix("")
    rel = base.as_posix()
    if db.metadata_path_owner(rel, book_id) is not None:
        base = Path(f"{base.as_posix()}-{sha256[:8]}")
        rel = base.as_posix()
    return rel


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(value, fh, indent=2, default=str)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _copy_atomic(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with source.open("rb") as src, tmp.open("wb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, destination)
        _fsync_dir(destination.parent)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def publish(
    settings: ServiceSettings,
    db: Database,
    *,
    book: dict[str, Any],
    job_id: int | None,
    kfx_path: Path,
    panels_json: str,
    detection_report: dict[str, Any],
    previews: dict[str, bytes],
    source_sha256: str,
    detector_version: str,
    exporter_version: str,
    review_required: bool,
    review_reasons: list[str],
    page_count: int | None = None,
    publish_output: bool = True,
) -> Publication:
    out_rel = output_relpath(
        settings, db, library_id=book["library_id"],
        relative_path=book["relative_path"], sha256=source_sha256, book_id=book["id"],
    )
    meta_rel = metadata_relpath(
        db, library_id=book["library_id"],
        relative_path=book["relative_path"], sha256=source_sha256, book_id=book["id"],
    )
    out_path = safe_join(settings.output_dir, out_rel)
    meta_dir = safe_join(settings.metadata_dir, meta_rel)
    meta_dir.mkdir(parents=True, exist_ok=True)
    staging = meta_dir / f".staging-{job_id or 0}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=True)
    output_published = False
    try:
        (staging / "panels.json").write_text(panels_json, encoding="utf-8")
        _write_json(staging / "report.json", detection_report)
        if previews:
            pdir = staging / "previews"
            pdir.mkdir()
            for name, data in previews.items():
                (pdir / name).write_bytes(data)
        # Preserve existing manual corrections across re-exports.
        existing_overrides = meta_dir / "overrides.json"
        if existing_overrides.is_file():
            shutil.copy2(existing_overrides, staging / "overrides.json")

        work_sha, work_size = _sha256_file(kfx_path)
        manifest: dict[str, Any] = {
            "schema": MANIFEST_SCHEMA,
            "version": MANIFEST_VERSION,
            "status": "staging" if publish_output else "needs_review",
            "library_id": book["library_id"],
            "relative_path": book["relative_path"],
            "source_sha256": source_sha256,
            "source_size": book["source_size"],
            "page_count": page_count if page_count is not None else book["page_count"],
            "direction": book["direction"],
            "output_relpath": out_rel,
            "output_sha256": work_sha,
            "output_size": work_size,
            "metadata_relpath": meta_rel,
            "detector_version": detector_version,
            "exporter_version": exporter_version,
            "review_required": review_required,
            "review_reasons": review_reasons,
            "job_id": job_id,
            "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _write_json(staging / "manifest.json", manifest)

        if publish_output:
            _copy_atomic(kfx_path, out_path)
            output_published = True
            published_sha, published_size = _sha256_file(out_path)
            if published_sha != work_sha or published_size != work_size:
                raise RuntimeError("published KFX checksum mismatch")
            manifest["status"] = "complete"
        else:
            manifest["status"] = "needs_review"
            manifest["output_relpath"] = ""
            manifest["output_sha256"] = ""
            manifest["output_size"] = 0
        _write_json(staging / "manifest.json", manifest)

        # Promote metadata. panels/report/manifest last so a crash leaves a
        # recognisable staging directory for reconciliation.
        if (staging / "previews").is_dir():
            old = meta_dir / "previews"
            if old.exists():
                shutil.rmtree(old)
            os.replace(staging / "previews", old)
        if (staging / "overrides.json").is_file():
            os.replace(staging / "overrides.json", meta_dir / "overrides.json")
        for name in ("panels.json", "report.json", "manifest.json"):
            os.replace(staging / name, meta_dir / name)
        _fsync_dir(meta_dir)
        staging.rmdir()

        db.record_publication(
            book["id"], job_id=job_id, review_required=review_required,
            review_reasons=review_reasons,
            output_relpath=out_rel if publish_output else "",
            output_sha256=work_sha if publish_output else "",
            output_size=work_size if publish_output else 0,
            metadata_relpath=meta_rel, detector_version=detector_version,
            exporter_version=exporter_version,
            page_count=page_count if page_count is not None else (book["page_count"] or 0),
            state_override=None if publish_output else "needs_review",
        )
        return Publication(out_rel if publish_output else "", out_path,
                           work_sha if publish_output else "", work_size if publish_output else 0,
                           meta_rel, meta_dir, manifest)
    finally:
        # Before the output is published, staging can be discarded safely. After
        # it is published, keep staging so restart reconciliation can finish the
        # metadata promotion (or report the mismatch).
        if staging.exists() and not output_published:
            shutil.rmtree(staging, ignore_errors=True)


def read_manifest(metadata_dir: Path) -> dict[str, Any] | None:
    path = metadata_dir / "manifest.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def reconcile_publications(settings: ServiceSettings, db: Database) -> list[str]:
    """Finalize staged publications whose output is valid; flag missing output."""
    messages: list[str] = []
    if settings.metadata_dir.is_dir():
        for staging in settings.metadata_dir.rglob(".staging-*"):
            if not staging.is_dir():
                continue
            manifest = read_manifest(staging)
            if not manifest:
                continue
            try:
                out_path = safe_join(settings.output_dir, manifest["output_relpath"])
            except (KeyError, ValueError):
                continue
            if out_path.is_file():
                sha, size = _sha256_file(out_path)
                if sha == manifest.get("output_sha256") and size == manifest.get("output_size"):
                    manifest["status"] = "complete"
                    _write_json(staging / "manifest.json", manifest)
                    meta_dir = staging.parent
                    if (staging / "previews").is_dir():
                        old = meta_dir / "previews"
                        if old.exists():
                            shutil.rmtree(old)
                        os.replace(staging / "previews", old)
                    for name in ("overrides.json", "panels.json", "report.json", "manifest.json"):
                        if (staging / name).is_file():
                            os.replace(staging / name, meta_dir / name)
                    staging.rmdir()
                    book = db.find_book(manifest.get("library_id"), manifest.get("relative_path"))
                    if book:
                        db.record_publication(
                            book["id"], job_id=manifest.get("job_id"),
                            review_required=bool(manifest.get("review_required")),
                            review_reasons=list(manifest.get("review_reasons") or []),
                            output_relpath=manifest["output_relpath"],
                            output_sha256=manifest["output_sha256"],
                            output_size=manifest["output_size"],
                            metadata_relpath=manifest["metadata_relpath"],
                            detector_version=manifest.get("detector_version") or "",
                            exporter_version=manifest.get("exporter_version") or "",
                            page_count=int(manifest.get("page_count") or book["page_count"] or 0),
                        )
                    messages.append(f"finalized publication {manifest['output_relpath']}")
                    continue
            age_hours = (time.time() - staging.stat().st_mtime) / 3600.0
            if age_hours >= settings.work_retention_hours:
                shutil.rmtree(staging, ignore_errors=True)
                messages.append(f"discarded stale staging {staging}")

    # Complete manifests whose database row lost its publication fields (for
    # example a crash after metadata promotion or a restored older DB).
    if settings.metadata_dir.is_dir():
        for manifest_path in settings.metadata_dir.rglob("manifest.json"):
            if any(part.startswith(".staging-") for part in manifest_path.parts):
                continue
            manifest = read_manifest(manifest_path.parent)
            if not manifest or manifest.get("status") != "complete":
                continue
            book = db.find_book(manifest.get("library_id"), manifest.get("relative_path"))
            if not book:
                continue
            if book.get("output_relpath"):
                try:
                    if safe_join(settings.output_dir, book["output_relpath"]).is_file():
                        continue
                except ValueError:
                    pass
            try:
                out_path = safe_join(settings.output_dir, manifest["output_relpath"])
            except (KeyError, ValueError):
                continue
            if out_path.is_file():
                sha, size = _sha256_file(out_path)
                if sha == manifest.get("output_sha256") and size == manifest.get("output_size"):
                    db.record_publication(
                        book["id"], job_id=None,
                        review_required=bool(manifest.get("review_required")),
                        review_reasons=list(manifest.get("review_reasons") or []),
                        output_relpath=manifest["output_relpath"],
                        output_sha256=manifest["output_sha256"],
                        output_size=int(manifest["output_size"]),
                        metadata_relpath=manifest.get("metadata_relpath")
                        or str(manifest_path.parent.relative_to(settings.metadata_dir)),
                        detector_version=manifest.get("detector_version") or "",
                        exporter_version=manifest.get("exporter_version") or "",
                        page_count=int(manifest.get("page_count") or book["page_count"] or 0),
                    )
                    messages.append(f"recovered publication {manifest['output_relpath']}")

    for book in db.list_books(limit=1_000_000):
        if book["output_relpath"]:
            try:
                path = safe_join(settings.output_dir, book["output_relpath"])
            except ValueError:
                path = None
            if (path is None or not path.is_file()) and book["job_state"] not in {
                "needs_review", "failed"
            }:
                db.mark_output_missing(book["id"], "output file missing")
                messages.append(f"output missing for book {book['id']}")
    return messages


def cleanup_work(settings: ServiceSettings) -> int:
    removed = 0
    jobs_dir = settings.work_dir / "jobs"
    if not jobs_dir.is_dir():
        return 0
    cutoff = time.time() - settings.work_retention_hours * 3600
    for child in jobs_dir.iterdir():
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
