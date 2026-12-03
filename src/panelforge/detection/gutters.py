"""Conventional gutter-based page segmentation.

Comic and manga panels are normally separated by near-white gutters. A
recursive X-Y cut on those gutters recovers rectangular panels with their real
boundaries and handles rows/columns of unequal widths better than a global grid:
a gutter only splits a region when it spans that region.

This is deliberately conservative. If a page has no clear gutters (borderless
art, bleeding panels, irregular layouts), it returns fewer than two panels and
the caller falls back to Kumiko or to a full-page/review result. It never
invents quadrants.

A text/credits classifier runs first so a page dominated by small text is read
as a full page rather than sliced into text columns.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
from PIL import Image

from ..models import Rect

WHITE = 242
GUTTER_FRACTION = 0.92
GUTTER_THICK = 0.0035
MIN_LEAF_AREA = 0.01
MAX_ASPECT = 12.0
TEXT_WHITE_FRACTION = 0.40
TEXT_COMPONENTS = 800
VERY_WHITE_FRACTION = 0.85
VERY_WHITE_TEXT_COMPONENTS = 80
MAX_SCALE = 1000


@dataclass
class GutterResult:
    panels: list[Rect]
    text_page: bool
    white_fraction: float
    text_components: int
    gutters: int


def _gray(image_bytes: bytes) -> tuple[np.ndarray, float]:
    im = Image.open(io.BytesIO(image_bytes)).convert("L")
    width, height = im.size
    scale = min(1.0, MAX_SCALE / max(width, height))
    if scale < 1.0:
        im = im.resize((max(1, round(width * scale)), max(1, round(height * scale))),
                       Image.Resampling.BILINEAR)
    return np.asarray(im, dtype=np.uint8), scale


def _text_stats(gray: np.ndarray) -> tuple[float, int]:
    try:
        import cv2

        # Glyph-size thresholds below were tuned on a 1000-pixel page. Keep the
        # classifier scale-stable now that geometry is analysed at up to 2000.
        if max(gray.shape) > 1000:
            h, w = gray.shape
            scale = 1000.0 / max(h, w)
            gray = cv2.resize(
                gray,
                (max(1, round(w * scale)), max(1, round(h * scale))),
                interpolation=cv2.INTER_AREA,
            )
        white = float(np.mean(gray > 225))
        dark = (gray < 150).astype(np.uint8)
        n, _labels, stats, _cent = cv2.connectedComponentsWithStats(dark, 8)
        textlike = 0
        for i in range(1, n):
            _x, _y, cw, ch, area = stats[i]
            if area <= 0:
                continue
            # Glyph-sized components. Screentone dots are much smaller; large
            # line-art blobs are larger. This separates a credits page from a
            # manga page with heavy hatching (see docs/detection-quality.md).
            if 30 <= area <= 2000 and 5 <= ch <= 45 and 3 <= cw <= 60:
                textlike += 1
        return white, textlike
    except Exception:
        return 0.0, 0


def _background_mask(gray: np.ndarray) -> np.ndarray:
    try:
        import cv2

        count, labels, stats, _cent = cv2.connectedComponentsWithStats(
            (gray >= WHITE).astype(np.uint8), 8
        )
        hh, ww = gray.shape
        band_x, band_y = 0.03 * ww, 0.03 * hh
        labels_bg = set()
        for i in range(1, count):
            x, y, bw, bh, _area = stats[i]
            if (
                x <= band_x
                or y <= band_y
                or x + bw >= ww - band_x
                or y + bh >= hh - band_y
            ):
                labels_bg.add(i)
        return np.isin(labels, list(labels_bg))
    except Exception:
        return gray >= WHITE


def split_bridged_panels(image_bytes: bytes) -> list[Rect]:
    """Split a single leaf at a gutter crossed by a speech balloon.

    A balloon can bridge a real white gutter (Daemons 0003.2 page 15), making
    the normal 92% white test fail. Accept a gutter with >=80% background white
    when the non-white pixels form a compact bridge (<=20% of the span) and a
    dark panel border runs nearby. Returns the two panels or [].
    """
    try:
        gray, _scale = _gray(image_bytes)
        h, w = gray.shape
        nonwhite = gray < WHITE
        if not nonwhite.any():
            return []
        frame = max(1, int(0.015 * min(h, w)))
        search = nonwhite.copy()
        search[:frame, :] = False
        search[-frame:, :] = False
        search[:, :frame] = False
        search[:, -frame:] = False
        if not search.any():
            search = nonwhite
        ys, xs = np.where(search)
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        if x1 - x0 < 20 or y1 - y0 < 20:
            return []
        def gaps_for(horizontal: bool) -> list[tuple[int, int]]:
            found: list[tuple[int, int]] = []
            span = (x1 - x0) if horizontal else (y1 - y0)
            if span < 20:
                return found
            positions = range(y0 + 2, y1 - 2) if horizontal else range(x0 + 2, x1 - 2)
            run_start = None
            for pos in positions:
                line_white = (
                    gray[pos, x0:x1] >= WHITE
                    if horizontal
                    else gray[y0:y1, pos] >= WHITE
                )
                frac = float(np.mean(line_white))
                if frac < 0.80:
                    if run_start is not None:
                        found.append((run_start, pos)); run_start = None
                    continue
                # non-white contiguous runs (balloon bridge)
                ink = ~line_white
                runs, cur = [], 0
                for v in ink:
                    if v:
                        cur += 1
                    elif cur:
                        runs.append(cur); cur = 0
                if cur:
                    runs.append(cur)
                if runs and max(runs) > 0.20 * span:
                    if run_start is not None:
                        found.append((run_start, pos)); run_start = None
                    continue
                # require a dark border within a few rows of the gutter
                border = False
                for d in range(-6, 7):
                    q = pos + d
                    if horizontal and y0 <= q < y1:
                        dark = float(np.mean(gray[q, x0:x1] < 100))
                    elif not horizontal and x0 <= q < x1:
                        dark = float(np.mean(gray[y0:y1, q] < 100))
                    else:
                        continue
                    if dark >= 0.35:
                        border = True
                        break
                if not border:
                    if run_start is not None:
                        found.append((run_start, pos)); run_start = None
                    continue
                if run_start is None:
                    run_start = pos
            if run_start is not None:
                found.append((run_start, (y1 if horizontal else x1)))
            return found

        candidates: list[tuple[str, int, int, float, float]] = []
        for a, b in gaps_for(True):
            mid = (a + b) // 2
            top = (mid - y0) * (x1 - x0) / (w * h)
            bottom = (y1 - mid) * (x1 - x0) / (w * h)
            if top >= 0.03 and bottom >= 0.03:
                candidates.append(("h", a, b, top, bottom))
        for a, b in gaps_for(False):
            mid = (a + b) // 2
            left = (mid - x0) * (y1 - y0) / (w * h)
            right = (x1 - mid) * (y1 - y0) / (w * h)
            if left >= 0.03 and right >= 0.03:
                candidates.append(("v", a, b, left, right))
        if not candidates:
            return []
        orientation, a, b, _first, _second = max(
            candidates, key=lambda item: (min(item[3], item[4]), item[2] - item[1])
        )
        mid = (a + b) // 2
        if orientation == "h":
            rects = [Rect(x0 / w, y0 / h, (x1 - x0) / w, (mid - y0) / h).clipped(),
                     Rect(x0 / w, mid / h, (x1 - x0) / w, (y1 - mid) / h).clipped()]
        else:
            rects = [Rect(x0 / w, y0 / h, (mid - x0) / w, (y1 - y0) / h).clipped(),
                     Rect(mid / w, y0 / h, (x1 - mid) / w, (y1 - y0) / h).clipped()]
        return [r for r in rects if r.area >= MIN_LEAF_AREA]
    except Exception:
        return []


def analyze(image_bytes: bytes) -> GutterResult:
    gray, _scale = _gray(image_bytes)
    h, w = gray.shape
    white, small = _text_stats(gray)
    if (
        (white >= TEXT_WHITE_FRACTION and small >= TEXT_COMPONENTS)
        or (white >= VERY_WHITE_FRACTION and small >= VERY_WHITE_TEXT_COMPONENTS)
    ):
        return GutterResult([], True, white, small, 0)

    # Only white connected to the page margin counts as a gutter. White enclosed
    # by a panel border is panel interior, not a gutter.
    try:
        import cv2

        labels_count, labels, stats, _cent = cv2.connectedComponentsWithStats(
            (gray >= WHITE).astype(np.uint8), 8
        )
        hh, ww = gray.shape
        background_labels = set()
        band_x, band_y = 0.03 * ww, 0.03 * hh
        for i in range(1, labels_count):
            x, y, bw, bh, _area = stats[i]
            if (
                x <= band_x
                or y <= band_y
                or x + bw >= ww - band_x
                or y + bh >= hh - band_y
            ):
                background_labels.add(i)
        background = np.isin(labels, list(background_labels))
    except Exception:
        background = gray >= WHITE

    nonwhite = gray < WHITE
    if not nonwhite.any():
        return GutterResult([], False, white, small, 0)
    # Ignore a thin outer page frame when locating the content bounding box.
    frame = max(1, int(0.015 * min(h, w)))
    search = nonwhite.copy()
    search[:frame, :] = False
    search[-frame:, :] = False
    search[:, :frame] = False
    search[:, -frame:] = False
    if not search.any():
        search = nonwhite
    ys, xs = np.where(search)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    if x1 - x0 < 8 or y1 - y0 < 8:
        return GutterResult([], False, white, small, 0)

    gutters = 0

    def gutter_runs(region, horizontal: bool) -> list[tuple[int, int]]:
        rx0, ry0, rx1, ry1 = region
        runs: list[tuple[int, int]] = []
        start = None
        positions = range(ry0, ry1) if horizontal else range(rx0, rx1)
        for pos in positions:
            if horizontal:
                line_white = (gray[pos, rx0:rx1] >= WHITE) & background[pos, rx0:rx1]
            else:
                line_white = (gray[ry0:ry1, pos] >= WHITE) & background[ry0:ry1, pos]
            is_gutter = float(np.mean(line_white)) >= GUTTER_FRACTION
            if is_gutter and start is None:
                start = pos
            elif not is_gutter and start is not None:
                runs.append((start, pos))
                start = None
        if start is not None:
            runs.append((start, positions[-1] + 1))
        # ignore runs at the region edges (outer margins)
        edge = 1
        return [
            (a, b)
            for a, b in runs
            if a > (ry0 if horizontal else rx0) + edge
            and b < (ry1 if horizontal else rx1) - edge
            and b - a >= max(2, int(GUTTER_THICK * (h if horizontal else w)))
        ]

    panels: list[tuple[int, int, int, int]] = []

    def cut(region: tuple[int, int, int, int], depth: int = 0) -> None:
        nonlocal gutters
        if depth > 20:
            panels.append(region)
            return
        rx0, ry0, rx1, ry1 = region
        if rx1 - rx0 < 10 or ry1 - ry0 < 10:
            panels.append(region)
            return
        hr = gutter_runs(region, True)
        vr = gutter_runs(region, False)
        candidates: list[tuple[str, int, int, int]] = []
        for a, b in hr:
            candidates.append(("h", a, b, (b - a) * 2))
        for a, b in vr:
            candidates.append(("v", a, b, (b - a) * 2))
        if not candidates:
            panels.append(region)
            return
        orientation, a, b, _score = max(candidates, key=lambda item: item[3])
        gutters += 1
        mid = (a + b) // 2
        if orientation == "h":
            cut((rx0, ry0, rx1, mid), depth + 1)
            cut((rx0, mid, rx1, ry1), depth + 1)
        else:
            cut((rx0, ry0, mid, ry1), depth + 1)
            cut((mid, ry0, rx1, ry1), depth + 1)

    cut((x0, y0, x1, y1))
    rects: list[Rect] = []
    for lx0, ly0, lx1, ly1 in panels:
        region = gray[ly0:ly1, lx0:lx1]
        if region.size == 0:
            continue
        ink = float(np.mean(region < 240))
        if ink < 0.03:
            continue  # blank margin or sparse text strip, not a panel
        rect = Rect(
            lx0 / w,
            ly0 / h,
            (lx1 - lx0) / w,
            (ly1 - ly0) / h,
        ).clipped()
        if rect.area < MIN_LEAF_AREA:
            continue
        if rect.w <= 0 or rect.h <= 0:
            continue
        if max(rect.w / rect.h, rect.h / rect.w) > MAX_ASPECT:
            continue
        rects.append(rect)
    return GutterResult(rects, False, white, small, gutters)
