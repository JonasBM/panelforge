"""Content-aware Guided View viewport construction.

The activation rectangle is the detected panel. The effective zoom viewport is
usually the panel plus a small context margin. When a detected text region
(balloon or caption) crosses the panel boundary, the viewport is extended
exactly enough to include that text and no blanket percentage of the
neighbouring panel.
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


@dataclass
class ViewportResult:
    viewport: Rect
    text_ids: list[int] = field(default_factory=list)
    expanded: bool = False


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


def _balloon_box(text: Rect, gray: np.ndarray | None) -> Rect:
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
        import cv2

        white = (gray >= 242).astype(np.uint8)
        count, _labels, stats, _cent = cv2.connectedComponentsWithStats(white, 8)
        h, w = gray.shape
        x0 = max(0, int(text.x * w))
        y0 = max(0, int(text.y * h))
        x1 = min(w, round(text.right * w))
        y1 = min(h, round(text.bottom * h))
        if x1 <= x0 or y1 <= y0:
            return fallback
        selected: list[tuple[int, int, int, int]] = []
        page_area = max(1, h * w)
        for index in range(1, count):
            cx, cy, cw, ch, area = stats[index]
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

    balloons = [_balloon_box(box, gray) for box in boxes]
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
