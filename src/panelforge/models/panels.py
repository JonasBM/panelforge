"""Versioned panel metadata.

Coordinate convention
--------------------
All rectangles use a top-left origin and are normalised to the *source page
image*: ``x`` and ``y`` are the top-left corner and ``w``/``h`` the size, each
as a fraction of the page width/height (0.0–1.0).

Three rectangles describe a panel:

``source``
    The panel's own rectangle on the page. This is the tappable region.
``viewport``
    Optional region actually shown in the magnified view. It may be slightly
    larger than ``source`` so dialogue or artwork crossing the panel border
    remains visible. When omitted it equals ``source``.
``window``
    The viewport the magnified view occupies, in page fractions. It is
    centred and fitted to the panel's aspect ratio, so the magnified view is
    not distorted.
``image``
    The page image as placed inside ``window``, in fractions of the window.
    Its sides may be negative or exceed 1.0; this is how the page is cropped
    to the panel. ``Panel.visible_rect()`` inverts it.

Keeping the source and zoom rectangles distinct is deliberate: an exporter
must never assume that coordinates survive cropping, rotation or resizing.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..errors import PanelDataError

PANEL_SCHEMA = "panelforge.panels"
PANEL_SCHEMA_VERSION = 1

_GEOMETRY_TOLERANCE = 1.0e-3
_EPS = 1.0e-9


def normalize_direction(value: str | None, *, default: str = "ltr") -> str:
    """Return ``"ltr"`` or ``"rtl"`` from the spellings seen in CBZ metadata."""
    if value is None or str(value).strip() == "":
        return default
    v = str(value).strip().lower().replace("_", "-")
    if v in {"rtl", "right-to-left", "righttoleft", "right to left", "manga"}:
        return "rtl"
    if v in {"ltr", "left-to-right", "lefttoright", "left to right", "western", "comic"}:
        return "ltr"
    raise PanelDataError(f"unknown reading direction: {value!r} (expected ltr or rtl)")


def _round(v: float) -> float:
    return round(float(v), 6)


@dataclass(frozen=True)
class Rect:
    """A normalised rectangle: top-left origin, fractions of the page."""

    x: float
    y: float
    w: float
    h: float

    @classmethod
    def from_dict(cls, value: Any, *, name: str = "rect") -> Rect:
        if isinstance(value, (list, tuple)):
            if len(value) != 4:
                raise PanelDataError(f"{name} must have four values (x, y, w, h)")
            return cls(*(float(v) for v in value))
        if not isinstance(value, dict):
            raise PanelDataError(f"{name} must be an object or a four-item list")
        keys = {k for k in ("x", "y", "w", "h") if k in value}
        if keys != {"x", "y", "w", "h"}:
            raise PanelDataError(f"{name} must contain exactly x, y, w and h")
        return cls(*(float(value[k]) for k in ("x", "y", "w", "h")))

    def to_dict(self) -> dict[str, float]:
        return {"x": _round(self.x), "y": _round(self.y), "w": _round(self.w), "h": _round(self.h)}

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def area(self) -> float:
        return self.w * self.h

    def aspect(self, page_w: int, page_h: int) -> float:
        """Display aspect ratio (width / height) of this rect on a page."""
        return (self.w * page_w) / (self.h * page_h)

    def is_normalized(self, tolerance: float = 1.0e-6) -> bool:
        return (
            self.w > 0
            and self.h > 0
            and self.x >= -tolerance
            and self.y >= -tolerance
            and self.right <= 1.0 + tolerance
            and self.bottom <= 1.0 + tolerance
        )

    def clipped(self) -> Rect:
        x = min(max(self.x, 0.0), 1.0)
        y = min(max(self.y, 0.0), 1.0)
        w = min(max(self.w, 0.0), 1.0 - x)
        h = min(max(self.h, 0.0), 1.0 - y)
        return Rect(x, y, w, h)


def fit_window(source: Rect, page_w: int, page_h: int, margin: float = 0.03) -> Rect:
    """Largest centred viewport with the panel's aspect ratio and a margin.

    ``margin`` is the fraction of the page left free on *each* side, so the
    default 0.03 leaves a 6% total border.
    """
    if not 0.0 <= margin < 0.5:
        raise ValueError("margin must be in [0, 0.5)")
    if source.w <= 0 or source.h <= 0:
        raise PanelDataError("panel source rectangle must have a positive size")
    src_aspect = (source.w * page_w) / (source.h * page_h)
    page_aspect = page_w / page_h
    side = 1.0 - 2.0 * margin
    if src_aspect >= page_aspect:
        ww = side
        wh = side * page_aspect / src_aspect
    else:
        wh = side
        ww = side * src_aspect / page_aspect
    return Rect((1.0 - ww) / 2.0, (1.0 - wh) / 2.0, ww, wh)


def image_for_source(source: Rect) -> Rect:
    """The page image placement inside the window that shows ``source``.

    These are fractions of the window; the sides may fall outside 0..1.
    """
    if source.w <= 0 or source.h <= 0:
        raise PanelDataError("panel source rectangle must have a positive size")
    return Rect(-source.x / source.w, -source.y / source.h, 1.0 / source.w, 1.0 / source.h)


@dataclass
class PanelSource:
    """Provenance fields for a detected panel."""

    detector: str = "manual"
    detector_version: str = "1"
    method: str = "manual"
    confidence: float | None = 1.0
    manual_override: bool = True


@dataclass
class Panel:
    id: str
    ordinal: int
    source: Rect
    viewport: Rect | None = None
    window: Rect | None = None
    image: Rect | None = None
    polygon: list[list[float]] | None = None
    provenance: PanelSource = field(default_factory=PanelSource)
    warnings: list[str] = field(default_factory=list)

    def visible_rect(self) -> Rect:
        """The page region the magnified view actually shows."""
        if self.image is None:
            raise PanelDataError(f"panel {self.id}: zoom image rectangle is missing")
        img = self.image
        if img.w == 0 or img.h == 0:
            raise PanelDataError(f"panel {self.id}: zoom image rectangle has zero size")
        return Rect(-img.x / img.w, -img.y / img.h, 1.0 / img.w, 1.0 / img.h)

    def ensure_geometry(
        self,
        page_w: int,
        page_h: int,
        *,
        margin: float = 0.03,
        strict: bool = True,
    ) -> None:
        """Fill missing zoom geometry and verify that it is self-consistent."""
        if self.source.w <= 0 or self.source.h <= 0:
            raise PanelDataError(f"panel {self.id}: source rectangle must have a positive size")
        if not self.source.is_normalized():
            raise PanelDataError(
                f"panel {self.id}: source rectangle {self.source.to_dict()} is not inside the page"
            )

        if self.viewport is None:
            self.viewport = Rect(
                self.source.x, self.source.y, self.source.w, self.source.h
            )
        if not self.viewport.is_normalized(_GEOMETRY_TOLERANCE):
            raise PanelDataError(
                f"panel {self.id}: viewport rectangle {self.viewport.to_dict()} "
                "is outside the page"
            )
        if (
            self.viewport.x > self.source.x + _GEOMETRY_TOLERANCE
            or self.viewport.y > self.source.y + _GEOMETRY_TOLERANCE
            or self.viewport.right < self.source.right - _GEOMETRY_TOLERANCE
            or self.viewport.bottom < self.source.bottom - _GEOMETRY_TOLERANCE
        ):
            raise PanelDataError(
                f"panel {self.id}: viewport {self.viewport.to_dict()} does not contain "
                f"source {self.source.to_dict()}"
            )

        if self.window is None:
            self.window = fit_window(self.viewport, page_w, page_h, margin)
        if self.image is None:
            self.image = image_for_source(self.viewport)

        win, img = self.window, self.image
        if win.w <= 0 or win.h <= 0:
            raise PanelDataError(f"panel {self.id}: window rectangle must have a positive size")
        if not win.is_normalized(_GEOMETRY_TOLERANCE):
            raise PanelDataError(
                f"panel {self.id}: window rectangle {win.to_dict()} is outside the page"
            )
        if img.w <= 0 or img.h <= 0:
            raise PanelDataError(f"panel {self.id}: image rectangle must have a positive size")

        src_aspect = self.viewport.aspect(page_w, page_h)
        win_aspect = win.aspect(page_w, page_h)
        aspect_err = abs(src_aspect - win_aspect) / max(src_aspect, _EPS)
        if aspect_err > _GEOMETRY_TOLERANCE:
            msg = (
                f"panel {self.id}: window aspect {win_aspect:.6f} does not match "
                f"viewport aspect {src_aspect:.6f}; the magnified view would be distorted"
            )
            if strict:
                raise PanelDataError(msg)
            self.warnings.append(msg)

        visible = self.visible_rect()
        for name, a, b in (
            ("x", visible.x, self.viewport.x),
            ("y", visible.y, self.viewport.y),
            ("w", visible.w, self.viewport.w),
            ("h", visible.h, self.viewport.h),
        ):
            if abs(a - b) > _GEOMETRY_TOLERANCE:
                msg = (
                    f"panel {self.id}: zoom image shows {name}={a:.6f} but the viewport "
                    f"rectangle says {b:.6f}"
                )
                if strict:
                    raise PanelDataError(msg)
                self.warnings.append(msg)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "ordinal": self.ordinal,
            "source": self.source.to_dict(),
            "viewport": self.viewport.to_dict() if self.viewport else None,
            "window": self.window.to_dict() if self.window else None,
            "image": self.image.to_dict() if self.image else None,
            "polygon": self.polygon,
            "confidence": self.provenance.confidence,
            "detector": self.provenance.detector,
            "detector_version": self.provenance.detector_version,
            "method": self.provenance.method,
            "manual_override": self.provenance.manual_override,
            "warnings": list(self.warnings),
        }
        return out


@dataclass
class PageInfo:
    index: int
    source_name: str
    width: int
    height: int
    reading_direction: str = "ltr"
    is_spread: bool = False
    panels: list[Panel] = field(default_factory=list)
    review_required: bool = False
    review_reasons: list[str] = field(default_factory=list)
    review_severity: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "source_name": self.source_name,
            "width": self.width,
            "height": self.height,
            "reading_direction": self.reading_direction,
            "is_spread": self.is_spread,
            "panels": [p.to_dict() for p in sorted(self.panels, key=lambda p: p.ordinal)],
            "review": {
                "required": self.review_required,
                "severity": self.review_severity,
                "reasons": list(self.review_reasons),
            },
        }


@dataclass(frozen=True)
class PageDescriptor:
    """What the archive/imaging layer knows about one page before panels exist."""

    source_name: str
    width: int
    height: int
    is_spread: bool = False

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 1.0


@dataclass
class PanelSet:
    book: dict[str, Any]
    pages: list[PageInfo]
    warnings: list[str] = field(default_factory=list)
    schema: str = PANEL_SCHEMA
    version: int = PANEL_SCHEMA_VERSION

    @property
    def reading_direction(self) -> str:
        return normalize_direction(str(self.book.get("reading_direction", "ltr")))

    def page(self, index: int) -> PageInfo:
        for p in self.pages:
            if p.index == index:
                return p
        raise KeyError(index)

    def panel_count(self) -> int:
        return sum(len(p.panels) for p in self.pages)

    def validate(self, *, strict_geometry: bool = True, margin: float = 0.03) -> None:
        if self.schema != PANEL_SCHEMA:
            raise PanelDataError(f"unsupported panel schema {self.schema!r}")
        if self.version != PANEL_SCHEMA_VERSION:
            raise PanelDataError(
                f"unsupported panel schema version {self.version}; expected {PANEL_SCHEMA_VERSION}"
            )
        if not self.pages:
            raise PanelDataError("panel set has no pages")
        normalize_direction(str(self.book.get("reading_direction", "ltr")))

        seen_pages: set[int] = set()
        seen_ids: set[str] = set()
        for page in self.pages:
            if page.index in seen_pages:
                raise PanelDataError(f"duplicate page index {page.index}")
            seen_pages.add(page.index)
            if page.width <= 0 or page.height <= 0:
                raise PanelDataError(f"page {page.index}: invalid dimensions")
            normalize_direction(page.reading_direction)
            if not page.panels:
                continue
            ordinals: set[int] = set()
            for panel in page.panels:
                if panel.id in seen_ids:
                    raise PanelDataError(f"duplicate panel id {panel.id!r}")
                seen_ids.add(panel.id)
                if panel.ordinal < 1:
                    raise PanelDataError(f"panel {panel.id}: ordinal must be >= 1")
                if panel.ordinal in ordinals:
                    raise PanelDataError(f"page {page.index}: duplicate ordinal {panel.ordinal}")
                ordinals.add(panel.ordinal)
                panel.ensure_geometry(page.width, page.height, margin=margin, strict=strict_geometry)
            expected = set(range(1, len(page.panels) + 1))
            if ordinals != expected:
                missing = sorted(expected - ordinals)
                extra = sorted(ordinals - expected)
                detail = []
                if missing:
                    detail.append(f"missing {missing}")
                if extra:
                    detail.append(f"unexpected {extra}")
                raise PanelDataError(
                    f"page {page.index}: panel ordinals must be 1..{len(page.panels)} "
                    f"({'; '.join(detail)})"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "version": self.version,
            "book": self.book,
            "pages": [p.to_dict() for p in sorted(self.pages, key=lambda p: p.index)],
            "warnings": list(self.warnings),
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False) + "\n"

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.to_json())
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PanelSet:
        if not isinstance(data, dict):
            raise PanelDataError("panel metadata must be a JSON object")
        schema = data.get("schema", PANEL_SCHEMA)
        version = int(data.get("version", PANEL_SCHEMA_VERSION))
        book = data.get("book")
        pages_raw = data.get("pages")
        if not isinstance(book, dict):
            raise PanelDataError("panel metadata is missing the 'book' object")
        if not isinstance(pages_raw, list):
            raise PanelDataError("panel metadata is missing the 'pages' list")
        pages: list[PageInfo] = []
        for raw in pages_raw:
            if not isinstance(raw, dict):
                raise PanelDataError("each page entry must be an object")
            index = raw.get("index")
            if index is None:
                if "page" in raw:
                    index = int(raw["page"]) - 1
                else:
                    raise PanelDataError("page entry needs 'index' (0-based) or 'page' (1-based)")
            index = int(index)
            width = int(raw.get("width", 0))
            height = int(raw.get("height", 0))
            review = raw.get("review") or {}
            page = PageInfo(
                index=index,
                source_name=str(raw.get("source_name", f"page-{index + 1}")),
                width=width,
                height=height,
                reading_direction=normalize_direction(
                    raw.get("reading_direction"), default=normalize_direction(book.get("reading_direction"))
                ),
                is_spread=bool(raw.get("is_spread", False)),
                review_required=bool(review.get("required", False)),
                review_reasons=[str(x) for x in review.get("reasons", [])],
                review_severity=str(review.get("severity", "none")),
            )
            for prow in raw.get("panels", []) or []:
                page.panels.append(_panel_from_dict(prow, page.index))
            pages.append(page)
        result = cls(book=dict(book), pages=pages, warnings=[str(x) for x in data.get("warnings", [])],
                     schema=str(schema), version=version)
        return result

    @classmethod
    def load(cls, path: Path | str) -> PanelSet:
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise PanelDataError(f"cannot read panel metadata {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise PanelDataError(f"invalid JSON in {path}: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def from_manual_spec(
        cls,
        spec: dict[str, Any],
        pages: Iterable[PageDescriptor],
        *,
        direction: str | None = None,
        title: str = "",
        author: str = "",
        publisher: str = "",
        language: str = "en",
        margin: float = 0.03,
    ) -> PanelSet:
        """Build a validated panel set from a user-authored JSON spec.

        Accepted shapes:

        * a full PanelForge document (see :meth:`from_dict`);
        * a compact spec::

              {"reading_direction": "rtl",
               "pages": [{"page": 2,
                          "panels": [{"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.4,
                                      "ordinal": 1}]}]}

        Page numbers are 1-based in the compact form (``index`` is 0-based in
        the full form). Panel rectangles may be ``x/y/w/h`` or ``rect``.
        """
        descriptors = list(pages)
        if not descriptors:
            raise PanelDataError("cannot build a panel set for an empty archive")

        if "schema" in spec or "book" in spec:
            result = cls.from_dict(spec)
            result.reconcile(descriptors, direction=direction, margin=margin)
            return result

        if not isinstance(spec, dict):
            raise PanelDataError("panel spec must be a JSON object")
        book_direction = normalize_direction(direction or spec.get("reading_direction"), default="ltr")
        by_index: dict[int, list[dict[str, Any]]] = {}
        for raw_page in spec.get("pages", []) or []:
            if not isinstance(raw_page, dict):
                raise PanelDataError("each page entry must be an object")
            if "index" in raw_page:
                idx = int(raw_page["index"])
            elif "page" in raw_page:
                idx = int(raw_page["page"]) - 1
            else:
                raise PanelDataError("page entry needs 'page' (1-based) or 'index' (0-based)")
            if idx < 0 or idx >= len(descriptors):
                raise PanelDataError(
                    f"panel spec names page {idx + 1}, but the archive has {len(descriptors)} pages"
                )
            by_index.setdefault(idx, []).extend(raw_page.get("panels", []) or [])

        page_infos: list[PageInfo] = []
        for i, desc in enumerate(descriptors):
            info = PageInfo(
                index=i,
                source_name=desc.source_name,
                width=desc.width,
                height=desc.height,
                reading_direction=book_direction,
                is_spread=desc.is_spread,
            )
            seen_ids: set[str] = set()
            for j, raw in enumerate(by_index.get(i, []), start=1):
                if not isinstance(raw, dict):
                    raise PanelDataError(f"page {i + 1}: panel entry must be an object")
                source = raw.get("source")
                if source is None:
                    if "rect" in raw:
                        source = raw["rect"]
                    elif all(k in raw for k in ("x", "y", "w", "h")):
                        source = {k: raw[k] for k in ("x", "y", "w", "h")}
                    else:
                        raise PanelDataError(
                            f"page {i + 1} panel {j}: provide 'source', 'rect' or x/y/w/h"
                        )
                rect = Rect.from_dict(source, name=f"page {i + 1} panel {j} source")
                pid = str(raw.get("id") or f"p{i + 1:04d}-{j:03d}")
                base = pid
                n = 2
                while pid in seen_ids:
                    pid = f"{base}-{n}"
                    n += 1
                seen_ids.add(pid)
                panel = Panel(
                    id=pid,
                    ordinal=int(raw.get("ordinal", j)),
                    source=rect,
                    viewport=Rect.from_dict(raw["viewport"], name=f"panel {pid} viewport")
                    if raw.get("viewport")
                    else None,
                    window=Rect.from_dict(raw["window"], name=f"panel {pid} window")
                    if raw.get("window")
                    else None,
                    image=Rect.from_dict(raw["image"], name=f"panel {pid} image")
                    if raw.get("image")
                    else None,
                    polygon=raw.get("polygon"),
                    provenance=PanelSource(
                        detector=str(raw.get("detector", "manual")),
                        detector_version=str(raw.get("detector_version", "1")),
                        method=str(raw.get("method", "manual")),
                        confidence=raw.get("confidence", 1.0),
                        manual_override=bool(raw.get("manual_override", True)),
                    ),
                    warnings=[str(x) for x in raw.get("warnings", [])],
                )
                panel.ensure_geometry(desc.width, desc.height, margin=margin)
                info.panels.append(panel)
            if info.panels:
                info.panels.sort(key=lambda p: p.ordinal)
                info.review_required = any(p.warnings for p in info.panels)
                info.review_reasons = sorted({w for p in info.panels for w in p.warnings})
            page_infos.append(info)

        book = {
            "title": title,
            "author": author,
            "publisher": publisher,
            "language": language,
            "reading_direction": book_direction,
        }
        result = cls(book=book, pages=page_infos)
        result.validate(margin=margin)
        return result

    def reconcile(
        self,
        pages: Iterable[PageDescriptor],
        *,
        direction: str | None = None,
        margin: float = 0.03,
    ) -> None:
        """Align a loaded panel set with the actual archive pages."""
        descriptors = list(pages)
        if not descriptors:
            raise PanelDataError("cannot reconcile against an empty archive")
        existing = {p.index: p for p in self.pages}
        extra = sorted(set(existing) - set(range(len(descriptors))))
        if extra:
            raise PanelDataError(
                f"panel metadata names pages {[i + 1 for i in extra]}, but the archive has "
                f"{len(descriptors)} pages"
            )
        book_direction = normalize_direction(
            direction or self.book.get("reading_direction"), default="ltr"
        )
        self.book["reading_direction"] = book_direction
        new_pages: list[PageInfo] = []
        for i, desc in enumerate(descriptors):
            page = existing.get(i) or PageInfo(
                index=i,
                source_name=desc.source_name,
                width=desc.width,
                height=desc.height,
                reading_direction=book_direction,
                is_spread=desc.is_spread,
            )
            page.source_name = desc.source_name
            page.width = desc.width
            page.height = desc.height
            page.is_spread = desc.is_spread
            if direction is not None:
                page.reading_direction = book_direction
            for panel in page.panels:
                panel.ensure_geometry(desc.width, desc.height, margin=margin)
            page.panels.sort(key=lambda p: p.ordinal)
            new_pages.append(page)
        self.pages = new_pages
        self.validate(margin=margin)


def _panel_from_dict(raw: Any, page_index: int) -> Panel:
    if not isinstance(raw, dict):
        raise PanelDataError(f"page {page_index}: panel entry must be an object")
    if "source" not in raw:
        if "rect" in raw:
            raw = {**raw, "source": raw["rect"]}
        elif all(k in raw for k in ("x", "y", "w", "h")):
            raw = {**raw, "source": {k: raw[k] for k in ("x", "y", "w", "h")}}
        else:
            raise PanelDataError(f"page {page_index}: panel entry is missing 'source'")
    pid = str(raw.get("id") or f"p{page_index + 1:04d}-{int(raw.get('ordinal', 1)):03d}")
    return Panel(
        id=pid,
        ordinal=int(raw.get("ordinal", 1)),
        source=Rect.from_dict(raw["source"], name=f"panel {pid} source"),
        viewport=Rect.from_dict(raw["viewport"], name=f"panel {pid} viewport")
        if raw.get("viewport")
        else None,
        window=Rect.from_dict(raw["window"], name=f"panel {pid} window") if raw.get("window") else None,
        image=Rect.from_dict(raw["image"], name=f"panel {pid} image") if raw.get("image") else None,
        polygon=raw.get("polygon"),
        provenance=PanelSource(
            detector=str(raw.get("detector", "manual")),
            detector_version=str(raw.get("detector_version", "1")),
            method=str(raw.get("method", "manual")),
            confidence=raw.get("confidence", 1.0),
            manual_override=bool(raw.get("manual_override", True)),
        ),
        warnings=[str(x) for x in raw.get("warnings", [])],
    )
