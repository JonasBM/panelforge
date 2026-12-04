"""Visual panel editor data, candidate storage and correction validation."""

from __future__ import annotations

import copy
import io
import json
from pathlib import Path
from typing import Any

from PIL import Image

from ..cbz import open_archive
from ..detection.framing import geometry_margin
from ..errors import PanelDataError
from ..imaging import load_pages
from ..models import PageInfo, Panel, PanelSet, PanelSource, Rect
from .overrides import load_overrides, save_overrides_checked
from .publication import metadata_relpath, safe_join
from .settings import ServiceSettings

CANDIDATE_SCHEMA = "panelforge.candidates"
CANDIDATE_VERSION = 1


def _meta_dir(settings: ServiceSettings, book: dict[str, Any], source_sha: str) -> Path:
    rel = metadata_relpath(
        settings.db, library_id=book["library_id"],
        relative_path=book["relative_path"], sha256=source_sha, book_id=book["id"],
    ) if getattr(settings, "db", None) else book.get("metadata_relpath")
    if not rel:
        raise PanelDataError("book has no metadata path yet")
    return safe_join(settings.metadata_dir, rel)


def _source_path(settings: ServiceSettings, book: dict[str, Any]) -> Path:
    library = settings.library(book["library_id"])
    return safe_join(library.path, book["relative_path"])


def page_image(settings: ServiceSettings, book: dict[str, Any], page: int) -> tuple[bytes, str]:
    archive = open_archive(_source_path(settings, book))
    for index, (info, data) in enumerate(archive.read_images(), start=1):
        if index == page:
            try:
                fmt = (Image.open(io.BytesIO(data)).format or "JPEG").lower()
            except Exception:
                fmt = "jpeg"
            media = "image/png" if fmt == "png" else "image/jpeg"
            return data, media
    raise PanelDataError(f"page {page} is outside the archive")


def _candidate_file(meta_dir: Path) -> Path:
    return meta_dir / "candidates.json"


def load_candidates(meta_dir: Path) -> dict[str, Any] | None:
    path = _candidate_file(meta_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _page_records(panel_set: PanelSet) -> list[dict[str, Any]]:
    return [
        {
            "ordinal": panel.ordinal,
            "source": panel.source.to_dict(),
            "viewport": (panel.viewport or panel.source).to_dict(),
            "detector": panel.provenance.detector,
            "detector_version": panel.provenance.detector_version,
        }
        for page in panel_set.pages
        for panel in page.panels
    ]


def build_candidates(settings: ServiceSettings, book: dict[str, Any],
                     *, source_sha: str) -> dict[str, Any]:
    """Run the available detectors once and cache per-page alternatives.

    The candidates are stored as metadata, not substituted automatically. The
    editor can load one page at a time, so an alternative never changes other
    pages. Existing cached candidates for the same source checksum are reused.
    """
    meta_dir = _meta_dir(settings, book, source_sha)
    from ..detection.hybrid import HYBRID_VERSION
    from ..detection.kumiko import KUMIKO_VERSION
    from ..detection.model import MODEL_DETECTOR_VERSION
    from ..detection.multipass import MULTIPASS_VERSION

    implementation_versions = {
        "kumiko": KUMIKO_VERSION,
        "model": MODEL_DETECTOR_VERSION,
        "hybrid": HYBRID_VERSION,
        "multipass": MULTIPASS_VERSION,
    }
    existing = load_candidates(meta_dir)
    if (
        existing
        and existing.get("source_sha256") == source_sha
        and existing.get("implementation_versions") == implementation_versions
    ):
        return existing
    archive = open_archive(_source_path(settings, book))
    pages = load_pages(archive)
    direction = str(book.get("direction") or "rtl")
    from ..detection.hybrid import HybridDetector
    from ..detection.kumiko import KumikoDetector
    from ..detection.model import ModelDetector
    from ..detection.multipass import MultipassDetector

    detectors = {
        "kumiko": lambda: KumikoDetector(),
        "model": lambda: ModelDetector(
            model_dir=str(settings.model_dir), backend=settings.inference_backend,
            device_index=settings.inference_device,
            allow_software_vulkan=settings.allow_software_vulkan,
            fallback_cpu=settings.inference_fallback_cpu,
        ),
        "hybrid": lambda: HybridDetector(
            model_dir=str(settings.model_dir), backend=settings.inference_backend,
            device_index=settings.inference_device,
            allow_software_vulkan=settings.allow_software_vulkan,
            fallback_cpu=settings.inference_fallback_cpu,
        ),
        "multipass": lambda: MultipassDetector(
            model_dir=str(settings.model_dir), backend=settings.inference_backend,
            device_index=settings.inference_device,
            allow_software_vulkan=settings.allow_software_vulkan,
            fallback_cpu=settings.inference_fallback_cpu,
        ),
    }
    candidates: dict[str, dict[str, Any]] = {}
    for name, factory in detectors.items():
        try:
            result = factory().detect(
                pages, direction=direction, metadata={"title": book.get("title") or ""}
            )
            candidates[name] = {
                "detector": name,
                "detector_version": result.stats.get("detector_version") or name,
                "warnings": list(result.warnings),
                "pages": {
                    page.index + 1: [
                        {
                            "ordinal": panel.ordinal,
                            "source": panel.source.to_dict(),
                            "viewport": (panel.viewport or panel.source).to_dict(),
                        }
                        for panel in page.panels
                    ]
                    for page in result.panel_set.pages
                },
            }
        except Exception as exc:  # one unavailable detector must not kill the rest
            candidates[name] = {
                "detector": name, "detector_version": name,
                "warnings": [f"{type(exc).__name__}: {exc}"], "pages": {},
            }
    payload = {
        "schema": CANDIDATE_SCHEMA,
        "version": CANDIDATE_VERSION,
        "source_sha256": source_sha,
        "direction": direction,
        "implementation_versions": implementation_versions,
        "candidates": candidates,
    }
    meta_dir.mkdir(parents=True, exist_ok=True)
    tmp = _candidate_file(meta_dir).with_name(".candidates.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(_candidate_file(meta_dir))
    return payload


def _automatic_panels(meta_dir: Path) -> PanelSet | None:
    path = meta_dir / "panels.json"
    if not path.is_file():
        return None
    try:
        return PanelSet.load(path)
    except Exception:
        return None


def _panel_records(panels: list[Panel]) -> list[dict[str, Any]]:
    return [
        {
            "ordinal": panel.ordinal,
            "source": panel.source.to_dict(),
            "viewport": (panel.viewport or panel.source).to_dict(),
        }
        for panel in sorted(panels, key=lambda p: p.ordinal)
    ]


def _validate_page_payload(
    *, page: PageInfo, panels: list[dict[str, Any]], direction: str,
    margin: float = 0.03,
) -> list[Panel]:
    if not isinstance(panels, list):
        raise PanelDataError("panels must be a list")
    built: list[Panel] = []
    for ordinal, raw in enumerate(panels, start=1):
        if not isinstance(raw, dict):
            raise PanelDataError(f"panel {ordinal} must be an object")
        try:
            source = Rect.from_dict(raw.get("source", raw.get("rect")))
            viewport_raw = raw.get("viewport")
            viewport = Rect.from_dict(viewport_raw) if viewport_raw is not None else None
        except Exception as exc:
            raise PanelDataError(f"panel {ordinal}: {exc}") from exc
        panel = Panel(
            id=str(raw.get("id") or f"m{page.index + 1:04d}-{ordinal:03d}"),
            ordinal=ordinal,
            source=source.clipped(),
            viewport=viewport.clipped() if viewport else None,
            provenance=PanelSource(
                detector="manual", detector_version="1", method="manual",
                confidence=1.0, manual_override=True,
            ),
        )
        panel.ensure_geometry(page.width, page.height, margin=margin)
        built.append(panel)
    if built:
        check = PanelSet(
            book={"reading_direction": direction},
            pages=[PageInfo(
                index=0, source_name=page.source_name, width=page.width,
                height=page.height, reading_direction=direction, panels=built,
            )],
        )
        check.validate(margin=margin)
    return built


def editor_payload(
    settings: ServiceSettings, book: dict[str, Any], page_number: int
) -> dict[str, Any]:
    source_sha = str(book.get("source_sha256") or "")
    meta_dir = _meta_dir(settings, book, source_sha)
    automatic = _automatic_panels(meta_dir)
    if automatic is None:
        raise PanelDataError("panels.json missing")
    overrides = load_overrides(meta_dir / "overrides.json")
    effective = copy.deepcopy(automatic)
    if overrides:
        from .overrides import apply_overrides

        effective, _ = apply_overrides(
            effective, overrides, source_sha256=source_sha,
            margin=geometry_margin(settings.framing),
        )
    if page_number < 1 or page_number > len(effective.pages):
        raise PanelDataError(f"page {page_number} is outside the book")
    page = effective.pages[page_number - 1]
    override_entry = None
    for entry in (overrides or {}).get("pages", []) or []:
        if isinstance(entry, dict) and int(entry.get("index", -1)) == page.index:
            override_entry = entry
            break
    candidates = load_candidates(meta_dir)
    candidate_rows = []
    if candidates:
        for name, candidate in (candidates.get("candidates") or {}).items():
            candidate_rows.append(
                {
                    "id": name,
                    "detector_version": candidate.get("detector_version", name),
                    "warnings": candidate.get("warnings", []),
                    "panels": (candidate.get("pages") or {}).get(str(page_number), []),
                }
            )
    candidate_rows.insert(0, {
        "id": "automatic",
        "detector_version": book.get("detector_version") or "automatic",
        "warnings": [],
        "panels": _panel_records(automatic.pages[page_number - 1].panels),
    })
    if override_entry and override_entry.get("panels") is not None:
        candidate_rows.append({
            "id": "saved_override",
            "detector_version": "manual",
            "warnings": [],
            "panels": override_entry.get("panels", []),
        })
    flagged = [p.index + 1 for p in effective.pages if p.review_required]
    return {
        "book": {
            "id": book["id"],
            "title": book.get("title") or book.get("relative_path"),
            "direction": str(book.get("direction") or "rtl"),
            "page_count": len(effective.pages),
            "source_sha256": source_sha,
            "detector_version": book.get("detector_version"),
            "review_required": bool(book.get("review_required")),
            "book_approved": bool((overrides or {}).get("book_approved", False)),
        },
        "page": {
            "index": page_number,
            "width": page.width,
            "height": page.height,
            "panels": _panel_records(page.panels),
            "review_required": page.review_required,
            "review_reasons": list(page.review_reasons),
            "full_page": not page.panels,
            "approved": bool((override_entry or {}).get("approved", False)),
        },
        "flagged_pages": flagged,
        "candidates": candidate_rows,
        "overrides_revision": int((overrides or {}).get("revision", 0)),
        "candidate_store_present": candidates is not None,
        "image_url": f"/api/books/{book['id']}/editor/page/{page_number}/image",
    }


def save_page_override(
    settings: ServiceSettings, book: dict[str, Any], page_number: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    source_sha = str(book.get("source_sha256") or "")
    meta_dir = _meta_dir(settings, book, source_sha)
    automatic = _automatic_panels(meta_dir)
    if automatic is None:
        raise PanelDataError("panels.json missing")
    if page_number < 1 or page_number > len(automatic.pages):
        raise PanelDataError(f"page {page_number} is outside the book")
    page = automatic.pages[page_number - 1]
    full_page = bool(payload.get("full_page", False))
    approved = bool(payload.get("approved", False))
    panels = _validate_page_payload(
        page=page, panels=[] if full_page else payload.get("panels", []),
        direction=automatic.reading_direction,
        margin=geometry_margin(settings.framing),
    )
    expected_revision = int(payload.get("revision", 0))
    overrides = load_overrides(meta_dir / "overrides.json") or {}
    entries = [
        entry for entry in (overrides.get("pages", []) or [])
        if not (isinstance(entry, dict) and int(entry.get("index", -1)) == page.index)
    ]
    entries.append({
        "index": page.index,
        "mode": "full-page" if full_page else "panels",
        "approved": approved,
        "candidate_id": payload.get("candidate_id"),
        "panels": [
            {"source": panel.source.to_dict(), "viewport": (panel.viewport or panel.source).to_dict(),
             "ordinal": panel.ordinal}
            for panel in panels
        ],
    })
    data = {
        "schema": "panelforge.overrides",
        "source_sha256": source_sha,
        "page_count": len(automatic.pages),
        "book_approved": bool(overrides.get("book_approved", False)),
        "pages": entries,
    }
    try:
        path = save_overrides_checked(
            meta_dir / "overrides.json", data, expected_revision=expected_revision
        )
    except ValueError as exc:
        raise PanelDataError(str(exc)) from exc
    saved = load_overrides(path) or {}
    return {"revision": int(saved.get("revision", 0)), "page": page_number}


def reset_page_override(
    settings: ServiceSettings, book: dict[str, Any], page_number: int,
    expected_revision: int,
) -> dict[str, Any]:
    source_sha = str(book.get("source_sha256") or "")
    meta_dir = _meta_dir(settings, book, source_sha)
    overrides = load_overrides(meta_dir / "overrides.json") or {}
    entries = [
        entry for entry in (overrides.get("pages", []) or [])
        if not (isinstance(entry, dict) and int(entry.get("index", -1)) == page_number - 1)
    ]
    data = dict(overrides)
    data["pages"] = entries
    path = save_overrides_checked(meta_dir / "overrides.json", data, expected_revision=expected_revision)
    saved = load_overrides(path) or {}
    return {"revision": int(saved.get("revision", 0)), "page": page_number}


def approve_book(
    settings: ServiceSettings, book: dict[str, Any], expected_revision: int
) -> dict[str, Any]:
    source_sha = str(book.get("source_sha256") or "")
    meta_dir = _meta_dir(settings, book, source_sha)
    overrides = load_overrides(meta_dir / "overrides.json") or {}
    data = dict(overrides)
    data["book_approved"] = True
    data["pages"] = [
        {**(entry if isinstance(entry, dict) else {}), "approved": True}
        for entry in (overrides.get("pages", []) or [])
    ]
    path = save_overrides_checked(
        meta_dir / "overrides.json", data, expected_revision=expected_revision
    )
    saved = load_overrides(path) or {}
    return {"revision": int(saved.get("revision", 0)), "book_approved": True}
