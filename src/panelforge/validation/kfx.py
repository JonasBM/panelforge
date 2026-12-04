"""Inspect a generated KFX and verify the publisher-panel structure.

This is a structural check, not a device test. It proves that the container
parses, that every panel has the region → zoom_target → window → image chain,
that coordinates are internally consistent, that ordinals and reading
direction are what PanelForge intended, and that every referenced resource
exists. It cannot prove what the Kindle firmware does with the file.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from .._vendor.yj_symbols import YJ_SYMBOLS
from ..errors import ValidationFailure
from ..models import PanelSet, Rect

log = logging.getLogger("panelforge.validate")

SYMBOL_NAMES = {10 + i: name for i, name in enumerate(YJ_SYMBOLS[:816])}
TOLERANCE = 1.5e-3

S_BOOK_METADATA = "$490"
S_CONTENT_FEATURES = "$585"
S_DOCUMENT_DATA = "$538"
S_SECTION = "$260"
S_STORYLINE = "$259"
S_EXTERNAL_RESOURCE = "$164"
S_RAW_MEDIA = "$417"

F_ID = "$155"
F_TYPE = "$159"
F_CONTENT_LIST = "$146"
F_LEFT = "$59"
F_TOP = "$58"
F_WIDTH = "$56"
F_HEIGHT = "$57"
F_ORDINAL = "$427"
F_ACTIVATE = "$426"
F_ACTION = "$428"
F_TARGET = "$163"
F_SOURCE = "$474"
F_RESOURCE_NAME = "$175"
F_WINDOW = "$156"
F_STORY_NAME = "$176"
F_FIXED_WIDTH = "$66"
F_FIXED_HEIGHT = "$67"
F_CATEGORIES = "$491"
F_CATEGORY = "$495"
F_METADATA = "$258"
F_KEY = "$492"
F_VALUE = "$307"
F_FEATURES = "$590"
F_DIRECTION = "$192"
F_POSITION = "$183"

SID_ZOOM_IN = 10 + YJ_SYMBOLS.index("zoom_in")
SID_ZOOM_TARGET = 10 + YJ_SYMBOLS.index("zoom_target")
SID_CONTAINER = 10 + YJ_SYMBOLS.index("container")
SID_IMAGE = 10 + YJ_SYMBOLS.index("image")
SID_LTR = 10 + YJ_SYMBOLS.index("ltr")
SID_RTL = 10 + YJ_SYMBOLS.index("rtl")
SID_VIRTUAL_PANEL = 10 + YJ_SYMBOLS.index("virtual_panel")
F_VERSION_MAJOR = "$587"
F_VERSION_MINOR = "$588"


@dataclass
class KfxReport:
    path: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pages: int = 0
    panels: int = 0
    direction: str | None = None
    publisher_panels_declared: bool = False
    canonical_format: tuple[int, int] | None = None
    sections: int = 0
    resources: int = 0
    # Optional parsed geometry: one entry per page, each a list of panel rows
    # with source/visible/window/image Rect objects. Not included by default so
    # normal validation reports stay small.
    geometry: list[list[dict[str, Any]]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": str(self.path),
            "ok": self.ok,
            "pages": self.pages,
            "panels": self.panels,
            "direction": self.direction,
            "publisher_panels_declared": self.publisher_panels_declared,
            "canonical_format": list(self.canonical_format) if self.canonical_format else None,
            "sections": self.sections,
            "resources": self.resources,
            "errors": self.errors,
            "warnings": self.warnings,
        }
        if self.geometry:
            data["geometry"] = [
                [
                    {
                        "ordinal": panel["ordinal"],
                        "source": panel["source"].to_dict(),
                        "visible": panel["visible"].to_dict(),
                        "window": panel["window"].to_dict(),
                        "image": panel["image"].to_dict(),
                        "resource": panel["resource"],
                    }
                    for panel in page
                ]
                for page in self.geometry
            ]
        return data

    def raise_for_errors(self) -> None:
        if self.errors:
            raise ValidationFailure("; ".join(self.errors))


def _ident(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    text = str(value)
    if text.startswith("$") and text[1:].isdigit():
        return int(text[1:])
    return None


def _name(value: Any) -> str:
    sid = _ident(value)
    if sid is not None:
        return SYMBOL_NAMES.get(sid, f"${sid}")
    return str(value)


def _struct(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _list(value: Any) -> list[Any] | None:
    return value if isinstance(value, list) else None


def _field(struct: dict[str, Any] | None, key: str) -> Any:
    if struct is None:
        return None
    if key in struct:
        return struct[key]
    for k, v in struct.items():
        if str(k) == key:
            return v
    return None


def _percent(value: Any) -> float | None:
    struct = _struct(value)
    if struct is None:
        return None
    unit = _name(_field(struct, "$306"))
    raw = _field(struct, F_VALUE)
    if unit not in {"percent", ""} or raw is None:
        return None
    try:
        return float(raw) / 100.0
    except (TypeError, ValueError):
        if isinstance(raw, Decimal):
            return float(raw) / 100.0
        return None


def _rect(struct: dict[str, Any] | None) -> Rect | None:
    if struct is None:
        return None
    left = _percent(_field(struct, F_LEFT))
    top = _percent(_field(struct, F_TOP))
    width = _percent(_field(struct, F_WIDTH))
    height = _percent(_field(struct, F_HEIGHT))
    if None in {left, top, width, height}:
        return None
    return Rect(left, top, width, height)


def _close(a: float, b: float, tol: float = TOLERANCE) -> bool:
    return abs(a - b) <= tol


def _rect_close(a: Rect, b: Rect, tol: float = TOLERANCE) -> bool:
    return _close(a.x, b.x, tol) and _close(a.y, b.y, tol) and _close(a.w, b.w, tol) and _close(a.h, b.h, tol)


def _walk_structs(value: Any):
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from _walk_structs(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk_structs(v)


def _category_value(metadata: dict[str, Any], category: str, key: str) -> Any:
    for cm in _list(_field(metadata, F_CATEGORIES)) or []:
        cm = _struct(cm)
        if cm is None or _name(_field(cm, F_CATEGORY)) != category:
            continue
        for row in _list(_field(cm, F_METADATA)) or []:
            row = _struct(row)
            if row is not None and str(_field(row, F_KEY)) == key:
                return _field(row, F_VALUE)
    return None


def _feature_version(features_fragment: dict[str, Any], key: str) -> tuple[int, int] | None:
    for feature in _list(_field(features_fragment, F_FEATURES)) or []:
        feature = _struct(feature)
        if feature is None or str(_field(feature, "$492")) != key:
            continue
        vi = _struct(_field(feature, "$589"))
        ver = _struct(_field(vi, "version")) if vi else None
        major = _field(ver, F_VERSION_MAJOR)
        minor = _field(ver, F_VERSION_MINOR)
        try:
            return int(major), int(minor)
        except (TypeError, ValueError):
            return None
    return None


BENIGN_KFXLIB = (
    "Unknown KCB data",
    "Unknown kindle_audit_metadata",
    "Unknown symbols feature",
    "Adding book_navigation",
    "Import symbol table",
)


def _load(path: Path, messages: list[str]):
    from ..exporters.kfx import _install_calibre_stub

    _install_calibre_stub()
    from .._vendor.kfxlib import YJ_Book, set_logger

    class _Collector:
        def _add(self, level, msg):
            text = str(msg)
            messages.append(f"{level}: {text}")
            log.debug("kfxlib %s: %s", level, text)

        def debug(self, msg): pass
        def info(self, msg): pass
        def warn(self, msg): self._add("WARNING", msg)
        def warning(self, msg): self._add("WARNING", msg)
        def error(self, msg): self._add("ERROR", msg)
        def exception(self, msg): self._add("ERROR", msg)

    set_logger(_Collector())
    try:
        book = YJ_Book(str(path))
        book.decode_book()
        return book
    finally:
        set_logger(None)


def validate_kfx(
    path: Path | str,
    expected: PanelSet | None = None,
    *,
    include_geometry: bool = False,
) -> KfxReport:
    path = Path(path).expanduser().resolve()
    report = KfxReport(path=path)
    if not path.is_file():
        report.errors.append(f"KFX file does not exist: {path}")
        return report
    with path.open("rb") as fh:
        signature = fh.read(4)
    if path.stat().st_size < 64 or signature != b"CONT":
        report.errors.append("not a KFX container (missing CONT signature)")
        return report

    messages: list[str] = []
    try:
        book = _load(path, messages)
    except Exception as exc:
        report.errors.append(f"kfxlib could not parse the container: {exc}")
        return report
    for message in messages:
        if any(benign in message for benign in BENIGN_KFXLIB):
            continue
        if message.startswith("ERROR:"):
            report.errors.append(f"kfxlib {message}")
        elif message.startswith("WARNING:"):
            report.warnings.append(f"kfxlib {message}")

    metadata = book.fragments.get(S_BOOK_METADATA)
    if metadata is None:
        report.errors.append("book_metadata ($490) is missing")
    else:
        value = metadata.value
        fixed = _category_value(value, "kindle_capability_metadata", "yj_fixed_layout")
        publisher = _category_value(value, "kindle_capability_metadata", "yj_publisher_panels")
        report.publisher_panels_declared = str(publisher) not in {"", "None", "0", "False", "false"}
        if fixed is None:
            report.errors.append("kindle_capability_metadata has no yj_fixed_layout")
        if expected is not None and expected.panel_count() and not report.publisher_panels_declared:
            report.errors.append(
                "book_metadata does not declare yj_publisher_panels although panels were requested"
            )

    features = book.fragments.get(S_CONTENT_FEATURES)
    if features is None:
        report.errors.append("content_features ($585) is missing")
    else:
        fixed_feature = _feature_version(features.value, "yj_non_pdf_fixed_layout")
        if fixed_feature is None:
            report.errors.append("content_features lacks yj_non_pdf_fixed_layout")
        report.canonical_format = _feature_version(features.value, "CanonicalFormat")
        if report.canonical_format is None:
            report.warnings.append("content_features lacks CanonicalFormat")
        elif report.canonical_format < (2, 0):
            report.warnings.append(
                f"CanonicalFormat is {report.canonical_format[0]}."
                f"{report.canonical_format[1]}; PanelForge emits 2.0"
            )
        if expected is not None and expected.panel_count():
            version = _feature_version(features.value, "yj_publisher_panels")
            if version is None:
                report.errors.append("content_features lacks yj_publisher_panels")
            elif version < (2, 0):
                report.warnings.append(
                    f"yj_publisher_panels feature version is {version[0]}.{version[1]}, expected 2.0"
                )

    doc = book.fragments.get(S_DOCUMENT_DATA)
    if doc is None:
        report.errors.append("document_data ($538) is missing")
    else:
        direction_sid = _ident(_field(doc.value, F_DIRECTION))
        report.direction = "rtl" if direction_sid == SID_RTL else "ltr" if direction_sid == SID_LTR else None
        if report.direction is None:
            report.errors.append("document_data has no ltr/rtl direction")
        elif expected is not None and report.direction != expected.reading_direction:
            report.errors.append(
                f"document direction is {report.direction}, expected {expected.reading_direction}"
            )

    sections = list(book.fragments.get_all(S_SECTION))
    report.sections = len(sections)
    if not sections:
        report.errors.append("no section fragments ($260)")
        return report

    resources = {
        str(fragment.fid)
        for fragment in book.fragments.get_all(S_EXTERNAL_RESOURCE)
        if fragment.fid is not None
    }
    report.resources = len(resources)
    raw_locations = {
        str(fragment.fid)
        for fragment in book.fragments.get_all(S_RAW_MEDIA)
        if fragment.fid is not None
    }

    # Reading order gives the page order; fall back to fragment order.
    ordered_sections: list[Any] = []
    if doc is not None:
        for order in _list(_field(doc.value, "$169")) or []:
            order = _struct(order)
            for section_name in _list(_field(order, "$170")) or []:
                for section in sections:
                    if str(section.fid) == str(section_name):
                        ordered_sections.append(section)
                        break
        if not ordered_sections:
            ordered_sections = list(sections)
    else:
        ordered_sections = list(sections)

    positioned_eids: set[int] = set()
    position_map_fragment = book.fragments.get("$265")
    if position_map_fragment is not None:
        for entry in _list(position_map_fragment.value) or []:
            eid = _ident(_field(_struct(entry), "$185"))
            if eid is not None:
                positioned_eids.add(eid)
    else:
        report.warnings.append("KFX has no position_id_map ($265); panels are not addressable")

    parsed_pages: list[list[dict[str, Any]]] = []
    for page_index, section in enumerate(ordered_sections):
        page_template = _page_template(section.value)
        if page_template is None:
            report.errors.append(f"section {section.fid}: no page template")
            parsed_pages.append([])
            continue
        width = _field(page_template, F_FIXED_WIDTH)
        height = _field(page_template, F_FIXED_HEIGHT)
        if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            report.errors.append(f"section {section.fid}: invalid page box {width}x{height}")
            parsed_pages.append([])
            continue
        if _field(page_template, f"${SID_VIRTUAL_PANEL}") is not None:
            report.warnings.append(
                f"section {section.fid}: virtual_panel is enabled; publisher panels may not "
                "take precedence on every firmware"
            )
        story_name = _name(_field(page_template, F_STORY_NAME))
        story = None
        for candidate in book.fragments.get_all(S_STORYLINE):
            if str(candidate.fid) == story_name:
                story = candidate
                break
        if story is None:
            report.errors.append(f"section {section.fid}: storyline {story_name} not found")
            parsed_pages.append([])
            continue
        panels, page_errors = _parse_page(
            story.value, width, height, resources, raw_locations, positioned_eids
        )
        report.errors.extend(f"page {page_index + 1}: {e}" for e in page_errors)
        parsed_pages.append(panels)
        report.panels += len(panels)

    report.pages = len(parsed_pages)
    if include_geometry:
        report.geometry = parsed_pages
    if expected is not None:
        _compare(report, parsed_pages, expected)
    return report


def _page_template(section: dict[str, Any]) -> dict[str, Any] | None:
    templates = _list(_field(section, "$141"))
    if not templates:
        return None
    return _struct(templates[0])


def _parse_page(
    story: dict[str, Any],
    page_w: int,
    page_h: int,
    resources: set[str],
    raw_locations: set[str],
    positioned_eids: set[int],
) -> tuple[list[dict[str, Any]], list[str]]:
    errors: list[str] = []
    content = _list(_field(story, F_CONTENT_LIST)) or []
    targets: dict[int, dict[str, Any]] = {}
    for element in _walk_structs(content):
        if _name(_field(element, F_TYPE)) != "zoom_target":
            continue
        eid = _ident(_field(element, F_ID))
        if eid is not None:
            targets[eid] = element

    panels: list[dict[str, Any]] = []
    regions = [
        element
        for element in content
        if isinstance(element, dict)
        and _field(element, F_ORDINAL) is not None
        and _field(element, F_ACTIVATE) is not None
    ]
    seen_ordinals: list[int] = []
    for region in regions:
        ordinal = _field(region, F_ORDINAL)
        try:
            ordinal = int(ordinal)
        except (TypeError, ValueError):
            errors.append(f"panel region has a non-integer ordinal {ordinal!r}")
            continue
        seen_ordinals.append(ordinal)
        source = _rect(region)
        if source is None:
            errors.append(f"panel {ordinal}: source rectangle is incomplete")
            continue
        activate = _list(_field(region, F_ACTIVATE)) or []
        target_id = None
        for entry in activate:
            entry = _struct(entry)
            if entry is None:
                continue
            if _name(_field(entry, F_ACTION)) == "zoom_in":
                target_id = _ident(_field(entry, F_TARGET))
                break
        if target_id is None:
            errors.append(f"panel {ordinal}: activate has no zoom_in target")
            continue
        target = targets.get(target_id)
        if target is None:
            errors.append(f"panel {ordinal}: zoom_target {target_id} is missing")
            continue
        if positioned_eids:
            target_eid = _ident(_field(target, F_ID))
            for label, eid in (("region", _ident(_field(region, F_ID))), ("target", target_eid)):
                if eid is not None and eid not in positioned_eids:
                    errors.append(f"panel {ordinal}: {label} {eid} has no reading position")
        windows = _list(_field(target, F_CONTENT_LIST)) or []
        window = _struct(windows[0]) if windows else None
        window_rect = _rect(window)
        if window is None or window_rect is None:
            errors.append(f"panel {ordinal}: zoom_target has no complete window")
            continue
        images = _list(_field(window, F_CONTENT_LIST)) or []
        image = _struct(images[0]) if images else None
        image_rect = _rect(image)
        if image is None or image_rect is None:
            errors.append(f"panel {ordinal}: window has no complete image")
            continue
        if positioned_eids:
            for label, element in (("window", window), ("image", image)):
                eid = _ident(_field(element, F_ID))
                if eid is not None and eid not in positioned_eids:
                    errors.append(f"panel {ordinal}: {label} {eid} has no reading position")
        resource = _name(_field(image, F_RESOURCE_NAME))
        if resource not in resources:
            errors.append(f"panel {ordinal}: image resource {resource!r} does not exist")
        if image_rect.w <= 0 or image_rect.h <= 0:
            errors.append(f"panel {ordinal}: zoom image has a non-positive size")
            continue
        visible = Rect(
            -image_rect.x / image_rect.w,
            -image_rect.y / image_rect.h,
            1.0 / image_rect.w,
            1.0 / image_rect.h,
        )
        if (
            visible.x > source.x + TOLERANCE
            or visible.y > source.y + TOLERANCE
            or visible.right < source.right - TOLERANCE
            or visible.bottom < source.bottom - TOLERANCE
        ):
            errors.append(
                f"panel {ordinal}: zoom shows {visible.to_dict()}, which does not "
                f"contain source {source.to_dict()}"
            )
        panels.append(
            {
                "ordinal": ordinal,
                "source": source,
                "visible": visible,
                "window": window_rect,
                "image": image_rect,
                "resource": resource,
            }
        )

    if sorted(seen_ordinals) != list(range(1, len(seen_ordinals) + 1)):
        errors.append(f"panel ordinals are not 1..{len(seen_ordinals)}: {sorted(seen_ordinals)}")
    panels.sort(key=lambda p: p["ordinal"])
    return panels, errors


def _compare(report: KfxReport, parsed: list[list[dict[str, Any]]], expected: PanelSet) -> None:
    expected_pages = sorted(expected.pages, key=lambda p: p.index)
    if len(parsed) != len(expected_pages):
        report.errors.append(
            f"KFX has {len(parsed)} pages, panel metadata has {len(expected_pages)}"
        )
    for i, page in enumerate(expected_pages):
        if i >= len(parsed):
            break
        got = parsed[i]
        want = sorted(page.panels, key=lambda p: p.ordinal)
        if len(got) != len(want):
            report.errors.append(
                f"page {i + 1}: KFX has {len(got)} panels, expected {len(want)}"
            )
            continue
        for g, w in zip(got, want, strict=True):
            if g["ordinal"] != w.ordinal:
                report.errors.append(
                    f"page {i + 1}: panel ordinal {g['ordinal']} != {w.ordinal}"
                )
            if not _rect_close(g["source"], w.source):
                report.errors.append(
                    f"page {i + 1} panel {w.ordinal}: source {g['source'].to_dict()} "
                    f"!= expected {w.source.to_dict()}"
                )
            viewport = w.viewport or w.source
            if not _rect_close(g["visible"], viewport):
                report.errors.append(
                    f"page {i + 1} panel {w.ordinal}: zoom shows "
                    f"{g['visible'].to_dict()} != expected viewport {viewport.to_dict()}"
                )
            viewport_aspect = viewport.aspect(page.width, page.height)
            window_aspect = g["window"].aspect(page.width, page.height)
            if abs(viewport_aspect - window_aspect) / max(viewport_aspect, 1e-9) > 2 * TOLERANCE:
                report.errors.append(
                    f"page {i + 1} panel {w.ordinal}: window aspect "
                    f"{window_aspect:.6f} != viewport aspect {viewport_aspect:.6f}"
                )
