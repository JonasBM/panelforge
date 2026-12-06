"""Single sequential processing worker and restart recovery."""

from __future__ import annotations

import hashlib
import json
import logging
import multiprocessing
import os
import shutil
import time
from pathlib import Path
from typing import Any

from ..cbz import ComicInfo, open_archive
from ..detection.framing import frame_panel_set, geometry_margin, text_boxes_from_report
from ..detection.kumiko import KUMIKO_VERSION, KumikoDetector
from ..detection.review import apply_review_severities, reconcile_after_framing
from ..errors import InputError, PanelDataError
from ..exporters import export_kfx
from ..exporters.kfx import KFX_EXPORTER_VERSION
from ..imaging import load_pages, pages_to_descriptors
from ..metadata.cache import MetadataCache
from ..metadata.config import MetadataConfig
from ..metadata.cover import extract_cover
from ..metadata.enrich import resolve_metadata
from ..metadata.filenames import FilenameInfo, parse_filename, parse_volume
from ..metadata.model import BookMetadata
from ..metadata.opf import build_opf
from ..models import PanelSet
from ..organization.identity import LogicalIdentity
from ..preview import render_previews
from ..validation import validate_kfx
from . import cwa
from .db import Database
from .overrides import apply_overrides, load_overrides
from .publication import (
    Publication,
    cleanup_work,
    metadata_relpath,
    publish,
    read_manifest,
    reconcile_publications,
    safe_join,
)
from .settings import ServiceSettings

log = logging.getLogger("panelforge.worker")


class JobCancelled(Exception):
    pass


class SourceChanged(Exception):
    pass


class _VirtualArchive:
    """Minimal archive view for the shared metadata resolution pipeline."""

    comicinfo = ComicInfo()
    comicinfo_sha256 = None
    comicinfo_xml = None

    def __init__(self, page_count: int) -> None:
        self.page_count = page_count

    @staticmethod
    def cover_index() -> int:
        return 0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_cancel(db: Database, job_id: int) -> None:
    if db.cancel_requested(job_id):
        raise JobCancelled()


def _detector_identity(settings: ServiceSettings) -> str:
    if settings.detector == "model":
        from ..detection.inference import load_model
        from ..detection.model import MODEL_DETECTOR_VERSION

        spec = load_model(settings.model_dir, verify=False)
        return f"model:{MODEL_DETECTOR_VERSION}:{spec.version}:{settings.inference_backend}"
    if settings.detector == "hybrid":
        from ..detection.hybrid import HYBRID_VERSION
        from ..detection.inference import load_model

        spec = load_model(settings.model_dir, verify=False)
        return f"hybrid:{HYBRID_VERSION}:{spec.version}:{settings.inference_backend}"
    if settings.detector == "multipass":
        from ..detection.inference import load_model
        from ..detection.multipass import MULTIPASS_VERSION

        spec = load_model(settings.model_dir, verify=False)
        return f"multipass:{MULTIPASS_VERSION}:{spec.version}:{settings.inference_backend}"
    return KUMIKO_VERSION


def _resolve_metadata_core(
    settings: ServiceSettings, db, book: dict[str, Any], archive, parsed: FilenameInfo,
    *, parent: str, parent_parent: str, overrides: dict[str, Any],
) -> tuple[BookMetadata, list[str]]:
    existing = None
    try:
        existing = db.get_book_metadata(int(book["id"]))
    except Exception:
        existing = None
    base_overrides = dict(overrides)
    if existing:
        ids = {
            key: str(value)
            for key, value in (existing.get("external_ids") or {}).items()
            if value
        }
        if ids:
            base_overrides.setdefault("identifiers", ids)
    try:
        cache = MetadataCache(settings.metadata_cache_path)
        resolution = resolve_metadata(
            archive, parsed, parent=parent, parent_parent=parent_parent,
            overrides=base_overrides, config=settings.metadata, cache=cache,
        )
        return resolution.metadata, resolution.warnings
    except Exception as exc:
        # Metadata is optional; never fail a conversion because a provider
        # cache or optional public service is unavailable.
        local = resolve_metadata(
            archive, parsed, parent=parent, parent_parent=parent_parent,
            overrides=base_overrides, config=MetadataConfig(enabled=False),
            cache=None,
        )
        return local.metadata, [f"metadata enrichment skipped: {exc}"] + local.warnings


def _resolve_book_metadata(settings: ServiceSettings, db, book: dict[str, Any],
                            archive, source: Path):
    relative = Path(book["relative_path"])
    parsed = parse_filename(
        relative.stem, relative.parent.name,
        parent_parent=relative.parent.parent.name,
    )
    return _resolve_metadata_core(
        settings, db, book, archive, parsed,
        parent=relative.parent.name,
        parent_parent=relative.parent.parent.name,
        overrides={},
    )


def _resolve_virtual_metadata(
    settings: ServiceSettings, db, book: dict[str, Any], page_count: int
) -> tuple[BookMetadata, list[str]]:
    """Resolve volume-level metadata through the shared physical-book pipeline."""
    logical = db.get_logical_book(int(book["id"])) or {}
    try:
        plan = json.loads(logical.get("plan_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        plan = {}
    relative = Path(book["relative_path"])
    series = str(plan.get("series") or book.get("series") or "")
    volume = str(plan.get("volume") or book.get("volume") or "")
    chapter = str(plan.get("chapter") or "")
    chapter_kind = str(plan.get("chapter_kind") or "none")
    title = str(plan.get("title") or book.get("title") or relative.stem)
    edition = str(plan.get("edition") or logical.get("edition") or "")
    language = str(plan.get("language") or logical.get("language") or "")
    volume_sort = parse_volume(volume)
    chapter_sort = parse_volume(chapter) if chapter_kind not in {"special", "range"} else None
    parsed = FilenameInfo(
        series=series, title=title, volume=volume, volume_sort=volume_sort,
        chapter=chapter, chapter_sort=chapter_sort,
        chapter_kind=chapter_kind, special=chapter_kind in {"special", "range"},
    )
    overrides: dict[str, Any] = {
        "title": title,
        "series": series,
        "volume": volume,
        "chapter": chapter,
        "chapter_kind": chapter_kind,
    }
    if edition:
        overrides["edition"] = edition
    if language:
        overrides["language"] = language
    if volume_sort is not None:
        overrides["volume_sort"] = volume_sort
    if chapter_sort is not None:
        overrides["chapter_sort"] = chapter_sort
    return _resolve_metadata_core(
        settings, db, book, _VirtualArchive(page_count), parsed,
        parent=relative.parent.name,
        parent_parent=relative.parent.parent.name,
        overrides=overrides,
    )


def _framing_margin(settings: ServiceSettings) -> float:
    return geometry_margin(settings.framing)


def _handoff_to_cwa(settings: ServiceSettings, db: Database, book: dict[str, Any],
                    publication: Publication, *, opf_bytes: bytes,
                    cover_bytes: bytes, cover_extension: str,
                    metadata: BookMetadata, job_id: int) -> None:
    """Submit only a committed, validated publication, with traceable events."""
    if not settings.cwa.enabled or not publication.output_relpath:
        return
    if not publication.output_path.is_file() or not publication.output_sha256:
        db.log_event(
            "error", "cwa_not_eligible",
            "CWA handoff skipped: no committed validated output",
            book_id=book["id"], job_id=job_id,
        )
        return
    try:
        result = cwa.submit_book(
            settings, db, book=book, kfx=publication.output_path,
            opf_bytes=opf_bytes, cover_bytes=cover_bytes,
            cover_extension=cover_extension, metadata=metadata,
        )
        status = str((result or {}).get("status") or "pending")
        db.log_event(
            "info", "cwa_handoff", f"CWA handoff {status}",
            book_id=book["id"], job_id=job_id,
        )
    except Exception as exc:
        log.warning("CWA handoff failed for book %s: %s", book["id"], exc)
        try:
            cwa.record_failure(
                settings, db, book=book, kfx=publication.output_path, error=str(exc),
            )
        except Exception:
            log.exception("could not record CWA handoff failure")
        db.log_event(
            "error", "cwa_handoff_failed", "CWA handoff failed",
            book_id=book["id"], job_id=job_id,
        )


def _source_path(settings: ServiceSettings, book: dict[str, Any]) -> Path:
    library = settings.library(book["library_id"])
    path = safe_join(library.path, book["relative_path"])
    if not path.is_file():
        raise FileNotFoundError(path)
    return path


def _cached_panels(settings: ServiceSettings, db: Database, book: dict[str, Any],
                   source_sha: str, *, force: bool
                   ) -> tuple[PanelSet | None, dict[str, Any] | None, list[str], str | None]:
    if force:
        return None, None, [], None
    rel = metadata_relpath(
        db, library_id=book["library_id"], relative_path=book["relative_path"],
        sha256=source_sha, book_id=book["id"],
    )
    meta_dir = safe_join(settings.metadata_dir, rel)
    manifest = read_manifest(meta_dir)
    panels_path = meta_dir / "panels.json"
    if not manifest or not panels_path.is_file():
        return None, None, [], None
    if manifest.get("source_sha256") != source_sha:
        return None, manifest, [], None
    overrides = load_overrides(meta_dir / "overrides.json")
    # A detector implementation/model change invalidates the cached automatic
    # panels even when manual overrides exist. The overrides are re-applied to
    # the fresh detection later, so corrections are preserved, not transferred
    # from stale automatic geometry.
    if manifest.get("detector_version") != _detector_identity(settings):
        return None, manifest, [], None
    try:
        panel_set = PanelSet.load(panels_path)
    except PanelDataError:
        return None, manifest, [], None
    # Cached panel metadata from before RC4 can carry over-broad review flags.
    # Reclassify from the stored reason list, then let explicit approvals
    # applied below clear pages.
    apply_review_severities(panel_set)
    panel_set, warnings = apply_overrides(
        panel_set, overrides, source_sha256=source_sha,
        margin=_framing_margin(settings),
    )
    report = None
    report_path = meta_dir / "report.json"
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = None
    return panel_set, report, warnings, str(manifest.get("detector_version") or "kumiko-cached")


def _ensure_logical_identity(db: Database, book: dict[str, Any],
                             metadata: BookMetadata) -> str:
    existing = db.get_logical_book(int(book["id"]))
    if existing and existing.get("logical_id"):
        return str(existing["logical_id"])
    identity = LogicalIdentity(
        series=metadata.series or str(book.get("series") or ""),
        language=metadata.language,
        publication_type="manga",
        volume=metadata.volume or str(book.get("volume") or ""),
        chapter=metadata.chapter or str(book.get("chapter") or ""),
        chapter_kind=metadata.chapter_kind,
    )
    db.upsert_logical_book(
        int(book["id"]), logical_id=identity.logical_id, source_kind="archive",
        language=metadata.language, publication_type=identity.publication_type,
    )
    return identity.logical_id


def _virtual_sources(settings: ServiceSettings, db: Database, book: dict[str, Any]
                     ) -> tuple[list[Any], list[Any], list[dict[str, Any]], str, int]:
    sources = db.get_book_sources(int(book["id"]))
    if not sources:
        raise PanelDataError("virtual book has no source archives")
    library = settings.library(book["library_id"])
    archives: list[Any] = []
    pages: list[Any] = []
    source_rows: list[dict[str, Any]] = []
    hashes: list[str] = []
    total_size = 0
    for source in sources:
        source_book = db.get_book(int(source["source_book_id"])) if source.get("source_book_id") else None
        rel = str(source.get("source_relative_path") or (source_book or {}).get("relative_path") or "")
        path = safe_join(library.path, rel)
        if not path.is_file():
            raise SourceChanged(f"virtual source missing: {rel}")
        sha = _sha256(path)
        expected = str(source.get("source_sha256") or "")
        if expected and sha != expected:
            raise SourceChanged(f"virtual source changed: {rel}")
        archive = open_archive(path)
        part = load_pages(archive)
        archives.append(archive)
        pages.extend(part)
        hashes.append(sha)
        total_size += path.stat().st_size
        source_rows.append({
            "book_id": int(source["source_book_id"]) if source.get("source_book_id") else None,
            "relative_path": rel,
            "sha256": sha,
            "page_count": len(part),
            "page_start": len(pages) - len(part),
            "page_end": len(pages),
            "source_book": source_book,
        })
    composite = hashlib.sha256("\n".join(hashes).encode("utf-8")).hexdigest()
    return archives, pages, source_rows, composite, total_size


def _virtual_cached_book_panels(
    settings: ServiceSettings, db: Database, book: dict[str, Any],
    source_sha: str, page_count: int, *, force: bool,
) -> tuple[PanelSet | None, dict[str, Any] | None, list[str], str | None, str]:
    """Validate the virtual book's own cache, independent of framing/metadata."""
    if force:
        return None, None, [], None, "forced redetection"
    rel = metadata_relpath(
        db, library_id=book["library_id"], relative_path=book["relative_path"],
        sha256=source_sha, book_id=book["id"],
    )
    meta_dir = safe_join(settings.metadata_dir, rel)
    manifest = read_manifest(meta_dir)
    if not manifest or not (meta_dir / "panels.json").is_file():
        return None, None, [], None, "no virtual detection cache"
    if manifest.get("source_sha256") != source_sha:
        return None, None, [], None, "ordered source membership or composite checksum changed"
    try:
        cached_pages = int(manifest.get("page_count") or 0)
    except (TypeError, ValueError):
        cached_pages = 0
    if cached_pages != page_count:
        return None, None, [], None, "page count/order changed"
    expected_detector = _detector_identity(settings)
    if manifest.get("detector_version") != expected_detector:
        return None, None, [], None, "detector identity/configuration changed"
    panel_set, report, warnings, version = _cached_panels(
        settings, db, book, source_sha, force=False
    )
    if panel_set is None:
        return None, None, [], None, "cached virtual panels are unreadable"
    if len(panel_set.pages) != page_count:
        return None, None, [], None, "cached virtual page count differs from sources"
    return panel_set, report, warnings, version, ""


def _cached_virtual_panels(settings: ServiceSettings, db: Database, sources: list[dict[str, Any]],
                           *, force: bool
                           ) -> tuple[PanelSet | None, dict[int, list[dict[str, Any]]], str | None]:
    if force:
        return None, {}, None
    merged = PanelSet(book={"reading_direction": "rtl"}, pages=[])
    boxes: dict[int, list[dict[str, Any]]] = {}
    offset = 0
    detector_version: str | None = None
    for position, source in enumerate(sources):
        source_book = source.get("source_book")
        if not source_book:
            return None, {}, None
        cached, report, _warnings, version = _cached_panels(
            settings, db, source_book, str(source["sha256"]), force=False
        )
        if cached is None:
            return None, {}, None
        detector_version = detector_version or version
        for page in cached.pages:
            page.index = offset + page.index
            for panel in page.panels:
                panel.id = f"s{position + 1}-{panel.id}"
            merged.pages.append(page)
        for index, values in text_boxes_from_report(report).items():
            boxes[offset + index] = values
        offset += int(source["page_count"])
    if not merged.pages:
        return None, {}, None
    merged.book = {"reading_direction": "ltr"}
    return merged, boxes, detector_version


def _process_virtual_job(settings: ServiceSettings, db: Database, job: dict[str, Any],
                         book: dict[str, Any], workdir: Path) -> dict[str, Any]:
    job_id = int(job["id"])
    _check_cancel(db, job_id)
    db.set_stage(job_id, "detecting", progress=0.05, message="loading virtual volume sources")
    archives, pages, sources, source_sha, source_size = _virtual_sources(settings, db, book)
    if not pages:
        raise InputError("virtual volume contains no pages")
    metadata, metadata_warnings = _resolve_virtual_metadata(
        settings, db, book, len(pages)
    )
    db.upsert_book_metadata(int(book["id"]), metadata.to_dict())
    force = str(job.get("action") or "convert") in {"redetect", "rebuild"}
    cached, cached_report, cache_warnings, cached_detector, cache_reason = (
        _virtual_cached_book_panels(
            settings, db, book, source_sha, len(pages), force=force,
        )
    )
    cached_boxes: dict[int, list[dict[str, Any]]] = {}
    if cached is not None:
        panel_set = cached
        detector_version = cached_detector or "virtual-cached"
        report = cached_report or {
            "schema": "panelforge.detection-report",
            "version": 1,
            "source_sha256": source_sha,
            "direction": book["direction"],
            "pages": len(pages),
            "panels": panel_set.panel_count(),
            "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
            "stats": {"cached": True, "cache": "virtual"},
        }
        report = dict(report)
        report["stats"] = {**dict(report.get("stats") or {}), "cached": True,
                           "cache": "virtual"}
        boxes = text_boxes_from_report(report)
        cached_boxes = {index: values for index, values in boxes.items()}
        warnings = list(cache_warnings) + ["reused cached virtual-volume detection"]
    else:
        cached, cached_boxes, cached_detector = _cached_virtual_panels(
            settings, db, sources, force=force
        )
        if cached is not None:
            panel_set = cached
            detector_version = cached_detector or "virtual-chapter-cached"
            report = {
                "schema": "panelforge.detection-report",
                "version": 1,
                "source_sha256": source_sha,
                "direction": book["direction"],
                "pages": len(pages),
                "panels": panel_set.panel_count(),
                "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
                "stats": {"cached": True, "cache": "chapters"},
            }
            warnings = [f"virtual cache unavailable: {cache_reason}",
                        "assembled from cached chapter detection"]
        else:
            db.set_stage(job_id, "detecting", progress=0.15, message="detecting virtual volume")
            panel_set, report, warnings = _detect(
                settings, book, pages, book["direction"],
            )
            detector_version = _detector_identity(settings)
            cached_boxes = {}
            warnings.insert(0, f"virtual cache unavailable: {cache_reason}")
    warnings.extend(metadata_warnings)
    panel_set.book.update({
        "title": metadata.display_title or metadata.title,
        "author": metadata.author,
        "publisher": metadata.publisher,
        "language": metadata.language,
        "description": metadata.description,
        "series": metadata.series,
        "volume": metadata.volume,
        "chapter": metadata.chapter,
        "reading_direction": book["direction"],
        "metadata": metadata.to_dict(),
        "source": {
            "name": f"virtual:{book['logical_id'] if 'logical_id' in book else book['id']}",
            "sha256": source_sha,
            "size": source_size,
            "page_count": len(pages),
            "sources": [
                {"path": source["relative_path"], "sha256": source["sha256"],
                 "page_start": source["page_start"], "page_end": source["page_end"]}
                for source in sources
            ],
        },
    })
    descriptors = pages_to_descriptors(pages)
    framing_margin = _framing_margin(settings)
    panel_set.reconcile(descriptors, direction=book["direction"], margin=framing_margin)
    report = dict(report or {})
    report["framing"] = frame_panel_set(
        panel_set, pages=pages, report=report, policy=settings.framing,
        legacy_margin=0.03, text_boxes_by_page=cached_boxes or None,
    )
    reconcile_after_framing(panel_set, report["framing"])
    panel_set.validate(margin=framing_margin)
    review_required = any(p.review_required for p in panel_set.pages)
    review_reasons = sorted({r for p in panel_set.pages for r in p.review_reasons})
    report.update({
        "schema": "panelforge.detection-report",
        "version": report.get("version", 1),
        "source_sha256": source_sha,
        "detector_version": detector_version,
        "direction": book["direction"],
        "pages": len(pages),
        "panels": panel_set.panel_count(),
        "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
        "review_policy": db.effective_review_policy(book, settings.review_policy),
        "metadata_source": metadata.metadata_source,
        "external_ids": metadata.external_ids.to_dict(),
        "virtual_sources": [
            {"path": source["relative_path"], "sha256": source["sha256"],
             "page_start": source["page_start"], "page_end": source["page_end"]}
            for source in sources
        ],
    })
    db.set_stage(job_id, "exporting", progress=0.65, message="building virtual KFX")
    kfx_path = workdir / "book.kfx"
    title = metadata.display_title or metadata.title or book["title"]
    cover_index = metadata.cover_page if metadata.cover_page is not None else 0
    if cover_index < 0 or cover_index >= len(pages):
        cover_index = 0
    export_kfx(
        pages, panel_set, kfx_path, title=title, author=metadata.author,
        publisher=metadata.publisher, language=metadata.language or "en",
        description=metadata.description, direction=book["direction"],
        margin=framing_margin, cover_page=cover_index,
    )
    validation = validate_kfx(kfx_path, panel_set)
    if not validation.ok:
        raise RuntimeError("KFX validation failed: " + "; ".join(validation.errors))
    db.log_event(
        "info", "detection_complete",
        f"detection complete: {panel_set.panel_count()} panels, {len(pages)} pages",
        book_id=book["id"], job_id=job_id,
    )
    first_archive = archives[0]
    cover_sidecar = extract_cover(first_archive, min(cover_index, len(pages) - 1))
    cover_filename = Path(book["relative_path"]).with_suffix("").name + f".cover.{cover_sidecar.extension}"
    logical_id = _ensure_logical_identity(db, book, metadata)
    opf_bytes = build_opf(
        metadata, source_sha256=source_sha, cover_filename=cover_filename,
        cover_media_type=cover_sidecar.media_type, logical_id=logical_id,
    )
    metadata_json = json.dumps(metadata.to_dict(), indent=2, ensure_ascii=False) + "\n"
    publish_output = not (review_required and db.effective_review_policy(book, settings.review_policy) == "require")
    publication = publish(
        settings, db, book=book, job_id=job_id, kfx_path=kfx_path,
        panels_json=panel_set.to_json(), detection_report=report,
        previews={}, source_sha256=source_sha, detector_version=detector_version,
        exporter_version=KFX_EXPORTER_VERSION, review_required=review_required,
        review_reasons=review_reasons, page_count=len(pages), publish_output=publish_output,
        metadata_json=metadata_json, opf_bytes=opf_bytes,
        cover_bytes=cover_sidecar.data, cover_extension=cover_sidecar.extension,
        metadata_source=metadata.metadata_source,
        external_ids=metadata.external_ids.to_dict(),
    )
    _handoff_to_cwa(
        settings, db, book, publication, opf_bytes=opf_bytes,
        cover_bytes=cover_sidecar.data, cover_extension=cover_sidecar.extension,
        metadata=metadata, job_id=job_id,
    )
    shutil.rmtree(workdir, ignore_errors=True)
    return {
        "job": job_id, "book_id": book["id"],
        "state": "needs_review" if not publish_output else (
            "completed_with_warnings" if review_required else "completed"
        ),
        "panels": panel_set.panel_count(), "pages": len(pages),
        "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
        "output": publication.output_relpath, "warnings": warnings,
        "source_count": len(sources),
    }


def _detect(
    settings: ServiceSettings, book: dict[str, Any], pages: list,
    direction: str, *, progress=None,
) -> tuple[PanelSet, dict[str, Any], list[str]]:
    metadata = {
        "title": book.get("title") or "",
        "author": "",
        "publisher": "",
        "language": "en",
        "reading_direction": direction,
    }
    if settings.detector in {"model", "hybrid", "multipass"}:
        from ..detection.hybrid import HybridDetector
        from ..detection.model import ModelDetector
        from ..detection.multipass import MultipassDetector

        detector_class = {
            "model": ModelDetector,
            "hybrid": HybridDetector,
            "multipass": MultipassDetector,
        }[settings.detector]
        detector = detector_class(
            model_dir=str(settings.model_dir),
            backend=settings.inference_backend,
            device_index=settings.inference_device,
            allow_software_vulkan=settings.allow_software_vulkan,
            fallback_cpu=settings.inference_fallback_cpu,
        )
    else:
        detector = KumikoDetector()
    detection = detector.detect(
        pages, direction=direction, metadata=metadata, progress=progress
    )
    panel_set = detection.panel_set
    report = {
        "schema": "panelforge.detection-report",
        "version": 1,
        "source_sha256": book.get("source_sha256"),
        "direction": direction,
        "pages": len(pages),
        "panels": panel_set.panel_count(),
        "review_pages": detection.pages_requiring_review,
        "stats": detection.stats,
    }
    return panel_set, report, list(detection.warnings)


def process_next(settings: ServiceSettings, db: Database, worker_name: str) -> dict[str, Any] | None:
    job = db.claim_next(worker_name)
    if job is None:
        return None
    try:
        return _process_job(settings, db, job)
    except Exception as exc:  # never let one job kill the worker
        log.exception("job %s crashed", job["id"])
        try:
            db.fail_job(job["id"], f"{type(exc).__name__}: {exc}", retryable=True)
        except Exception:
            log.exception("could not record failure for job %s", job["id"])
        return {"job": job["id"], "state": "failed", "error": str(exc)}


def _process_job(settings: ServiceSettings, db: Database, job: dict[str, Any]) -> dict[str, Any]:
    job_id = int(job["id"])
    book = db.get_book(int(job["book_id"]))
    if book is None:
        db.fail_job(job_id, "book row missing", retryable=False)
        return {"job": job_id, "state": "failed"}
    workdir = settings.work_dir / "jobs" / f"job-{job_id}"
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    logical = db.get_logical_book(int(book["id"]))
    if logical and logical.get("source_kind") == "virtual":
        try:
            return _process_virtual_job(settings, db, job, book, workdir)
        except Exception:
            shutil.rmtree(workdir, ignore_errors=True)
            raise
    try:
        _check_cancel(db, job_id)
        db.set_stage(job_id, "detecting", progress=0.05, message="verifying source")
        source = _source_path(settings, book)
        stat = source.stat()
        source_sha = _sha256(source)
        if book.get("source_sha256") and source_sha != book["source_sha256"]:
            raise SourceChanged("source archive changed after discovery")
        archive = open_archive(source)
        metadata, metadata_warnings = _resolve_book_metadata(
            settings, db, book, archive, source
        )
        db.upsert_book_metadata(int(book["id"]), metadata.to_dict())

        force = str(job.get("action") or "convert") in {"redetect", "rebuild"}
        panel_set, cached_report, cache_warnings, cached_detector = _cached_panels(
            settings, db, book, source_sha, force=force
        )
        pages = load_pages(archive)
        if panel_set is not None:
            detector_version = cached_detector or "kumiko-cached"
            report = cached_report or {
                "schema": "panelforge.detection-report",
                "version": 1,
                "source_sha256": source_sha,
                "direction": book["direction"],
                "pages": len(pages),
                "panels": panel_set.panel_count(),
                "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
                "stats": {"cached": True},
            }
            warnings = list(cache_warnings)
        else:
            db.set_stage(job_id, "detecting", progress=0.15, message="detecting panels")

            def page_progress(index: int, total: int, message: str) -> None:
                fraction = index / max(total, 1)
                db.set_stage(
                    job_id, "detecting", progress=0.15 + 0.45 * fraction,
                    message=message, event=False,
                )

            panel_set, report, warnings = _detect(
                settings, book, pages, book["direction"], progress=page_progress
            )
            detector_version = _detector_identity(settings)
            # Manual corrections are keyed to the source checksum and survive
            # every redetection and detector upgrade. Applying them here (not
            # only on the cached path) is what makes re-export without
            # redetection and restart recovery deterministic.
            meta_rel = metadata_relpath(
                db, library_id=book["library_id"],
                relative_path=book["relative_path"], sha256=source_sha,
                book_id=book["id"],
            )
            meta_dir = safe_join(settings.metadata_dir, meta_rel)
            overrides = load_overrides(meta_dir / "overrides.json")
            if overrides:
                panel_set, override_warnings = apply_overrides(
                    panel_set, overrides, source_sha256=source_sha,
                    margin=_framing_margin(settings),
                )
                warnings.extend(override_warnings)

        warnings.extend(metadata_warnings)
        panel_set.book.update({
            "title": metadata.display_title or metadata.title or panel_set.book.get("title", ""),
            "author": metadata.author,
            "publisher": metadata.publisher,
            "language": metadata.language,
            "description": metadata.description,
            "series": metadata.series,
            "volume": metadata.volume,
            "chapter": metadata.chapter,
            "metadata": metadata.to_dict(),
        })
        descriptors = pages_to_descriptors(pages)
        panel_set.book["source"] = {
            "name": book["relative_path"],
            "sha256": source_sha,
            "size": stat.st_size,
            "page_count": len(pages),
        }
        panel_set.book["title"] = book.get("title") or panel_set.book.get("title", "")
        framing_margin = _framing_margin(settings)
        panel_set.reconcile(
            descriptors, direction=book["direction"], margin=framing_margin
        )
        fallback_pages: list[int] = []
        review_policy = db.effective_review_policy(book, settings.review_policy)
        if review_policy == "full-page":
            for page in panel_set.pages:
                if page.review_required:
                    page.panels = []
                    page.review_required = False
                    page.review_reasons = []
                    fallback_pages.append(page.index + 1)
            if fallback_pages:
                warnings.append(
                    "safe full-page fallback applied to pages "
                    + ", ".join(str(n) for n in fallback_pages)
                )
        # Framing is a pure post-detection step: it uses the cached source
        # rectangles and report text boxes, and never runs model inference.
        # Automatic panels are re-framed; manual override viewports are kept.
        report = dict(report or {})
        report["framing"] = frame_panel_set(
            panel_set,
            pages=pages,
            report=report,
            policy=settings.framing,
            legacy_margin=0.03,
        )
        reconcile_after_framing(panel_set, report["framing"])
        panel_set.validate(margin=framing_margin)
        review_reasons = sorted({r for p in panel_set.pages for r in p.review_reasons})
        review_required = any(p.review_required for p in panel_set.pages)
        report.update({
            "schema": "panelforge.detection-report",
            "version": report.get("version", 1),
            "source_sha256": source_sha,
            "detector_version": detector_version,
            "direction": book["direction"],
            "pages": len(pages),
            "panels": panel_set.panel_count(),
            "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
            "review_policy": review_policy,
            "metadata_source": metadata.metadata_source,
            "external_ids": metadata.external_ids.to_dict(),
        })
        if db.cancel_requested(job_id):
            raise JobCancelled()

        db.set_stage(job_id, "exporting", progress=0.65, message="building KFX")
        kfx_path = workdir / "book.kfx"
        title = metadata.display_title or metadata.title or book.get("title") or book["relative_path"]
        cover_index = metadata.cover_page
        if cover_index is None or cover_index < 0 or cover_index >= len(pages):
            cover_index = archive.cover_index()
        export_kfx(
            pages, panel_set, kfx_path,
            title=title,
            author=metadata.author,
            publisher=metadata.publisher,
            language=metadata.language or "en",
            description=metadata.description,
            direction=book["direction"],
            margin=framing_margin,
            cover_page=cover_index,
        )
        if db.cancel_requested(job_id):
            raise JobCancelled()

        db.set_stage(job_id, "validating", progress=0.85, message="validating KFX")
        validation = validate_kfx(kfx_path, panel_set)
        if not validation.ok:
            raise RuntimeError("KFX validation failed: " + "; ".join(validation.errors))
        db.log_event(
            "info", "detection_complete",
            f"detection complete: {panel_set.panel_count()} panels, {len(pages)} pages",
            book_id=book["id"], job_id=job_id,
        )

        cover_sidecar = extract_cover(archive, cover_index)
        cover_filename = (
            Path(book["relative_path"]).with_suffix("").name
            + f".cover.{cover_sidecar.extension}"
        )
        logical_id = _ensure_logical_identity(db, book, metadata)
        opf_bytes = build_opf(
            metadata, source_sha256=source_sha,
            cover_filename=cover_filename,
            cover_media_type=cover_sidecar.media_type,
            logical_id=logical_id,
        )
        metadata_json = json.dumps(metadata.to_dict(), indent=2, ensure_ascii=False) + "\n"
        previews: dict[str, bytes] = {}
        try:
            preview_dir = workdir / "previews"
            files = render_previews(
                pages, panel_set, preview_dir,
                max_width=settings.preview_max_width, jpeg=True,
            )
            previews = {p.name: p.read_bytes() for p in files}
        except Exception as exc:
            warnings.append(f"preview generation failed: {exc}")
            log.warning("preview generation failed for job %s: %s", job_id, exc)

        if db.cancel_requested(job_id):
            raise JobCancelled()
        # Source identity is checked again immediately before publication.
        if _sha256(source) != source_sha:
            raise SourceChanged("source archive changed during processing")

        db.set_stage(job_id, "publishing", progress=0.95, message="publishing")
        publish_output = not (review_required and review_policy == "require")
        publication: Publication = publish(
            settings, db, book=book, job_id=job_id, kfx_path=kfx_path,
            panels_json=panel_set.to_json(), detection_report=report,
            previews=previews, source_sha256=source_sha,
            detector_version=detector_version, exporter_version=KFX_EXPORTER_VERSION,
            review_required=review_required, review_reasons=review_reasons,
            page_count=len(pages), publish_output=publish_output,
            metadata_json=metadata_json,
            comicinfo_xml=archive.comicinfo_xml,
            opf_bytes=opf_bytes,
            cover_bytes=cover_sidecar.data,
            cover_extension=cover_sidecar.extension,
            metadata_source=metadata.metadata_source,
            external_ids=metadata.external_ids.to_dict(),
        )
        _handoff_to_cwa(
            settings, db, book, publication, opf_bytes=opf_bytes,
            cover_bytes=cover_sidecar.data, cover_extension=cover_sidecar.extension,
            metadata=metadata, job_id=job_id,
        )
        shutil.rmtree(workdir, ignore_errors=True)
        return {
            "job": job_id,
            "book_id": book["id"],
            "state": (
                "needs_review" if not publish_output
                else "completed_with_warnings" if review_required
                else "completed"
            ),
            "panels": panel_set.panel_count(),
            "pages": len(pages),
            "review_pages": [p.index + 1 for p in panel_set.pages if p.review_required],
            "output": publication.output_relpath,
            "warnings": warnings,
        }
    except JobCancelled:
        db.fail_job(job_id, "cancelled by user", retryable=False)
        return {"job": job_id, "state": "cancelled"}
    except SourceChanged as exc:
        db.fail_job(job_id, str(exc), retryable=False)
        return {"job": job_id, "state": "failed", "error": str(exc)}
    except FileNotFoundError as exc:
        db.fail_job(job_id, f"source missing: {exc}", retryable=False)
        db.mark_book_availability(book["id"], "missing", state="source_missing")
        return {"job": job_id, "state": "failed", "error": "source missing"}
    except Exception as exc:
        log.exception("job %s failed", job_id)
        state = db.fail_job(job_id, f"{type(exc).__name__}: {exc}", retryable=True)
        return {"job": job_id, "state": state, "error": str(exc)}


def worker_main(config_dir: str, stop_event: Any) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = ServiceSettings.load(config_dir)
    db = Database(settings.db_path)
    db.migrate()
    db.recover_interrupted()
    for message in reconcile_publications(settings, db):
        log.info("reconcile: %s", message)
    cleanup_work(settings)
    log.info("worker started")
    last_cleanup = 0.0
    while not stop_event.is_set():
        if time.time() - last_cleanup > 3600:
            cleanup_work(settings)
            last_cleanup = time.time()
        if db.get_state("worker_paused") == "1":
            stop_event.wait(2.0)
            continue
        try:
            settings = ServiceSettings.load(settings.config_dir)
        except Exception:
            log.exception("could not reload settings; using last known values")
        result = process_next(settings, db, f"worker-{os.getpid()}")
        if result is None:
            stop_event.wait(2.0)
    log.info("worker stopped")


def start_worker_process(config_dir: str) -> tuple[multiprocessing.Process, Any]:
    ctx = multiprocessing.get_context("spawn")
    stop_event = ctx.Event()
    proc = ctx.Process(
        target=worker_main, args=(config_dir, stop_event), name="panelforge-worker",
        daemon=True,
    )
    proc.start()
    return proc, stop_event
