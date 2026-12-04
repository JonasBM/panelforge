"""Content-aware Guided View viewport construction.

The activation rectangle is the detected panel. The effective zoom viewport is
usually the panel plus a small context margin. When a detected text region
(balloon or caption) crosses the panel boundary, the viewport is extended
exactly enough to include that text and no blanket percentage of the
neighbouring panel.

Two policies are kept deliberately separate:

``legacy``
    The original 1.2% page-fraction context margin per side, unioned with any
    associated balloon. It is retained so cached books can be re-exported with
    the previous framing without re-running detection.
``adaptive``
    Source-tight framing. The viewport starts exactly at the detected panel and
    is expanded only on the sides where an associated balloon/caption actually
    crosses the source boundary. There is no blanket context margin.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..models import Rect

DEFAULT_CONTEXT = 0.012
TEXT_PAD = 0.004
TEXT_OVERLAP_RATIO = 0.04
TEXT_NEAR_DISTANCE = 0.012
ADAPTIVE_FRAMING_VERSION = "panelforge-framing-v2-ownership"

# Ownership thresholds are deliberately conservative. A text box/balloon is
# considered owned by a panel only when most of the glyph box and most of the
# balloon body sit inside that panel. Suppression is considered only for a
# panel that contains almost none of the glyph box, so a visible clipped
# fragment keeps the generous expansion.
OWNER_TEXT_CONTAINMENT = 0.55
OWNER_BALLOON_CONTAINMENT = 0.50
OWNER_SCORE_TIE = 0.05
CLIPPED_TEXT_LIMIT = 0.12
NONOWNER_BALLOON_LIMIT = 0.45


@dataclass
class ViewportResult:
    viewport: Rect
    text_ids: list[int] = field(default_factory=list)
    expanded: bool = False
    suppressed_text_ids: list[int] = field(default_factory=list)


def _intersection(a: Rect, b: Rect) -> tuple[float, float, float, float]:
    x0 = max(a.x, b.x)
    y0 = max(a.y, b.y)
    x1 = min(a.right, b.right)
    y1 = min(a.bottom, b.bottom)
    if x1 <= x0 or y1 <= y0:
        return 0.0, 0.0, 0.0, 0.0
    return x0, y0, x1, y1


def _distance(a: Rect, b: Rect) -> float:
    ix0, iy0, ix1, iy1 = _intersection(a, b)
    if ix1 > ix0 and iy1 > iy0:
        return 0.0
    dx = max(0.0, max(a.x, b.x) - min(a.right, b.right))
    dy = max(0.0, max(a.y, b.y) - min(a.bottom, b.bottom))
    return (dx * dx + dy * dy) ** 0.5


def _rect_from_record(record: dict[str, Any]) -> Rect:
    return Rect(
        float(record["x"]),
        float(record["y"]),
        float(record["w"]),
        float(record["h"]),
    ).clipped()


def _union(a: Rect, b: Rect) -> Rect:
    x0 = min(a.x, b.x)
    y0 = min(a.y, b.y)
    x1 = max(a.right, b.right)
    y1 = max(a.bottom, b.bottom)
    return Rect(x0, y0, x1 - x0, y1 - y0).clipped()


@dataclass(frozen=True)
class _WhiteComponents:
    count: int
    stats: np.ndarray
    width: int
    height: int


def _white_components(gray: np.ndarray) -> _WhiteComponents | None:
    """Find white connected components once for all text boxes on a page."""
    try:
        import cv2

        white = (gray >= 242).astype(np.uint8)
        count, _labels, stats, _cent = cv2.connectedComponentsWithStats(white, 8)
        height, width = gray.shape
        return _WhiteComponents(count, stats, width, height)
    except Exception:
        return None


def _balloon_box(
    text: Rect,
    gray: np.ndarray | None,
    *,
    components: _WhiteComponents | None = None,
) -> Rect:
    """Find the white balloon/caption component around a text box.

    Text detections describe the letters, not the balloon outline. The white
    connected component enclosed by the balloon outline gives the full
    associated balloon; if the white area is unbounded (no closed outline), the
    text box is padded conservatively instead.
    """
    fallback = Rect(
        text.x - 0.015, text.y - 0.012, text.w + 0.03, text.h + 0.024
    ).clipped()
    if gray is None:
        return fallback
    try:
        found = components or _white_components(gray)
        if found is None:
            return fallback
        h, w = found.height, found.width
        x0 = max(0, int(text.x * w))
        y0 = max(0, int(text.y * h))
        x1 = min(w, round(text.right * w))
        y1 = min(h, round(text.bottom * h))
        if x1 <= x0 or y1 <= y0:
            return fallback
        selected: list[tuple[int, int, int, int]] = []
        page_area = max(1, h * w)
        for index in range(1, found.count):
            cx, cy, cw, ch, area = found.stats[index]
            if area < 30:
                continue
            # Page margins/background are not balloon interiors.
            if (
                area > 0.40 * page_area
                or cx <= 0.01 * w
                or cy <= 0.01 * h
                or cx + cw >= 0.99 * w
                or cy + ch >= 0.99 * h
            ):
                continue
            ix0, iy0 = max(x0, cx), max(y0, cy)
            ix1, iy1 = min(x1, cx + cw), min(y1, cy + ch)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            overlap = (ix1 - ix0) * (iy1 - iy0)
            if overlap / max((x1 - x0) * (y1 - y0), 1) < 0.15:
                continue
            selected.append((cx, cy, cx + cw, cy + ch))
        if not selected:
            return fallback
        bx0 = min(item[0] for item in selected) / w
        by0 = min(item[1] for item in selected) / h
        bx1 = max(item[2] for item in selected) / w
        by1 = max(item[3] for item in selected) / h
        box = Rect(bx0, by0, bx1 - bx0, by1 - by0).clipped()
        # Avoid a white background that is not enclosed by the balloon.
        if box.w > 0.45 or box.h > 0.45 or box.area > 6 * max(text.area, 1e-6):
            return fallback
        return Rect(
            box.x - 0.004, box.y - 0.004, box.w + 0.008, box.h + 0.008
        ).clipped()
    except Exception:
        return fallback


def balloon_boxes(
    text_boxes: list[dict[str, Any]], gray: np.ndarray | None
) -> list[Rect]:
    """Return one white-component balloon/caption box for each text box."""
    boxes = [_rect_from_record(record) for record in text_boxes]
    components = _white_components(gray) if gray is not None else None
    return [
        _balloon_box(text, gray, components=components) for text in boxes
    ]


def _context(source: Rect, margin: float = DEFAULT_CONTEXT) -> Rect:
    return Rect(
        source.x - margin,
        source.y - margin,
        source.w + 2 * margin,
        source.h + 2 * margin,
    ).clipped()


def viewports_for_panels(
    panels: list[Rect],
    text_boxes: list[dict[str, Any]],
    *,
    context: float = DEFAULT_CONTEXT,
    pad: float = TEXT_PAD,
    gray: np.ndarray | None = None,
    balloons: list[Rect] | None = None,
) -> tuple[list[ViewportResult], list[dict[str, Any]]]:
    """Associate text with panels and build minimal viewports.

    A text box is associated with a panel when it overlaps that panel
    materially, or when it is very close to the panel edge. A crossing balloon
    therefore expands both adjacent panels; a caption inside a panel expands
    only if it crosses the source boundary.
    """
    boxes = [_rect_from_record(record) for record in text_boxes]
    assignments: dict[int, list[int]] = {i: [] for i in range(len(panels))}
    diagnostics: list[dict[str, Any]] = []
    for text_index, text_box in enumerate(boxes):
        text_area = max(text_box.area, 1e-9)
        chosen: list[int] = []
        best_overlap = 0.0
        best_panel: int | None = None
        for panel_index, source in enumerate(panels):
            overlap = _intersection(source, text_box)
            overlap_area = max(0.0, overlap[2] - overlap[0]) * max(
                0.0, overlap[3] - overlap[1]
            )
            ratio = overlap_area / text_area
            if ratio > best_overlap:
                best_overlap = ratio
                best_panel = panel_index
            if ratio >= TEXT_OVERLAP_RATIO:
                chosen.append(panel_index)
        # A near-but-not-overlapping box normally belongs to the nearest panel
        # only; do not let it expand several neighbours.
        if not chosen and best_panel is not None and _distance(
            panels[best_panel], text_box
        ) <= TEXT_NEAR_DISTANCE:
            chosen = [best_panel]
        chosen = sorted(set(chosen))
        for panel_index in chosen:
            assignments[panel_index].append(text_index)
        diagnostics.append(
            {
                "text_index": text_index,
                "assigned_panels": [i + 1 for i in chosen],
                "overlap_ratio": round(best_overlap, 4),
            }
        )

    if balloons is None:
        balloons = balloon_boxes(text_boxes, gray)
    results: list[ViewportResult] = []
    for panel_index, source in enumerate(panels):
        viewport = _context(source, context)
        ids = assignments[panel_index]
        for text_index in ids:
            content = balloons[text_index]
            viewport = _union(
                viewport,
                Rect(
                    content.x - pad,
                    content.y - pad,
                    content.w + 2 * pad,
                    content.h + 2 * pad,
                ).clipped(),
            )
        results.append(
            ViewportResult(viewport=viewport, text_ids=ids, expanded=bool(ids))
        )

    # A balloon crossing several thin stacked panels can make every one of
    # them expand by several times while showing the same content. Keep the
    # expansion on the panel with the largest source area (the best context)
    # and leave the redundant thin panels at their normal context margin.
    for text_index, content in enumerate(balloons):
        containing = [
            index
            for index, result in enumerate(results)
            if content.x >= result.viewport.x - 1e-6
            and content.y >= result.viewport.y - 1e-6
            and content.right <= result.viewport.right + 1e-6
            and content.bottom <= result.viewport.bottom + 1e-6
        ]
        if len(containing) < 2:
            continue
        primary = max(containing, key=lambda index: panels[index].area)
        for index in containing:
            if index == primary:
                continue
            result = results[index]
            ratio = (result.viewport.w * result.viewport.h) / max(
                panels[index].area, 1e-9
            )
            if ratio > 1.8:
                results[index] = ViewportResult(
                    viewport=_context(panels[index], context),
                    text_ids=result.text_ids,
                    expanded=False,
                )
    return results, diagnostics


def _contains(outer: Rect, inner: Rect, tolerance: float = 1.0e-6) -> bool:
    return (
        outer.x <= inner.x + tolerance
        and outer.y <= inner.y + tolerance
        and outer.right >= inner.right - tolerance
        and outer.bottom >= inner.bottom - tolerance
    )


def _pad_only_crossing_sides(
    current: Rect, content: Rect, pad: float
) -> Rect:
    """Pad a content box only where it extends beyond the current viewport.

    This keeps the expansion asymmetric: a caption leaving a panel on the right
    adds space on the right, not an equal border around all four sides.
    """
    left = pad if content.x < current.x - 1.0e-6 else 0.0
    top = pad if content.y < current.y - 1.0e-6 else 0.0
    right = pad if content.right > current.right + 1.0e-6 else 0.0
    bottom = pad if content.bottom > current.bottom + 1.0e-6 else 0.0
    return Rect(
        content.x - left,
        content.y - top,
        content.w + left + right,
        content.h + top + bottom,
    ).clipped()


def adaptive_viewports_for_panels(
    panels: list[Rect],
    text_boxes: list[dict[str, Any]],
    *,
    pad: float = TEXT_PAD,
    overlap_ratio: float = TEXT_OVERLAP_RATIO,
    gray: np.ndarray | None = None,
    balloons: list[Rect] | None = None,
) -> tuple[list[ViewportResult], list[dict[str, Any]]]:
    """Build source-tight viewports with only content-required expansion.

    The source rectangle is the complete base viewport. A balloon/caption is
    associated with every panel whose source it materially overlaps. The
    viewport grows only for an associated balloon that is not already contained
    by the source, and only on the sides where it crosses the boundary. Text
    wholly inside a panel therefore adds no padding at all; a balloon spanning
    two panels expands both in the direction of the crossing.
    """
    boxes = [_rect_from_record(record) for record in text_boxes]
    if balloons is None:
        balloons = balloon_boxes(text_boxes, gray)
    assignments: dict[int, list[int]] = {i: [] for i in range(len(panels))}
    diagnostics: list[dict[str, Any]] = []
    text_ratios: list[list[float]] = []
    balloon_ratios: list[list[float]] = []
    for text_index, text_box in enumerate(boxes):
        text_area = max(text_box.area, 1e-9)
        content = balloons[text_index]
        balloon_area = max(content.area, 1e-9)
        chosen: list[int] = []
        row_text: list[float] = []
        row_balloon: list[float] = []
        for panel_index, source in enumerate(panels):
            text_overlap = _intersection(source, text_box)
            text_ratio = (
                max(0.0, text_overlap[2] - text_overlap[0])
                * max(0.0, text_overlap[3] - text_overlap[1])
                / text_area
            )
            balloon_overlap = _intersection(source, content)
            balloon_ratio = (
                max(0.0, balloon_overlap[2] - balloon_overlap[0])
                * max(0.0, balloon_overlap[3] - balloon_overlap[1])
                / balloon_area
            )
            row_text.append(text_ratio)
            row_balloon.append(balloon_ratio)
            if max(text_ratio, balloon_ratio) >= overlap_ratio:
                chosen.append(panel_index)
        text_ratios.append(row_text)
        balloon_ratios.append(row_balloon)
        chosen = sorted(set(chosen))
        for panel_index in chosen:
            assignments[panel_index].append(text_index)
        diagnostics.append(
            {
                "text_index": text_index,
                "assigned_panels": [i + 1 for i in chosen],
                "retained_panels": [i + 1 for i in chosen],
                "suppressed_panels": [],
                "owner_panel": None,
                "owner_score": None,
                "overlap_ratio": round(max(row_text, default=0.0), 4),
                "balloon_overlap_ratio": round(max(row_balloon, default=0.0), 4),
            }
        )

    def panel_viewport(panel_index: int, ids: list[int]) -> Rect:
        viewport = panels[panel_index]
        for text_index in ids:
            content = _union(balloons[text_index], boxes[text_index])
            # A balloon wholly inside the panel (or the panel's source already
            # covering it) must not introduce any margin.
            if _contains(viewport, content):
                continue
            viewport = _union(
                viewport, _pad_only_crossing_sides(viewport, content, pad)
            )
        return viewport

    preliminary = [
        panel_viewport(index, assignments[index])
        for index in range(len(panels))
    ]
    suppressed: dict[int, list[int]] = {i: [] for i in range(len(panels))}

    for text_index, diagnostic in enumerate(diagnostics):
        chosen = [
            index for index in range(len(panels))
            if (index + 1) in diagnostic["assigned_panels"]
        ]
        if len(chosen) < 2:
            continue
        # An owner must contain most of the glyph box and balloon body, have
        # the text centre inside its source, and its fully expanded viewport
        # must contain the complete dialogue.
        candidates: list[tuple[float, int]] = []
        for panel_index in chosen:
            source = panels[panel_index]
            text_box = boxes[text_index]
            balloon = balloons[text_index]
            centre_x = text_box.x + text_box.w / 2
            centre_y = text_box.y + text_box.h / 2
            centre_inside = (
                source.x <= centre_x <= source.right
                and source.y <= centre_y <= source.bottom
            )
            text_ratio = text_ratios[text_index][panel_index]
            balloon_ratio = balloon_ratios[text_index][panel_index]
            if (
                text_ratio >= OWNER_TEXT_CONTAINMENT
                and balloon_ratio >= OWNER_BALLOON_CONTAINMENT
                and centre_inside
                and _contains(preliminary[panel_index], text_box)
                and _contains(preliminary[panel_index], balloon)
            ):
                score = 0.55 * text_ratio + 0.45 * balloon_ratio
                candidates.append((score, panel_index))
        if not candidates:
            diagnostic["ownership"] = "ambiguous_retained"
            continue
        best_score = max(score for score, _ in candidates)
        # Reading order breaks an ownership tie: panels is already in reading
        # order, so the first panel with a comparable score wins.
        owner = min(
            panel_index
            for score, panel_index in candidates
            if best_score - score <= OWNER_SCORE_TIE
        )
        diagnostic["owner_panel"] = owner + 1
        diagnostic["owner_score"] = round(best_score, 4)
        diagnostic["ownership"] = "owner"
        for panel_index in chosen:
            if panel_index == owner:
                continue
            text_ratio = text_ratios[text_index][panel_index]
            balloon_ratio = balloon_ratios[text_index][panel_index]
            if (
                text_ratio >= OWNER_TEXT_CONTAINMENT
                and balloon_ratio >= OWNER_BALLOON_CONTAINMENT
            ):
                # Another plausible owner: keep the generous viewport.
                continue
            if (
                text_ratio < CLIPPED_TEXT_LIMIT
                and balloon_ratio < NONOWNER_BALLOON_LIMIT
            ):
                suppressed[panel_index].append(text_index)
                diagnostic["suppressed_panels"].append(panel_index + 1)
            else:
                diagnostic.setdefault("retained_for_clipping", []).append(
                    panel_index + 1
                )
        diagnostic["retained_panels"] = [
            i + 1 for i in chosen if text_index not in suppressed[i]
        ]

    results: list[ViewportResult] = []
    for panel_index, source in enumerate(panels):
        suppressed_ids = suppressed[panel_index]
        ids = [
            text_index for text_index in assignments[panel_index]
            if text_index not in suppressed_ids
        ]
        viewport = panel_viewport(panel_index, ids)
        results.append(
            ViewportResult(
                viewport=viewport,
                text_ids=ids,
                expanded=viewport != source,
                suppressed_text_ids=suppressed_ids,
            )
        )
    return results, diagnostics


def viewports_for_policy(
    panels: list[Rect],
    text_boxes: list[dict[str, Any]],
    *,
    policy: str = "adaptive",
    context: float = DEFAULT_CONTEXT,
    pad: float = TEXT_PAD,
    gray: np.ndarray | None = None,
) -> tuple[list[ViewportResult], list[dict[str, Any]]]:
    """Dispatch to the requested framing policy.

    ``legacy`` is the previous uniform 1.2% context; ``adaptive`` is
    source-tight and requires no blanket percentage margin.
    """
    if policy == "legacy":
        return viewports_for_panels(
            panels, text_boxes, context=context, pad=pad, gray=gray
        )
    if policy == "adaptive":
        return adaptive_viewports_for_panels(
            panels, text_boxes, pad=pad, gray=gray
        )
    raise ValueError(f"unknown framing policy {policy!r}")
