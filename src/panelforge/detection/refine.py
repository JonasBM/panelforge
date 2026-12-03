"""Region-level subdivision of candidate panels.

The recursive white-gutter pass is deliberately conservative: a gutter must
span a whole region. That is what prevents it from cutting through artwork, but
it also means that a full-width row containing several side-by-side panels is
returned as one merged panel when one of the internal gutters is interrupted by
a speech balloon, a sound effect or a noisy scan.

This module re-examines each candidate panel. It looks for panel boundaries
that were missed by the page-level cut:

* a pair of near-parallel dark panel borders with a white band between them
  (the usual manga panel frame, including a band crossed by a balloon);
* a narrow, almost fully white band that runs across the region.

A separator is only accepted when it spans the region (or is interrupted only
by a compact bridge), when the white band between the borders is real, and when
both resulting pieces are large enough to be panels. Thin strips at a region
edge are rejected. This keeps internal art lines from being mistaken for panel
boundaries while recovering genuine merged panels.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from ..models import Rect

WHITE = 242
DARK = 100
MAX_SCALE = 2000
MIN_PANEL_AREA = 0.02
MIN_PANEL_SIDE = 0.06
BRIDGE_LOW = 0.5


def _longest_run(mask: np.ndarray) -> int:
    """Length of the longest True run in a boolean array (vectorised)."""
    if not mask.any():
        return 0
    padded = np.concatenate(([False], mask, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return int((edges[1::2] - edges[0::2]).max())


@dataclass
class Separator:
    orientation: str  # "h" or "v"
    position: int     # pixel coordinate in the analysed image
    white: float
    bridge: float
    longest_missing: float
    coverage: float
    score: float
    blocked: bool = False


def page_gray(image_bytes: bytes) -> np.ndarray:
    """Decode a page for geometric analysis, capped at ``MAX_SCALE``."""
    im = Image.open(io.BytesIO(image_bytes)).convert("L")
    width, height = im.size
    scale = min(1.0, MAX_SCALE / max(width, height))
    if scale < 1.0:
        im = im.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))),
            Image.Resampling.BILINEAR,
        )
    return np.asarray(im, dtype=np.uint8)


def _line_groups(gray: np.ndarray, region: tuple[int, int, int, int]) -> list[dict]:
    """Long straight dark lines inside ``region`` (pixel coordinates)."""
    x0, y0, x1, y1 = region
    w, h = x1 - x0, y1 - y0
    crop = gray[y0:y1, x0:x1]
    mask = (crop < DARK).astype(np.uint8) * 255
    groups: list[dict] = []
    for horizontal in (True, False):
        dim = w if horizontal else h
        kernel = (
            (max(8, int(0.25 * dim)), 1)
            if horizontal
            else (1, max(8, int(0.25 * dim)))
        )
        opened = cv2.morphologyEx(
            mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, kernel)
        )
        n, _labels, stats, _cent = cv2.connectedComponentsWithStats(opened, 8)
        segments: list[tuple[float, int, int, float, int]] = []
        for i in range(1, n):
            x, y, bw, bh, _area = stats[i]
            length = bw if horizontal else bh
            thickness = bh if horizontal else bw
            if thickness > max(10, 0.015 * (h if horizontal else w)):
                continue
            pos = y + bh / 2 if horizontal else x + bw / 2
            start = int(x if horizontal else y)
            end = start + int(length)
            segments.append((pos, start, end, length / dim, thickness))
        segments.sort()
        local: list[dict] = []
        for pos, start, end, cov, thickness in segments:
            placed = False
            for group in local:
                if (
                    abs(group["pos"] - pos) <= max(3, 0.008 * dim)
                    and end >= group["start"] - 0.05 * dim
                    and start <= group["end"] + 0.05 * dim
                ):
                    group["pos"] = (group["pos"] * group["total"] + pos * cov) / (
                        group["total"] + cov
                    )
                    group["total"] += cov
                    group["start"] = min(group["start"], start)
                    group["end"] = max(group["end"], end)
                    group["thickness"] = max(group["thickness"], thickness)
                    group["segments"].append((start, end))
                    placed = True
                    break
            if not placed:
                local.append(
                    {
                        "pos": pos + (y0 if horizontal else x0),
                        "start": start,
                        "end": end,
                        "total": cov,
                        "thickness": thickness,
                        "segments": [(start, end)],
                        "orientation": "h" if horizontal else "v",
                    }
                )
        groups.extend(local)

    # Join collinear interrupted borders and compute true span coverage.
    for group in groups:
        span = (x1 - x0) if group["orientation"] == "h" else (y1 - y0)
        intervals = sorted(group["segments"])
        union: list[tuple[int, int]] = []
        for a, b in intervals:
            if union and a <= union[-1][1]:
                union[-1] = (union[-1][0], max(union[-1][1], b))
            else:
                union.append((a, b))
        group["coverage"] = sum(b - a for a, b in union) / max(1, span)
        group["start"] = min(a for a, _ in union)
        group["end"] = max(b for _, b in union)

    # Merge groups that sit on the same border line (a balloon can split one
    # frame line into several morphological components).
    merged: list[dict] = []
    for group in groups:
        placed = False
        for existing in merged:
            if (
                existing["orientation"] == group["orientation"]
                and abs(existing["pos"] - group["pos"])
                <= max(2, 0.006 * (h if group["orientation"] == "v" else w))
            ):
                existing["segments"].extend(group["segments"])
                existing["pos"] = (existing["pos"] + group["pos"]) / 2
                existing["thickness"] = max(
                    existing["thickness"], group["thickness"]
                )
                placed = True
                break
        if not placed:
            merged.append(
                {
                    **group,
                    "segments": list(group["segments"]),
                }
            )
    for group in merged:
        span = (x1 - x0) if group["orientation"] == "h" else (y1 - y0)
        intervals = sorted(group["segments"])
        union: list[tuple[int, int]] = []
        for a, b in intervals:
            if union and a <= union[-1][1]:
                union[-1] = (union[-1][0], max(union[-1][1], b))
            else:
                union.append((a, b))
        group["coverage"] = sum(b - a for a, b in union) / max(1, span)
        group["start"] = min(a for a, _ in union)
        group["end"] = max(b for _, b in union)
    return merged


def _band_stats(
    gray: np.ndarray,
    region: tuple[int, int, int, int],
    orientation: str,
    p1: float,
    p2: float,
    t1: int,
    t2: int,
) -> tuple[float, float, float]:
    """White fraction and longest non-gutter run in the band between lines."""
    x0, y0, x1, y1 = region
    low_pos = min(p1, p2) + (t1 if p1 < p2 else t2) / 2.0 + 1
    high_pos = max(p1, p2) - (t2 if p1 < p2 else t1) / 2.0 - 1
    a, b = round(low_pos), round(high_pos)
    if b - a < 1:
        return 1.0, 0.0, 0.0
    if orientation == "h":
        band = gray[a:b, x0:x1]
        per = (band >= WHITE).mean(axis=0)
    else:
        band = gray[y0:y1, a:b]
        per = (band >= WHITE).mean(axis=1)
    if per.size == 0:
        return 0.0, 1.0, 1.0
    low = per < BRIDGE_LOW
    longest = _longest_run(low)
    return float(per.mean()), float(low.mean()), longest / len(per)


def _candidates(
    gray: np.ndarray, region: tuple[int, int, int, int]
) -> list[Separator]:
    x0, y0, x1, y1 = region
    w, h = x1 - x0, y1 - y0
    groups = _line_groups(gray, region)
    candidates: list[tuple[Separator, bool]] = []
    for i, first in enumerate(groups):
        for second in groups[i + 1 :]:
            if first["orientation"] != second["orientation"]:
                continue
            page_dim = gray.shape[0] if first["orientation"] == "h" else gray.shape[1]
            span_dim = w if first["orientation"] == "h" else h
            gap = abs(first["pos"] - second["pos"])
            if gap < 1 or gap > 0.035 * page_dim:
                continue
            white, bridge, longest = _band_stats(
                gray,
                region,
                first["orientation"],
                first["pos"],
                second["pos"],
                first["thickness"],
                second["thickness"],
            )
            if white < 0.55 or bridge > 0.45 or longest > 0.30:
                continue
            big = max(first["coverage"], second["coverage"])
            small = min(first["coverage"], second["coverage"])
            if not (
                (big >= 0.50 and small >= 0.20)
                or (
                    white >= 0.68
                    and big >= 0.30
                    and small >= 0.12
                    and longest >= 0.02
                )
            ):
                continue
            position = (first["pos"] + second["pos"]) / 2
            edge = 0.012 * span_dim
            low_edge = (y0 if first["orientation"] == "h" else x0) + edge
            high_edge = (y1 if first["orientation"] == "h" else x1) - edge
            if position <= low_edge or position >= high_edge:
                continue
            score = (
                big * 2.2
                + small * 1.0
                + white * 0.3
                + (1.0 - gap / max(1.0, page_dim)) * 0.2
            )
            candidates.append(
                (
                    Separator(
                        orientation=first["orientation"],
                        position=round(position),
                        white=white,
                        bridge=bridge,
                        longest_missing=longest,
                        coverage=big,
                        score=score,
                    ),
                    position,
                )
            )
    # A single dark panel border can bound an interrupted white gutter whose
    # opposite border is hidden by a balloon or too fragmented to detect as a
    # line. (Daemons 0003.1 page 3 is the reference case.) Such a gutter is
    # accepted only when it is genuinely interrupted: a perfectly continuous
    # white band is usually just blank art inside a panel.
    for orientation in ("h", "v"):
        span_dim = w if orientation == "h" else h
        positions = range(y0, y1) if orientation == "h" else range(x0, x1)
        profile: dict[int, tuple[float, float]] = {}
        for pos in positions:
            line = gray[y0:y1, pos] if orientation == "v" else gray[pos, x0:x1]
            light = line >= WHITE
            fraction = float(light.mean())
            longest = _longest_run(~light)
            profile[pos] = (fraction, longest / max(1, span_dim))
        run_positions = [
            pos
            for pos in positions
            if profile[pos][0] >= 0.70 and profile[pos][1] <= 0.35
        ]
        runs: list[tuple[int, int]] = []
        for pos in run_positions:
            if runs and pos == runs[-1][1]:
                runs[-1] = (runs[-1][0], pos + 1)
            else:
                runs.append((pos, pos + 1))
        for line in groups:
            if line["orientation"] != orientation:
                continue
            if line["coverage"] < 0.30:
                continue
            if line["thickness"] > 0.006 * (gray.shape[0] if orientation == "h" else gray.shape[1]):
                continue
            center = line["pos"]
            half = line["thickness"] / 2.0
            low_edge = (y0 if orientation == "h" else x0)
            high_edge = (y1 if orientation == "h" else x1)
            for start, stop in runs:
                if stop <= low_edge + 1 or start >= high_edge - 1:
                    continue
                thickness = stop - start
                if thickness > max(1, int(0.02 * (h if orientation == "h" else w))):
                    continue
                run_center = (start + stop) / 2.0
                distance = abs(run_center - center)
                if distance > 0.03 * (h if orientation == "h" else w):
                    continue
                if not (start - 3 <= center + half and stop + 3 >= center - half):
                    continue
                if run_center > center:
                    outer = stop
                    white, bridge, longest_fraction = _band_stats(
                        gray, region, orientation, center, outer,
                        line["thickness"], 2,
                    )
                else:
                    outer = start
                    white, bridge, longest_fraction = _band_stats(
                        gray, region, orientation, outer, center, 2,
                        line["thickness"],
                    )
                if (
                    white < 0.78
                    or bridge > 0.15
                    or longest_fraction < 0.02
                    or longest_fraction > 0.12
                ):
                    continue
                score = line["coverage"] * 2.0 + white * 0.4 + 0.2
                candidates.append(
                    (
                        Separator(
                            orientation=orientation,
                            position=round(run_center),
                            white=white,
                            bridge=bridge,
                            longest_missing=longest_fraction,
                            coverage=float(line["coverage"]),
                            score=score,
                        ),
                        run_center,
                    )
                )

    candidates.sort(key=lambda item: -item[0].score)
    out: list[Separator] = []
    for separator, _position in candidates:
        span = w if separator.orientation == "h" else h
        if any(
            separator.orientation == kept.orientation
            and abs(separator.position - kept.position) < 0.015 * span
            for kept in out
        ):
            continue
        out.append(separator)
    return out


def _split(
    gray: np.ndarray,
    region: tuple[int, int, int, int],
    separator: Separator,
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    x0, y0, x1, y1 = region
    position = separator.position
    if separator.orientation == "h":
        return (x0, y0, x1, position), (x0, position, x1, y1)
    return (x0, y0, position, y1), (position, y0, x1, y1)


def _acceptable(
    region: tuple[int, int, int, int],
    parts: tuple[tuple[int, int, int, int], tuple[int, int, int, int]],
    page_area: int,
    page_w: int,
    page_h: int,
) -> bool:
    for part in parts:
        if (part[2] - part[0]) * (part[3] - part[1]) / page_area < MIN_PANEL_AREA:
            return False
        if (
            min(part[2] - part[0], part[3] - part[1])
            < MIN_PANEL_SIDE * min(page_w, page_h)
        ):
            return False
    return True


def _refine_region(
    gray: np.ndarray,
    region: tuple[int, int, int, int],
    *,
    depth: int,
    blocked: list[Separator],
    hints: list[tuple[int, int, int, int]] | None = None,
) -> list[tuple[int, int, int, int]]:
    x0, y0, x1, y1 = region
    if depth > 12 or x1 - x0 < 25 or y1 - y0 < 25:
        return [region]
    page_h, page_w = gray.shape
    page_area = page_h * page_w
    for separator in _candidates(gray, region):
        parts = _split(gray, region, separator)
        if not _acceptable(region, parts, page_area, page_w, page_h):
            separator.blocked = True
            blocked.append(separator)
            continue
        if (
            separator.coverage < 0.80
            and not (
                separator.white >= 0.68 and separator.longest_missing >= 0.02
            )
            and separator.orientation == "v"
            and hints
            and any(
                hint[0] < separator.position < hint[2]
                and min(hint[3], region[3]) - max(hint[1], region[1]) > 0.05 * (region[3] - region[1])
                for hint in hints
            )
        ):
            # A vertical boundary that stops part-way down the region (for
            # example the divider of a top row) must not be extended through a
            # full-width panel below it. A hint box from the other detector
            # spanning the cut is the evidence that the cut is only local.
            separator.blocked = True
            blocked.append(separator)
            continue
        left = _refine_region(
            gray, parts[0], depth=depth + 1, blocked=blocked, hints=hints
        )
        right = _refine_region(
            gray, parts[1], depth=depth + 1, blocked=blocked, hints=hints
        )
        return left + right
    return [region]


def _framed(gray: np.ndarray, box: Rect) -> bool:
    """True when the rectangle is surrounded by panel-border-like dark lines.

    Refinement is only safe for framed panels. A borderless splash illustration
    (common in Western comics) has convincing-looking white gaps between
    figures, but they are not panel boundaries. Such regions are left to the
    conservative gutter/Kumiko result instead of being split by art edges.
    """
    page_h, page_w = gray.shape
    x0 = max(0, int(box.x * page_w))
    y0 = max(0, int(box.y * page_h))
    x1 = min(page_w, round(box.right * page_w))
    y1 = min(page_h, round(box.bottom * page_h))
    if x1 - x0 < 30 or y1 - y0 < 30:
        return False
    band = max(2, int(0.012 * min(page_w, page_h)))
    crop = gray[y0:y1, x0:x1]
    dark = crop < DARK
    left = float(dark[:, :band].any(axis=1).mean())
    right = float(dark[:, -band:].any(axis=1).mean())
    top = float(dark[:band, :].any(axis=0).mean())
    bottom = float(dark[-band:, :].any(axis=0).mean())
    sides = (left, right, top, bottom)
    # Page margins can truncate two sides of an otherwise framed region, so use
    # total border support rather than requiring a complete rectangle. Real
    # borderless splash art scores near zero (see the licensed Western fixture).
    return sum(sides) >= 0.8 and max(sides) >= 0.5


def refine_boxes(
    gray: np.ndarray,
    boxes: list[Rect],
    *,
    hints: list[Rect] | None = None,
) -> tuple[list[Rect], int]:
    """Subdivide candidate panel rectangles.

    Returns the refined rectangles and the number of strong separators that
    could not be applied because a side would be a sliver. A non-zero value is
    evidence that the original candidate may still contain merged panels.
    """
    page_h, page_w = gray.shape
    out: list[Rect] = []
    blocked: list[Separator] = []
    pixel_hints = [
        (
            max(0, int(h.x * page_w)),
            max(0, int(h.y * page_h)),
            min(page_w, round(h.right * page_w)),
            min(page_h, round(h.bottom * page_h)),
        )
        for h in (hints or [])
    ]
    for box in boxes:
        x0 = max(0, int(box.x * page_w))
        y0 = max(0, int(box.y * page_h))
        x1 = min(page_w, round(box.right * page_w))
        y1 = min(page_h, round(box.bottom * page_h))
        if x1 - x0 < 10 or y1 - y0 < 10 or not _framed(gray, box):
            out.append(box)
            continue
        parts = _refine_region(
            gray, (x0, y0, x1, y1), depth=0, blocked=blocked, hints=pixel_hints
        )
        for px0, py0, px1, py1 in parts:
            out.append(
                Rect(
                    px0 / page_w,
                    py0 / page_h,
                    (px1 - px0) / page_w,
                    (py1 - py0) / page_h,
                ).clipped()
            )
    return out, len(blocked)


def _strict_gutter_inside(gray: np.ndarray, box: Rect) -> bool:
    """True when a full-span, almost perfectly white band crosses ``box``.

    Used only as review evidence on an already accepted panel; it never splits
    a panel. The very strict threshold means ordinary white areas in artwork do
    not qualify.
    """
    page_h, page_w = gray.shape
    x0 = max(0, int(box.x * page_w))
    y0 = max(0, int(box.y * page_h))
    x1 = min(page_w, round(box.right * page_w))
    y1 = min(page_h, round(box.bottom * page_h))
    if x1 - x0 < 30 or y1 - y0 < 30:
        return False
    crop = gray[y0:y1, x0:x1]
    h, w = crop.shape
    for horizontal in (True, False):
        span = h if horizontal else w
        for pos in range(1, span - 1):
            line = crop[pos, :] if horizontal else crop[:, pos]
            white = line >= WHITE
            fraction = float(white.mean())
            if fraction < 0.92:
                continue
            if _longest_run(~white) / len(line) <= 0.10:
                return True
    return False


def merge_small_fragments(boxes: list[Rect]) -> tuple[list[Rect], int]:
    """Merge tiny fragments into a neighbouring panel they were split from."""
    panels = [Rect(b.x, b.y, b.w, b.h) for b in boxes]
    merged_count = 0

    def adjacent(a: Rect, b: Rect) -> bool:
        gap_x = max(b.x - a.right, a.x - b.right)
        gap_y = max(b.y - a.bottom, a.y - b.bottom)
        overlap_x = min(a.right, b.right) - max(a.x, b.x)
        overlap_y = min(a.bottom, b.bottom) - max(a.y, b.y)
        if abs(gap_x) <= 0.012 and overlap_y >= 0.5 * min(a.h, b.h):
            return True
        return bool(abs(gap_y) <= 0.012 and overlap_x >= 0.5 * min(a.w, b.w))

    for _ in range(50):
        small = [
            i
            for i, panel in enumerate(panels)
            if panel.area < 0.018 or min(panel.w, panel.h) < 0.045
        ]
        if not small:
            break
        index = min(small, key=lambda i: panels[i].area)
        panel = panels[index]
        candidates = [
            j
            for j, other in enumerate(panels)
            if j != index and other.area > panel.area and adjacent(panel, other)
        ]
        if not candidates:
            if panel.area < 0.012:
                panels.pop(index)
                merged_count += 1
                continue
            break
        target = max(candidates, key=lambda j: panels[j].area)
        other = panels[target]
        panels[target] = Rect(
            min(panel.x, other.x),
            min(panel.y, other.y),
            max(panel.right, other.right) - min(panel.x, other.x),
            max(panel.bottom, other.bottom) - min(panel.y, other.y),
        ).clipped()
        panels.pop(index)
        merged_count += 1
    kept = [panel for panel in panels if panel.area >= 0.009]
    merged_count += len(panels) - len(kept)
    return kept, merged_count


def strict_merged_count(gray: np.ndarray, boxes: list[Rect]) -> int:
    """Count final panels with a full-span, almost-white band crossing them."""
    return sum(1 for box in boxes if _strict_gutter_inside(gray, box))


def missing_split_count(gray: np.ndarray, boxes: list[Rect]) -> int:
    """Count final panels that contain a *valid* undetected panel separator.

    This is the review signal for a false success: unlike a generic internal
    line, the candidate here would produce two properly sized panels. The
    refined detector normally consumes these; a non-zero count means the page
    fell back to an unrefined candidate set or the evidence was ambiguous.
    """
    page_h, page_w = gray.shape
    page_area = page_h * page_w
    count = 0
    for box in boxes:
        x0 = max(0, int(box.x * page_w))
        y0 = max(0, int(box.y * page_h))
        x1 = min(page_w, round(box.right * page_w))
        y1 = min(page_h, round(box.bottom * page_h))
        if x1 - x0 < 25 or y1 - y0 < 25:
            continue
        for separator in _candidates(gray, (x0, y0, x1, y1)):
            parts = _split(gray, (x0, y0, x1, y1), separator)
            if _acceptable((x0, y0, x1, y1), parts, page_area, page_w, page_h):
                count += 1
                break
    return count
