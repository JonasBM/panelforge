"""High-level operations used by the CLI."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .cbz import BookArchive, open_archive, resolve_direction
from .detection import FullPageDetector, ManualDetector
from .detection.framing import (
    DEFAULT_TARGET_ASPECT,
    frame_panel_set,
    geometry_margin,
    validate_policy,
)
from .detection.review import reconcile_after_framing
from .errors import InputError, PanelDataError, ValidationFailure
from .exporters import KfxExportResult, export_kfx
from .imaging import PageImage, inspect_pages, load_pages, pages_to_descriptors
from .metadata.config import MetadataConfig
from .metadata.cover import extract_cover
from .metadata.enrich import resolve_metadata
from .metadata.filenames import parse_filename
from .metadata.opf import build_opf
from .models import PanelSet
from .validation import KfxReport, validate_kfx

log = logging.getLogger("panelforge")


@dataclass
class ExportOutcome:
    result: KfxExportResult
    report: KfxReport | None
    metadata: dict[str, str]
    warnings: list[str] = field(default_factory=list)
    detection: DetectionOutcome | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "result": self.result.to_dict(),
            "validation": self.report.to_dict() if self.report else None,
            "metadata": self.metadata,
            "warnings": self.warnings,
            "detection": self.detection.report_dict() if self.detection else None,
        }


@dataclass
class DetectionOutcome:
    panel_set: PanelSet
    metadata: dict[str, str]
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    pages_requiring_review: list[int] = field(default_factory=list)
    pages: list[PageImage] | None = None

    def report_dict(self) -> dict[str, Any]:
        return {
            "input": self.panel_set.book.get("source", {}).get("name"),
            "sha256": self.panel_set.book.get("source", {}).get("sha256"),
            "pages": len(self.panel_set.pages),
            "panels": self.panel_set.panel_count(),
            "reading_direction": self.panel_set.reading_direction,
            "review_pages": self.pages_requiring_review,
            "full_page_pages": self.stats.get("full_page_pages", []),
            "stats": self.stats,
            "warnings": self.warnings,
        }


def _metadata(archive: BookArchive, *, title=None, author=None, publisher=None,
              language=None, description=None) -> dict[str, str]:
    meta = archive.default_metadata()
    if title:
        meta["title"] = title
    if author:
        meta["author"] = author
    if publisher:
        meta["publisher"] = publisher
    if language:
        meta["language"] = language
    if description:
        meta["description"] = description
    return meta


def _direction(archive: BookArchive, override: str | None) -> tuple[str, str]:
    return resolve_direction(archive, override=override)


def inspect(path: Path | str) -> dict[str, Any]:
    archive = open_archive(path)
    descriptors = inspect_pages(archive)
    direction, source = _direction(archive, None)
    ci = archive.comicinfo
    return {
        "input": str(archive.path),
        "sha256": archive.sha256,
        "size_bytes": archive.size,
        "page_count": len(descriptors),
        "reading_direction": direction,
        "direction_source": source,
        "comicinfo": {
            "title": ci.title,
            "series": ci.series,
            "number": ci.number,
            "volume": ci.volume,
            "writer": ci.writer,
            "publisher": ci.publisher,
            "language": ci.language,
            "manga": ci.manga,
            "page_count": ci.page_count,
            "summary": ci.summary,
            "year": ci.year,
            "month": ci.month,
            "day": ci.day,
            "genre": ci.genre,
            "tags": ci.tags,
            "web": ci.web,
            "notes": ci.notes,
            "front_cover": ci.front_cover,
            "comicinfo_sha256": archive.comicinfo_sha256,
        },
        "metadata": archive.default_metadata(),
        "pages": [
            {
                "index": i,
                "source_name": d.source_name,
                "width": d.width,
                "height": d.height,
                "is_spread": d.is_spread,
            }
            for i, d in enumerate(descriptors)
        ],
        "warnings": list(archive.warnings),
    }


AUTOMATIC_DETECTORS = {"kumiko", "cv", "auto", "model", "hybrid", "multipass"}


def _detector(
    name: str,
    panels_path: Path | str | None,
    *,
    model_dir: str | None = None,
    inference_backend: str = "onnx-cpu",
    inference_device: int | None = None,
    allow_software_vulkan: bool = False,
    inference_fallback_cpu: bool = True,
    inference_threads: int = 1,
    model_confidence: float | None = None,
    model_iou: float | None = None,
):
    backend = (name or "manual").strip().lower()
    if backend in {"manual", "panels"}:
        if not panels_path:
            raise InputError(
                "manual detection needs a panel file: pass --panels <path>, "
                "or use --detector kumiko for automatic detection."
            )
        return ManualDetector.from_path(panels_path)
    if backend in {"full-page", "none", "fallback"}:
        return FullPageDetector()
    if backend in {"model", "hybrid", "multipass"}:
        from .detection.hybrid import HybridDetector
        from .detection.model import ModelDetector
        from .detection.multipass import MultipassDetector

        detector_class = {
            "model": ModelDetector,
            "hybrid": HybridDetector,
            "multipass": MultipassDetector,
        }[backend]
        return detector_class(
            model_dir=model_dir,
            backend=inference_backend,
            device_index=inference_device,
            allow_software_vulkan=allow_software_vulkan,
            fallback_cpu=inference_fallback_cpu,
            threads=inference_threads,
            confidence=model_confidence,
            iou=model_iou,
        )
    if backend in AUTOMATIC_DETECTORS:
        from .detection.kumiko import KumikoDetector

        return KumikoDetector()
    raise InputError(f"unknown detector {name!r}")


def detect_panels(
    path: Path | str,
    *,
    panels_path: Path | str | None = None,
    direction: str | None = None,
    detector_name: str = "manual",
    margin: float = 0.03,
    framing: str = "adaptive",
    title: str | None = None,
    author: str | None = None,
    publisher: str | None = None,
    language: str | None = None,
    description: str | None = None,
    model_dir: str | None = None,
    inference_backend: str = "onnx-cpu",
    inference_device: int | None = None,
    allow_software_vulkan: bool = False,
    inference_fallback_cpu: bool = True,
    inference_threads: int = 1,
    model_confidence: float | None = None,
    model_iou: float | None = None,
) -> DetectionOutcome:
    archive = open_archive(path)
    direction_value, _ = _direction(archive, direction)
    meta = _metadata(archive, title=title, author=author, publisher=publisher,
                     language=language, description=description)
    automatic = (detector_name or "").strip().lower() in AUTOMATIC_DETECTORS
    framing_policy = validate_policy(framing)
    geometry = geometry_margin(framing_policy, margin) if automatic else margin
    detector = _detector(
        detector_name,
        panels_path,
        model_dir=model_dir,
        inference_backend=inference_backend,
        inference_device=inference_device,
        allow_software_vulkan=allow_software_vulkan,
        inference_fallback_cpu=inference_fallback_cpu,
        inference_threads=inference_threads,
        model_confidence=model_confidence,
        model_iou=model_iou,
    )
    pages: list[PageImage] | None = None
    if automatic:
        pages = load_pages(archive)
        descriptors = pages_to_descriptors(pages)
        detected = detector.detect(
            pages, direction=direction_value, metadata=meta, margin=geometry
        )
        framing_report = frame_panel_set(
            detected.panel_set,
            pages=pages,
            report={"stats": detected.stats},
            policy=framing_policy,
            target_aspect=DEFAULT_TARGET_ASPECT,
            legacy_margin=margin,
        )
        detected.stats["framing"] = framing_report
        reconcile_after_framing(detected.panel_set, framing_report)
    else:
        descriptors = inspect_pages(archive)
        detected = detector.detect(descriptors, direction=direction_value, metadata=meta, margin=margin)
    detected.panel_set.book["source"] = {
        "name": archive.path.name,
        "sha256": archive.sha256,
        "size": archive.size,
        "page_count": len(descriptors),
    }
    detected.panel_set.reconcile(descriptors, direction=direction_value, margin=geometry)
    review_pages = [
        page.index + 1
        for page in detected.panel_set.pages
        if page.review_required
    ]
    detected.stats["review_pages"] = review_pages
    return DetectionOutcome(
        panel_set=detected.panel_set,
        metadata=meta,
        warnings=list(detected.warnings),
        stats=dict(detected.stats),
        pages_requiring_review=review_pages,
        pages=pages,
    )


def build_panel_set(
    path: Path | str,
    *,
    panels_path: Path | str | None = None,
    direction: str | None = None,
    detector_name: str = "manual",
    margin: float = 0.03,
    framing: str = "adaptive",
    title: str | None = None,
    author: str | None = None,
    publisher: str | None = None,
    language: str | None = None,
    description: str | None = None,
    model_dir: str | None = None,
    inference_backend: str = "onnx-cpu",
    inference_device: int | None = None,
    allow_software_vulkan: bool = False,
    inference_fallback_cpu: bool = True,
    inference_threads: int = 1,
    model_confidence: float | None = None,
    model_iou: float | None = None,
) -> tuple[PanelSet, dict[str, str], list[str]]:
    outcome = detect_panels(
        path,
        panels_path=panels_path,
        direction=direction,
        detector_name=detector_name,
        margin=margin,
        framing=framing,
        title=title,
        author=author,
        publisher=publisher,
        language=language,
        description=description,
        model_dir=model_dir,
        inference_backend=inference_backend,
        inference_device=inference_device,
        allow_software_vulkan=allow_software_vulkan,
        inference_fallback_cpu=inference_fallback_cpu,
        inference_threads=inference_threads,
        model_confidence=model_confidence,
        model_iou=model_iou,
    )
    return outcome.panel_set, outcome.metadata, outcome.warnings


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _output_path(input_path: Path, output: Path | str | None, suffix: str = ".kfx") -> Path:
    if output is None:
        return input_path.with_suffix(suffix)
    out = Path(output).expanduser()
    if out.exists() and out.is_dir():
        return out / (input_path.stem + suffix)
    if str(out).endswith(os.sep) or out.suffix == "":
        return out / (input_path.stem + suffix)
    return out


def _resolve_local_metadata(
    archive: BookArchive,
    input_path: Path,
    metadata_values: dict[str, Any],
) -> Any:
    relative = Path(archive.path.name)
    parsed = parse_filename(
        relative.stem, input_path.parent.name,
        parent_parent=input_path.parent.parent.name,
    )
    result = resolve_metadata(
        archive, parsed,
        parent=input_path.parent.name,
        parent_parent=input_path.parent.parent.name,
        overrides=metadata_values,
        config=MetadataConfig(enabled=False),
    )
    return result.metadata


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_metadata_sidecars(
    final: Path, metadata: Any, cover: Any, *, source_sha256: str,
    comicinfo_xml: bytes | None = None,
) -> list[Path]:
    """Write OPF, metadata.json and the actual source cover beside a KFX."""
    cover_name = final.stem + f".cover.{cover.extension}"
    opf = build_opf(
        metadata, source_sha256=source_sha256,
        cover_filename=cover_name, cover_media_type=cover.media_type,
    )
    paths = [
        final.with_suffix(".opf"),
        final.with_name(cover_name),
        final.with_name(final.stem + ".metadata.json"),
    ]
    _write_bytes_atomic(paths[0], opf)
    _write_bytes_atomic(paths[1], cover.data)
    _write_bytes_atomic(
        paths[2],
        (json.dumps(metadata.to_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )
    if comicinfo_xml is not None:
        paths.append(final.with_name(final.stem + ".ComicInfo.xml"))
        _write_bytes_atomic(paths[-1], comicinfo_xml)
    return paths


def export(
    path: Path | str,
    output: Path | str | None,
    *,
    panels_path: Path | str | None = None,
    direction: str | None = None,
    detector_name: str = "manual",
    margin: float = 0.03,
    framing: str = "adaptive",
    title: str | None = None,
    author: str | None = None,
    publisher: str | None = None,
    language: str | None = None,
    description: str | None = None,
    keep_kpf: bool = False,
    validate: bool = True,
    declare_spread: bool = False,
    cover_page: int | None = None,
    model_dir: str | None = None,
    inference_backend: str = "onnx-cpu",
    inference_device: int | None = None,
    allow_software_vulkan: bool = False,
    inference_fallback_cpu: bool = True,
    inference_threads: int = 1,
    model_confidence: float | None = None,
    model_iou: float | None = None,
) -> ExportOutcome:
    input_path = Path(path).expanduser().resolve()
    automatic = (detector_name or "").strip().lower() in AUTOMATIC_DETECTORS
    framing_policy = validate_policy(framing)
    geometry = geometry_margin(framing_policy, margin) if automatic else margin
    detection = detect_panels(
        input_path,
        panels_path=panels_path,
        direction=direction,
        detector_name=detector_name,
        margin=margin,
        framing=framing_policy,
        title=title,
        author=author,
        publisher=publisher,
        language=language,
        description=description,
        model_dir=model_dir,
        inference_backend=inference_backend,
        inference_device=inference_device,
        allow_software_vulkan=allow_software_vulkan,
        inference_fallback_cpu=inference_fallback_cpu,
        inference_threads=inference_threads,
        model_confidence=model_confidence,
        model_iou=model_iou,
    )
    panel_set, meta, warnings = detection.panel_set, detection.metadata, detection.warnings
    archive = open_archive(input_path)
    pages = detection.pages if detection.pages is not None else load_pages(archive)
    if cover_page is None:
        cover_index = archive.cover_index()
    else:
        if cover_page < 1 or cover_page > len(pages):
            raise InputError(
                f"cover page {cover_page} is outside the {len(pages)}-page archive"
            )
        cover_index = cover_page - 1
    descriptors = pages_to_descriptors(pages)
    panel_set.reconcile(
        descriptors, direction=panel_set.reading_direction, margin=geometry
    )
    if panel_set.book.get("source", {}).get("sha256") != archive.sha256:
        raise PanelDataError("source archive changed while reading it")
    local_metadata = _resolve_local_metadata(archive, input_path, {
        "title": meta.get("title", ""),
        "authors": [meta.get("author", "")] if meta.get("author") else [],
        "publisher": meta.get("publisher", ""),
        "language": meta.get("language", ""),
        "description": meta.get("description", ""),
        "cover_page": cover_index,
    })
    local_metadata.cover_page = cover_index
    panel_set.book.update({
        "title": local_metadata.display_title or local_metadata.title,
        "author": local_metadata.author,
        "publisher": local_metadata.publisher,
        "language": local_metadata.language or "en",
        "description": local_metadata.description,
        "series": local_metadata.series,
        "volume": local_metadata.volume,
        "chapter": local_metadata.chapter,
        "metadata": local_metadata.to_dict(),
    })
    cover_sidecar = extract_cover(archive, cover_index)

    final = _output_path(input_path, output)
    final.parent.mkdir(parents=True, exist_ok=True)
    staging = final.with_name(f".{final.stem}.unvalidated{final.suffix or '.kfx'}")
    try:
        result = export_kfx(
            pages,
            panel_set,
            staging,
            title=local_metadata.display_title or local_metadata.title or meta["title"],
            author=local_metadata.author,
            publisher=local_metadata.publisher,
            language=local_metadata.language or "en",
            description=local_metadata.description,
            direction=panel_set.reading_direction,
            margin=geometry,
            keep_kpf=keep_kpf,
            declare_spread=declare_spread,
            cover_page=cover_index,
        )
        report = validate_kfx(staging, panel_set) if validate else None
        if report is not None and not report.ok:
            failed = final.with_suffix(final.suffix + ".failed")
            os.replace(staging, failed)
            raise ValidationFailure(
                f"generated KFX failed validation; left at {failed}: "
                + "; ".join(report.errors)
            )
        # Preserve the source: verify again before publishing anything.
        if _sha256_file(input_path) != archive.sha256:
            raise PanelDataError("source archive was modified during export")
        os.replace(staging, final)
        kpf = staging.with_suffix(".kpf")
        if kpf.exists():
            os.replace(kpf, final.with_suffix(".kpf"))
        result.path = final
        result.size_bytes = final.stat().st_size
        result.page_count = len(pages)
        result.panel_count = panel_set.panel_count()
        try:
            _write_metadata_sidecars(
                final, local_metadata, cover_sidecar, source_sha256=archive.sha256,
                comicinfo_xml=archive.comicinfo_xml,
            )
        except Exception as exc:
            warnings.append(f"metadata sidecar output failed: {exc}")
        result.warnings = [w for w in result.warnings if w]
        return ExportOutcome(
            result=result,
            report=report,
            metadata=meta,
            warnings=warnings + list(report.warnings if report else []),
            detection=detection,
        )
    finally:
        try:
            if staging.exists():
                staging.unlink()
        except OSError:
            pass


def validate_output(
    output: Path | str,
    *,
    panels_path: Path | str | None = None,
    input_path: Path | str | None = None,
    direction: str | None = None,
) -> KfxReport:
    expected: PanelSet | None = None
    if panels_path:
        if input_path:
            expected, _, _ = build_panel_set(
                input_path, panels_path=panels_path, direction=direction,
                detector_name="manual",
            )
        else:
            expected = PanelSet.load(panels_path)
            expected.validate()
    return validate_kfx(Path(output), expected)


def batch(
    input_dir: Path | str,
    output_dir: Path | str,
    *,
    panels_dir: Path | str | None = None,
    direction: str | None = None,
    detector_name: str = "manual",
    margin: float = 0.03,
    framing: str = "adaptive",
    title: str | None = None,
    author: str | None = None,
    publisher: str | None = None,
    language: str | None = None,
    validate: bool = True,
    declare_spread: bool = False,
    cover_page: int | None = None,
    model_dir: str | None = None,
    inference_backend: str = "onnx-cpu",
    inference_device: int | None = None,
    allow_software_vulkan: bool = False,
    inference_fallback_cpu: bool = True,
    inference_threads: int = 1,
    model_confidence: float | None = None,
    model_iou: float | None = None,
) -> list[dict[str, Any]]:
    input_dir = Path(input_dir).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    if not input_dir.is_dir():
        raise InputError(f"batch input is not a directory: {input_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    archives = sorted(
        [p for p in input_dir.iterdir() if p.is_file() and p.suffix.casefold() in {".cbz", ".zip"}],
        key=lambda p: p.name.casefold(),
    )
    if not archives:
        raise InputError(f"no .cbz/.zip files found in {input_dir}")
    sidecar_dir = Path(panels_dir).expanduser().resolve() if panels_dir else None
    automatic = (detector_name or "").strip().lower() in AUTOMATIC_DETECTORS
    results: list[dict[str, Any]] = []
    for archive in archives:
        panels = None
        for candidate_dir in [sidecar_dir, archive.parent]:
            if candidate_dir is None:
                continue
            candidate = candidate_dir / f"{archive.stem}.panels.json"
            if candidate.is_file():
                panels = candidate
                break
        entry: dict[str, Any] = {"input": str(archive)}
        if panels is None and not automatic:
            entry.update({"ok": False, "error": "no sidecar <name>.panels.json found"})
            results.append(entry)
            log.error("%s: no sidecar panel file", archive.name)
            continue
        try:
            outcome = export(
                archive,
                output_dir,
                panels_path=panels,
                direction=direction,
                detector_name=detector_name,
                margin=margin,
                framing=framing,
                title=title,
                author=author,
                publisher=publisher,
                language=language,
                validate=validate,
                declare_spread=declare_spread,
                cover_page=cover_page,
                model_dir=model_dir,
                inference_backend=inference_backend,
                inference_device=inference_device,
                allow_software_vulkan=allow_software_vulkan,
                inference_fallback_cpu=inference_fallback_cpu,
                inference_threads=inference_threads,
                model_confidence=model_confidence,
                model_iou=model_iou,
            )
            entry.update({"ok": True, "output": str(outcome.result.path),
                          "panels": outcome.result.panel_count})
            log.info("%s -> %s", archive.name, outcome.result.path)
        except Exception as exc:
            entry.update({"ok": False, "error": str(exc)})
            log.error("%s: %s", archive.name, exc)
        results.append(entry)
    return results


def write_previews(
    path: Path | str,
    output_dir: Path | str,
    outcome: DetectionOutcome,
) -> list[Path]:
    from .preview import render_previews

    pages = outcome.pages
    if pages is None:
        pages = load_pages(open_archive(path))
    return render_previews(pages, outcome.panel_set, Path(output_dir))


def preview(
    path: Path | str,
    output_dir: Path | str,
    *,
    panels_path: Path | str | None = None,
    detector_name: str = "manual",
    direction: str | None = None,
) -> list[Path]:
    outcome = detect_panels(
        path,
        panels_path=panels_path,
        direction=direction,
        detector_name=detector_name,
    )
    return write_previews(path, output_dir, outcome)
