"""Guided View framing policy and cached re-framing.

Framing is deliberately separated from panel detection. A panel's ``source``
rectangle is the detection result; this module turns those sources plus the
cached text-box evidence into ``viewport`` rectangles and recomputes the
``window``/``image`` geometry. Consequently changing the framing policy can
reuse cached detection and never invokes model inference.

The default ``adaptive`` policy is source-tight. It expands only where a
balloon or caption materially crosses a panel boundary. The ``legacy`` policy
keeps the original uniform 1.2% page-fraction context so existing output can be
reproduced or compared.
"""

from __future__ import annotations

import math
from typing import Any

from ..models import PanelSet, Rect
from .refine import page_gray
from .viewport import (
    ADAPTIVE_FRAMING_VERSION,
    DEFAULT_CONTEXT,
    TEXT_OVERLAP_RATIO,
    _contains,
    _intersection,
    adaptive_viewports_for_panels,
    balloon_boxes,
    viewports_for_panels,
)

FRAMING_SCHEMA = "panelforge.framing"
FRAMING_VERSION = 1
FRAMING_POLICIES = {"adaptive", "legacy"}
DEFAULT_TARGET_ASPECT = 0.75  # Kindle Paperwhite portrait display (e.g. 1236x1648)
DEFAULT_LEGACY_MARGIN = 0.03
ADAPTIVE_MARGIN = 0.0


def validate_policy(policy: str) -> str:
    value = str(policy or "adaptive").strip().lower()
    if value not in FRAMING_POLICIES:
        raise ValueError(
            f"unknown framing policy {policy!r}; expected adaptive or legacy"
        )
    return value


def geometry_margin(policy: str, legacy_margin: float = DEFAULT_LEGACY_MARGIN) -> float:
    """Window margin implied by a framing policy.

    Adaptive framing uses the largest aspect-preserving window (zero uniform
    margin), so full-width panels reach the display edges. The legacy policy
    retains the previous 3% per-side margin.
    """
    return ADAPTIVE_MARGIN if validate_policy(policy) == "adaptive" else legacy_margin


def text_boxes_from_report(report: dict[str, Any] | None) -> dict[int, list[dict[str, Any]]]:
    """Extract per-page model text boxes from a cached detection report.

    Model reports put the boxes under ``model_diagnostics.text_boxes``;
    hybrid/multipass reports use ``hybrid_diagnostics.model_text_boxes``. The
    return key is the 0-based page index.
    """
    result: dict[int, list[dict[str, Any]]] = {}
    if not report:
        return result
    stats = report.get("stats")
    if not isinstance(stats, dict):
        return result
    pages = stats.get("pages")
    if not isinstance(pages, list):
        return result
    for fallback_index, entry in enumerate(pages):
        if not isinstance(entry, dict):
            continue
        try:
            index = int(entry.get("page", fallback_index + 1)) - 1
        except (TypeError, ValueError):
            index = fallback_index
        if index < 0:
            continue
        diagnostics = (
            entry.get("hybrid_diagnostics")
            or entry.get("model_diagnostics")
            or {}
        )
        if not isinstance(diagnostics, dict):
            continue
        boxes = (
            diagnostics.get("model_text_boxes")
            or diagnostics.get("text_boxes")
            or []
        )
        if isinstance(boxes, list) and boxes:
            result.setdefault(index, []).extend(
                box for box in boxes if isinstance(box, dict)
            )
    return result


def _ratio(outer: Rect, inner: Rect) -> float:
    ix0, iy0, ix1, iy1 = _intersection(outer, inner)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0) / max(inner.area, 1.0e-9)


def _screen_fill(viewport: Rect, page_w: int, page_h: int, target_aspect: float) -> float:
    """Area fraction of a target screen used without distorting the viewport.

    A viewport is fitted to the screen preserving aspect. A wider viewport
    fills the width and leaves vertical bars; a taller one fills the height and
    leaves horizontal bars. The area fraction is ``min(r/s, s/r)``. Neither a
    larger viewport nor a larger window is automatically better: the score is
    1.0 only when the viewport aspect matches the target display.
    """
    if target_aspect <= 0:
        return 0.0
    aspect = viewport.aspect(page_w, page_h)
    if aspect <= 0:
        return 0.0
    return min(1.0, aspect / target_aspect, target_aspect / aspect)


def _page_metrics(
    page,
    *,
    text_boxes: list[dict[str, Any]],
    gray,
    target_aspect: float,
) -> dict[str, Any]:
    panels = sorted(page.panels, key=lambda p: p.ordinal)
    sources = [panel.source for panel in panels]
    viewports = [panel.viewport or panel.source for panel in panels]
    balloons = balloon_boxes(text_boxes, gray) if text_boxes else []

    area_ratios: list[float] = []
    magnifications: list[float] = []
    screen_fills: list[float] = []
    full_width_windows = 0
    full_height_windows = 0
    full_width_source_windows = 0
    full_width_sources = 0
    for panel in panels:
        source = panel.source
        viewport = panel.viewport or source
        area_ratios.append(viewport.area / max(source.area, 1.0e-9))
        # Linear source-to-viewport magnification: 1.0 is a tight source view.
        magnifications.append(
            math.sqrt(max(source.area, 0.0) / max(viewport.area, 1.0e-9))
        )
        screen_fills.append(_screen_fill(viewport, page.width, page.height, target_aspect))
        if panel.window is not None:
            if panel.window.w >= 1.0 - 1.0e-6:
                full_width_windows += 1
            if panel.window.h >= 1.0 - 1.0e-6:
                full_height_windows += 1
            if source.w >= 0.995:
                full_width_sources += 1
                if panel.window.w >= 1.0 - 1.0e-6:
                    full_width_source_windows += 1

    substantive_total = 0
    substantive_complete = 0
    substantive_omitted: list[int] = []
    meaningful = 0
    covered = 0
    crossing = 0
    uncovered: list[int] = []
    for text_index, balloon in enumerate(balloons):
        text_box = Rect(
            float(text_boxes[text_index]["x"]),
            float(text_boxes[text_index]["y"]),
            float(text_boxes[text_index]["w"]),
            float(text_boxes[text_index]["h"]),
        ).clipped()
        if text_box.area >= 0.0015 and text_box.h >= 0.02:
            centre_y = text_box.y + text_box.h / 2
            banner = (
                (centre_y < 0.06 or centre_y > 0.94)
                and text_box.h < 0.08
                and not any(_contains(source, balloon) for source in sources)
            )
            if not banner:
                substantive_total += 1
                if not panels or any(
                    _contains(viewport, balloon) for viewport in viewports
                ):
                    substantive_complete += 1
                else:
                    substantive_omitted.append(text_index)
        hits = [
            index
            for index, source in enumerate(sources)
            if _ratio(source, balloon) >= TEXT_OVERLAP_RATIO
        ]
        if not hits:
            continue
        meaningful += 1
        if len(hits) >= 2:
            crossing += 1
        if any(_contains(viewport, balloon) for viewport in viewports):
            covered += 1
        else:
            uncovered.append(text_index)

    return {
        "page": page.index + 1,
        "panels": len(panels),
        "expanded": sum(1 for ratio in area_ratios if ratio > 1.0 + 1.0e-6),
        "mean_viewport_area_ratio": (
            round(sum(area_ratios) / len(area_ratios), 4) if area_ratios else 0.0
        ),
        "max_viewport_area_ratio": round(max(area_ratios), 4) if area_ratios else 0.0,
        "mean_source_magnification": (
            round(sum(magnifications) / len(magnifications), 4)
            if magnifications
            else 0.0
        ),
        "mean_screen_fill": (
            round(sum(screen_fills) / len(screen_fills), 4)
            if screen_fills
            else 0.0
        ),
        "full_width_windows": full_width_windows,
        "full_height_windows": full_height_windows,
        "full_width_sources": full_width_sources,
        "full_width_source_windows": full_width_source_windows,
        "text_total": len(text_boxes),
        "text_meaningful": meaningful,
        "text_crossing": crossing,
        "text_covered": covered,
        "text_uncovered": uncovered,
        "text_substantive": substantive_total,
        "text_complete": substantive_complete,
        "text_omitted": substantive_omitted,
    }


def frame_panel_set(
    panel_set: PanelSet,
    *,
    pages: list[Any] | None = None,
    report: dict[str, Any] | None = None,
    text_boxes_by_page: dict[int, list[dict[str, Any]]] | None = None,
    policy: str = "adaptive",
    target_aspect: float = DEFAULT_TARGET_ASPECT,
    legacy_margin: float = DEFAULT_LEGACY_MARGIN,
) -> dict[str, Any]:
    """Apply a framing policy to every automatic panel in ``panel_set``.

    Manual panels (``provenance.manual_override``) are never changed: their
    explicit viewport remains the operator's decision. Automatic panels get a
    fresh viewport from their source and cached text evidence; ``window`` and
    ``image`` are recomputed because the viewport changed.

    ``pages`` is an optional list of decoded ``PageImage`` objects used to find
    white balloon outlines. Without them the conservative text-box fallback is
    used. ``report`` supplies cached text boxes when ``text_boxes_by_page`` is
    omitted. No model inference is performed.
    """
    policy = validate_policy(policy)
    if text_boxes_by_page is None:
        text_boxes_by_page = text_boxes_from_report(report)
    margin = geometry_margin(policy, legacy_margin)
    page_images = {index: page for index, page in enumerate(pages or [])}

    page_rows: list[dict[str, Any]] = []
    totals = {
        "panels": 0,
        "manual_panels": 0,
        "expanded": 0,
        "viewport_area": 0.0,
        "source_area": 0.0,
        "screen_fill": 0.0,
        "magnification": 0.0,
        "text_total": 0,
        "text_meaningful": 0,
        "text_crossing": 0,
        "text_covered": 0,
        "text_uncovered": 0,
        "text_substantive": 0,
        "text_complete": 0,
        "text_omitted": 0,
        "full_width_windows": 0,
        "full_width_sources": 0,
        "full_width_source_windows": 0,
        "suppressed_text_panel_pairs": 0,
        "panels_with_ownership_suppression": 0,
    }
    for page in sorted(panel_set.pages, key=lambda p: p.index):
        automatic = [
            panel for panel in page.panels if not panel.provenance.manual_override
        ]
        text_boxes = text_boxes_by_page.get(page.index, [])
        image = page_images.get(page.index)
        gray = page_gray(image.data) if image is not None and text_boxes else None
        balloons = balloon_boxes(text_boxes, gray) if text_boxes else []
        if automatic:
            if policy == "adaptive":
                viewports, _associations = adaptive_viewports_for_panels(
                    [panel.source for panel in automatic],
                    text_boxes,
                    gray=gray,
                    balloons=balloons,
                )
            else:
                viewports, _associations = viewports_for_panels(
                    [panel.source for panel in automatic],
                    text_boxes,
                    context=DEFAULT_CONTEXT,
                    gray=gray,
                    balloons=balloons,
                )
            for panel, result in zip(automatic, viewports, strict=True):
                panel.viewport = (
                    None if result.viewport == panel.source else result.viewport
                )
                panel.window = None
                panel.image = None
                panel.ensure_geometry(page.width, page.height, margin=margin)
        metrics = _page_metrics(
            page,
            text_boxes=text_boxes,
            gray=gray,
            target_aspect=target_aspect,
        )
        metrics["manual_panels"] = len(page.panels) - len(automatic)
        if automatic:
            metrics["suppressed_text_panel_pairs"] = sum(
                len(result.suppressed_text_ids) for result in viewports
            )
            metrics["panels_with_ownership_suppression"] = sum(
                1 for result in viewports if result.suppressed_text_ids
            )
        else:
            metrics["suppressed_text_panel_pairs"] = 0
            metrics["panels_with_ownership_suppression"] = 0
        page_rows.append(metrics)
        totals["panels"] += metrics["panels"]
        totals["manual_panels"] += metrics["manual_panels"]
        totals["expanded"] += metrics["expanded"]
        totals["screen_fill"] += metrics["mean_screen_fill"] * metrics["panels"]
        totals["magnification"] += (
            metrics["mean_source_magnification"] * metrics["panels"]
        )
        source_area = sum(panel.source.area for panel in page.panels)
        viewport_area = sum(
            (panel.viewport or panel.source).area for panel in page.panels
        )
        totals["source_area"] += source_area
        totals["viewport_area"] += viewport_area
        totals["text_total"] += metrics["text_total"]
        totals["text_meaningful"] += metrics["text_meaningful"]
        totals["text_crossing"] += metrics["text_crossing"]
        totals["text_covered"] += metrics["text_covered"]
        totals["text_uncovered"] += len(metrics["text_uncovered"])
        totals["text_substantive"] += metrics["text_substantive"]
        totals["text_complete"] += metrics["text_complete"]
        totals["text_omitted"] += len(metrics["text_omitted"])
        totals["full_width_windows"] += metrics["full_width_windows"]
        totals["full_width_sources"] += metrics["full_width_sources"]
        totals["full_width_source_windows"] += metrics["full_width_source_windows"]
        totals["suppressed_text_panel_pairs"] += metrics["suppressed_text_panel_pairs"]
        totals["panels_with_ownership_suppression"] += metrics[
            "panels_with_ownership_suppression"
        ]

    panels = totals["panels"]
    summary = {
        "policy": policy,
        "implementation": ADAPTIVE_FRAMING_VERSION,
        "window_margin": margin,
        "target_aspect": target_aspect,
        "panels": panels,
        "manual_panels": totals["manual_panels"],
        "expanded": totals["expanded"],
        "source_area": round(totals["source_area"], 6),
        "viewport_area": round(totals["viewport_area"], 6),
        "mean_viewport_area_ratio": (
            round(totals["viewport_area"] / totals["source_area"], 4)
            if totals["source_area"]
            else 0.0
        ),
        "mean_screen_fill": (
            round(totals["screen_fill"] / panels, 4) if panels else 0.0
        ),
        "screen_fill_sum": round(totals["screen_fill"], 4),
        "mean_source_magnification": (
            round(totals["magnification"] / panels, 4) if panels else 0.0
        ),
        "text_meaningful": totals["text_meaningful"],
        "text_crossing": totals["text_crossing"],
        "text_covered": totals["text_covered"],
        "text_uncovered": totals["text_uncovered"],
        "text_substantive": totals["text_substantive"],
        "text_complete": totals["text_complete"],
        "text_omitted": totals["text_omitted"],
        "full_width_windows": totals["full_width_windows"],
        "full_width_sources": totals["full_width_sources"],
        "full_width_source_windows": totals["full_width_source_windows"],
        "suppressed_text_panel_pairs": totals["suppressed_text_panel_pairs"],
        "panels_with_ownership_suppression": totals[
            "panels_with_ownership_suppression"
        ],
        "pages": page_rows,
    }
    if totals["manual_panels"]:
        summary["note"] = "manual viewport overrides were preserved unchanged"
    return {
        "schema": FRAMING_SCHEMA,
        "version": FRAMING_VERSION,
        **summary,
    }
