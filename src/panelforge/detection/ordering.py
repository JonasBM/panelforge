"""Deterministic reading-order sorting for detected panels.

Kumiko is given the reading direction, but its internal set iteration is not a
stable contract. PanelForge re-sorts the cleaned boxes so exports are
reproducible.

The primary algorithm is a recursive X-Y cut over the panel rectangles:

1. if a horizontal gap separates a top group from a bottom group, read the top
   group first;
2. otherwise, if a vertical gap separates columns, read them right-to-left for
   RTL or left-to-right for LTR;
3. recurse inside each group.

This handles rows, grids, tall side panels beside a stack of small panels and
T-junction layouts. The earlier row-band algorithm could interleave a tall
panel with lower panels in another column. If no rectangular gap exists
(overlapping/irregular art), a row-aware fallback keeps ordering stable.
"""

from __future__ import annotations

from ..models import Rect

ROW_OVERLAP = 0.5
MIN_GAP = 1.0e-4


def _gaps(intervals: list[tuple[float, float]]) -> list[float]:
    """Return gap midpoints between unioned intervals."""
    if not intervals:
        return []
    ordered = sorted(intervals)
    gaps: list[float] = []
    end = ordered[0][1]
    for start, stop in ordered[1:]:
        if start - end >= -0.0015:
            gaps.append((end + start) / 2.0)
        end = max(end, stop)
    return gaps


def _xy_order(panels: list[Rect], rtl: bool) -> list[Rect]:
    if len(panels) <= 1:
        return list(panels)
    for cut in sorted(_gaps([(p.y, p.bottom) for p in panels]), reverse=True):
        top = [p for p in panels if p.bottom <= cut + MIN_GAP]
        bottom = [p for p in panels if p.y >= cut - MIN_GAP]
        if top and bottom and len(top) + len(bottom) == len(panels):
            return _xy_order(top, rtl) + _xy_order(bottom, rtl)
    for cut in sorted(_gaps([(p.x, p.right) for p in panels]), reverse=True):
        left = [p for p in panels if p.right <= cut + MIN_GAP]
        right = [p for p in panels if p.x >= cut - MIN_GAP]
        if left and right and len(left) + len(right) == len(panels):
            if rtl:
                return _xy_order(right, rtl) + _xy_order(left, rtl)
            return _xy_order(left, rtl) + _xy_order(right, rtl)
    return []


def _row_order(panels: list[Rect], rtl: bool) -> list[Rect]:
    ordered = sorted(
        panels, key=lambda p: (round(p.y, 4), -p.x if rtl else p.x, p.x, p.y)
    )
    rows: list[list[Rect]] = []
    row_top = row_bottom = 0.0
    for panel in ordered:
        if not rows:
            rows.append([panel])
            row_top, row_bottom = panel.y, panel.bottom
            continue
        band = max(row_bottom - row_top, 1e-9)
        overlap = min(panel.bottom, row_bottom) - max(panel.y, row_top)
        if overlap >= ROW_OVERLAP * min(panel.h, band) and panel.y < row_bottom - 1e-6:
            rows[-1].append(panel)
            # A tall panel must not pull lower panels into its row.
            row_bottom = min(row_bottom, panel.bottom)
        else:
            rows.append([panel])
            row_top, row_bottom = panel.y, panel.bottom
    out: list[Rect] = []
    for row in rows:
        row.sort(key=lambda p: (-p.x if rtl else p.x, p.y))
        out.extend(row)
    return out


def sort_reading_order(panels: list[Rect], direction: str) -> list[Rect]:
    if not panels:
        return []
    rtl = direction == "rtl"
    if rtl:
        ordered = _xy_order(panels, rtl)
        if len(ordered) == len(panels):
            return ordered
    return _row_order(panels, rtl)
