"""Automatic panel detection with the vendored official Kumiko (CPU CV only).

No model, YOLO, Magi, PyTorch, CUDA or network call is used. Kumiko is given
the reading direction; PanelForge then applies deterministic cleanup, review
policy and reading-order sorting.

Policy summary
--------------
* A page with zero or one detected panel is **not** treated as a successful
  multi-panel detection. It becomes a full-page page (no guided panels).
  If the page contains strong internal panel-border lines, it is marked for
  review as a possible missed split; otherwise it is recorded as a likely
  intentional full-page illustration.
* Tiny/sliver boxes are removed. Overlapping boxes are clipped apart. A page
  whose largest box dominates most of the page, whose panels overlap after
  cleanup, or whose panels cover too little of the content area falls back to a
  full-page page and is marked for review. A hole or gutter-spanning spread is
  kept but marked for review.
* Double-page spreads are split at the gutter for detection; panels are mapped
  back to full-spread coordinates and ordered page-by-page (right first for
  RTL, left first for LTR).
"""

from __future__ import annotations

import io
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from PIL import Image

from ..errors import PanelDataError
from ..imaging import PageImage
from ..models import PageInfo, Panel, PanelSet, PanelSource, Rect
from .base import DetectorResult
from .gutters import analyze, split_bridged_panels
from .ordering import sort_reading_order
from .refine import (
    merge_small_fragments,
    missing_split_count,
    page_gray,
    refine_boxes,
)

KUMIKO_VERSION = "njean42/kumiko@9d587ae + gutter-xycut-v2+refine"
FULL_PAGE_SINGLE = 0.50       # a lone panel covering at least this -> full page
MERGED_AREA = 0.65            # dominant box next to smaller boxes -> likely merged
MIN_AREA = 0.005
SLIVER_ASPECT = 10.0
OVERLAP_FRACTION = 0.05
HOLE_COVERAGE = 0.85
MIN_COVERAGE = 0.70
GUTTER_DARK = 90
GUTTER_LINE_RATIO = 0.45
GUTTER_LINES = 3
CONTEXT_MARGIN = 0.012  # page fraction of artwork kept around each panel


@dataclass
class _PageResult:
    rects: list[Rect]
    reasons: list[str] = field(default_factory=list)
    kind: str = "panels"
    method: str = "kumiko"
    raw_panels: int = 0
    seconds: float = 0.0
    gutters: tuple[int, int] = (0, 0)
    selected: str = "gutter"
    unresolved: int = 0
    candidate_counts: tuple[int, int] = (0, 0)
    refined_panels: int = 0


def kumiko_available() -> tuple[bool, str | None]:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401

        from .._vendor.kumiko import Kumiko  # noqa: F401
        return True, None
    except Exception as exc:  # pragma: no cover - environment dependent
        return False, str(exc)


def _run_kumiko(image_path: Path, rtl: bool) -> tuple[list[Rect], tuple[int, int]]:
    from .._vendor.kumiko import Kumiko

    detector = Kumiko(
        {
            "debug": False,
            "progress": False,
            "rtl": rtl,
            "min_panel_size_ratio": None,
            "panel_expansion": True,
        }
    )
    detector.parse_image(str(image_path))
    infos = detector.get_infos()
    if not infos:
        return [], (0, 0)
    info = infos[0]
    width, height = info["size"][0], info["size"][1]
    if width <= 0 or height <= 0:
        return [], (0, 0)
    rects: list[Rect] = []
    for raw in info.get("panels", []):
        x, y, w, h = (float(v) for v in raw)
        rects.append(
            Rect(
                max(0.0, min(1.0, x / width)),
                max(0.0, min(1.0, y / height)),
                max(0.0, min(1.0, w / width)),
                max(0.0, min(1.0, h / height)),
            ).clipped()
        )
    return [r for r in rects if r.w > 0 and r.h > 0], (width, height)


def _content_bbox(rects: list[Rect]) -> tuple[float, float, float, float]:
    return (
        min(r.x for r in rects),
        min(r.y for r in rects),
        max(r.right for r in rects),
        max(r.bottom for r in rects),
    )


def _coverage(rects: list[Rect]) -> float:
    if len(rects) < 2:
        return 1.0
    x0, y0, x1, y1 = _content_bbox(rects)
    width, height = x1 - x0, y1 - y0
    if width <= 0 or height <= 0:
        return 1.0
    n = 64
    grid = np.zeros((n, n), dtype=bool)
    for rect in rects:
        cx0 = max(0, int((rect.x - x0) / width * n))
        cx1 = min(n, round((rect.right - x0) / width * n))
        cy0 = max(0, int((rect.y - y0) / height * n))
        cy1 = min(n, round((rect.bottom - y0) / height * n))
        grid[cy0:cy1, cx0:cx1] = True
    return float(grid.mean())


def _anomalies(rects: list[Rect], page_aspect: float = 1.0) -> set[str]:
    flags: set[str] = set()
    for rect in rects:
        if rect.w <= 0 or rect.h <= 0:
            continue
        display_aspect = (rect.w / rect.h) * page_aspect
        if max(display_aspect, 1.0 / display_aspect) >= SLIVER_ASPECT:
            flags.add("sliver")
        if rect.area < MIN_AREA:
            flags.add("tiny")
    for i, a in enumerate(rects):
        for b in rects[i + 1 :]:
            ix = max(0.0, min(a.right, b.right) - max(a.x, b.x))
            iy = max(0.0, min(a.bottom, b.bottom) - max(a.y, b.y))
            if ix * iy > OVERLAP_FRACTION * min(a.area, b.area):
                flags.add("overlap")
    return flags


def _deoverlap(rects: list[Rect], tie_tolerance: float = 0.0) -> tuple[list[Rect], bool]:
    """Clip overlapping boxes apart at the overlap midpoint (Pannello policy)."""
    boxes = [[r.x, r.y, r.right, r.bottom] for r in rects]
    changed = False
    for _ in range(50):
        moved = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                ox = min(a[2], b[2]) - max(a[0], b[0])
                oy = min(a[3], b[3]) - max(a[1], b[1])
                if ox <= 1e-4 or oy <= 1e-4:
                    continue
                if ox <= oy + tie_tolerance:
                    mid = (max(a[0], b[0]) + min(a[2], b[2])) / 2
                    left, right = (a, b) if a[0] <= b[0] else (b, a)
                    left[2] = mid
                    right[0] = mid
                else:
                    mid = (max(a[1], b[1]) + min(a[3], b[3])) / 2
                    top, bottom = (a, b) if a[1] <= b[1] else (b, a)
                    top[3] = mid
                    bottom[1] = mid
                moved = changed = True
        if not moved:
            break
    out = [
        Rect(x0, y0, x1 - x0, y1 - y0).clipped()
        for x0, y0, x1, y1 in boxes
        if x1 - x0 > 1e-4 and y1 - y0 > 1e-4
    ]
    return out, changed


def _merge_narrow_strips(rects: list[Rect]) -> tuple[list[Rect], bool]:
    """Merge narrow vertical strips into a same-height horizontal neighbour.

    Recursive white gutters can split a wide panel along internal art white
    (page 11 of Daemons 0003.1 produced two 6%-wide strips). A real narrow
    strip is rare; merge it into the adjacent wider panel and flag the page for
    review rather than ship three tiny zoom regions.
    """
    panels = [Rect(r.x, r.y, r.w, r.h) for r in rects]
    changed_any = False
    for _ in range(20):
        changed = False
        for i, p in enumerate(panels):
            if p.w >= 0.10:
                continue
            candidates = []
            for j, q in enumerate(panels):
                if i == j or q.w < 0.10:
                    continue
                if abs(q.y - p.y) > 0.02 or abs(q.bottom - p.bottom) > 0.02:
                    continue
                if abs(q.right - p.x) < 0.01 or abs(p.right - q.x) < 0.01:
                    candidates.append((q.w, j))
            if not candidates:
                continue
            _, j = max(candidates)
            q = panels[j]
            panels[j] = Rect(
                min(p.x, q.x), min(p.y, q.y),
                max(p.right, q.right) - min(p.x, q.x),
                max(p.bottom, q.bottom) - min(p.y, q.y),
            ).clipped()
            panels.pop(i)
            changed = changed_any = True
            break
        if not changed:
            break
    return panels, changed_any


def _gutter_lines(image_bytes: bytes) -> tuple[int, int]:
    """Count long straight panel-border lines inside the page.

    Morphological opening with a long 1-D kernel keeps only solid runs; a plain
    full-page illustration contributes its outer box (two horizontal, two
    vertical lines), while a panel grid contributes at least three in one
    orientation. This is a review heuristic, not a detector.
    """
    try:
        import cv2

        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return (0, 0)
        h, w = img.shape
        scale = min(1.0, 1000.0 / max(h, w))
        if scale < 1.0:
            img = cv2.resize(img, (round(w * scale), round(h * scale)),
                             interpolation=cv2.INTER_AREA)
        h, w = img.shape
        mask = (img < 100).astype(np.uint8) * 255

        def count(mask_: np.ndarray, kernel: tuple[int, int], horizontal: bool) -> int:
            opened = cv2.morphologyEx(mask_, cv2.MORPH_OPEN,
                                      cv2.getStructuringElement(cv2.MORPH_RECT, kernel))
            n, _labels, stats, _cent = cv2.connectedComponentsWithStats(opened, 8)
            positions: list[float] = []
            for i in range(1, n):
                x, y, cw, ch, _area = stats[i]
                if horizontal:
                    if cw >= 0.20 * w and ch <= max(4, 0.03 * h):
                        pos = y + ch / 2
                        if 0.02 * h < pos < 0.98 * h:
                            positions.append(pos)
                else:
                    if ch >= 0.20 * h and cw <= max(4, 0.03 * w):
                        pos = x + cw / 2
                        if 0.02 * w < pos < 0.98 * w:
                            positions.append(pos)
            positions.sort()
            merged: list[float] = []
            for pos in positions:
                if not merged or pos - merged[-1] > 6:
                    merged.append(pos)
            return len(merged)

        hlines = count(mask, (max(8, int(0.20 * w)), 1), True)
        vlines = count(mask, (1, max(8, int(0.20 * h))), False)
        return (hlines, vlines)
    except Exception:
        return (0, 0)


def _ink_fraction(image_bytes: bytes) -> float:
    try:
        im = Image.open(io.BytesIO(image_bytes)).convert("L")
        im.thumbnail((400, 400))
        arr = np.asarray(im, dtype=np.uint8)
        return float(np.mean(arr < 240))
    except Exception:
        return 1.0


def _full_page_kind(image_bytes: bytes) -> tuple[str, tuple[int, int]]:
    hlines, vlines = _gutter_lines(image_bytes)
    if (
        (hlines >= 3 and vlines >= 2)
        or (vlines >= 3 and hlines >= 2)
        or hlines >= 3
        or vlines >= 3
    ):
        return "possible_missed_panels", (hlines, vlines)
    return "full_page", (hlines, vlines)


def _long_edge_support(gray: np.ndarray, rect: Rect, horizontal: bool) -> float:
    """Best dark-line coverage on the two long edges of a thin region."""
    h, w = gray.shape
    x0 = max(0, int(rect.x * w))
    y0 = max(0, int(rect.y * h))
    x1 = min(w, round(rect.right * w))
    y1 = min(h, round(rect.bottom * h))
    if x1 - x0 < 5 or y1 - y0 < 5:
        return 0.0
    band = max(2, int(0.006 * min(w, h)))
    crop = gray[y0:y1, x0:x1]
    dark = crop < 100
    if horizontal:
        return max(
            float(dark[:band, :].any(axis=0).mean()),
            float(dark[-band:, :].any(axis=0).mean()),
        )
    return max(
        float(dark[:, :band].any(axis=1).mean()),
        float(dark[:, -band:].any(axis=1).mean()),
    )


def _framed_blank_strip(gray: np.ndarray, rect: Rect) -> bool:
    """A wide/tall blank strip with a real frame is a narrative panel.

    Low ink is not evidence that a framed blank panel is invalid. Only accept
    a thin strip when it spans most of the page and has at least one strong
    long border; ordinary slivers and page-margin strips do not qualify.
    """
    if rect.w >= 0.60 and rect.h < 0.10:
        return _long_edge_support(gray, rect, horizontal=True) >= 0.60
    if rect.h >= 0.60 and rect.w < 0.10:
        return _long_edge_support(gray, rect, horizontal=False) >= 0.60
    return False


def _postprocess(
    rects: list[Rect],
    image_bytes: bytes,
    *,
    method: str,
    raw_panels: int,
    seconds: float,
    min_coverage: float = MIN_COVERAGE,
    deoverlap_tie: float = 0.0,
    preserve_framed_strips: bool = False,
) -> _PageResult:
    rects = [r.clipped() for r in rects if r.w > 0 and r.h > 0]
    if len(rects) <= 1:
        kind, gutters = _full_page_kind(image_bytes)
        reasons = [kind]
        if kind == "full_page" and _ink_fraction(image_bytes) < 0.30:
            # A single panel on a mostly blank page is more likely a missed
            # page/panel than an intentional full-page illustration.
            reasons.append("full_page_low_ink")
        return _PageResult([], reasons, kind, method, raw_panels, seconds, gutters)

    reasons: list[str] = []
    try:
        import io as _io

        from PIL import Image as _Image
        _w, _h = _Image.open(_io.BytesIO(image_bytes)).size
        page_aspect = _w / _h if _h else 1.0
    except Exception:
        page_aspect = 1.0
    anomalies = _anomalies(rects, page_aspect)
    if anomalies & {"tiny", "sliver"}:
        stripped: list[Rect] = []
        framed_gray = None
        if preserve_framed_strips and any(
            min(r.w, r.h) < 0.06 for r in rects
        ):
            try:
                from PIL import Image as _Image

                framed_gray = np.asarray(
                    _Image.open(io.BytesIO(image_bytes)).convert("L")
                )
            except Exception:
                framed_gray = None
        for r in rects:
            normal = (
                r.area >= MIN_AREA
                and max(r.w / r.h, r.h / r.w) < SLIVER_ASPECT
            )
            framed = (
                framed_gray is not None
                and r.area >= MIN_AREA
                and _framed_blank_strip(framed_gray, r)
            )
            if normal or framed:
                stripped.append(r)
        rects = stripped
        reasons.append("removed_anomaly")
        if len(rects) <= 1:
            kind, gutters = _full_page_kind(image_bytes)
            return _PageResult(
                [], reasons + [kind], kind, method, raw_panels, seconds, gutters
            )

    if _anomalies(rects, page_aspect) & {"overlap"}:
        rects, changed = _deoverlap(rects, tie_tolerance=deoverlap_tie)
        if changed:
            reasons.append("deoverlap")
        if _anomalies(rects, page_aspect) & {"overlap"} or len(rects) <= 1:
            return _PageResult([], reasons + ["overlap"], "overlap", method, raw_panels, seconds)

    rects, merged_narrow = _merge_narrow_strips(rects)
    if merged_narrow:
        reasons.append("merged_narrow")
    before_fragments = len(rects)
    rects = [
        r
        for r in rects
        if not (r.area < 0.009 and min(r.w, r.h) < 0.06)
    ]
    if len(rects) != before_fragments:
        reasons.append("removed_anomaly")

    if max(r.area for r in rects) > MERGED_AREA:
        return _PageResult([], reasons + ["merged"], "merged", method, raw_panels, seconds)

    coverage = _coverage(rects)
    if coverage < min_coverage:
        return _PageResult([], reasons + ["coverage"], "coverage", method, raw_panels, seconds)
    if coverage < HOLE_COVERAGE:
        reasons.append("hole")
    return _PageResult(rects, reasons, "panels", method, raw_panels, seconds)


def _viewport_for(source: Rect, margin: float = CONTEXT_MARGIN) -> Rect:
    """Expand a panel slightly so border-crossing dialogue stays visible.

    The tap region remains the detected ``source``; only the magnified view is
    enlarged. Neighbouring viewports may overlap, which is preferable to
    cutting a speech balloon in half or merging whole rows.
    """
    viewport = Rect(
        source.x - margin,
        source.y - margin,
        source.w + 2 * margin,
        source.h + 2 * margin,
    ).clipped()
    return viewport


def _transform_half(rects: list[Rect], offset: float, scale: float) -> list[Rect]:
    return [Rect(offset + r.x * scale, r.y, r.w * scale, r.h).clipped() for r in rects]


def _split_halves(page: PageImage, tmp: Path, index: int) -> tuple[Path, Path, int, int, int]:
    im = Image.open(io.BytesIO(page.data)).convert("RGB")
    width, height = im.size
    mid = width // 2
    left_path = tmp / f"page-{index:04d}-left.jpg"
    right_path = tmp / f"page-{index:04d}-right.jpg"
    im.crop((0, 0, mid, height)).save(left_path, "JPEG", quality=95)
    im.crop((mid, 0, width, height)).save(right_path, "JPEG", quality=95)
    return left_path, right_path, mid, width, height


BRIDGE_VIEWPORT = 0.18
BRIDGE_WHITE_MIN = 0.55
BRIDGE_WHITE_MAX = 0.97


def _expand_bridged_viewports(
    gray: np.ndarray, panels: list[Panel], page_width: int, page_height: int
) -> int:
    """Give both sides of an ink-crossed gutter enough context for dialogue."""
    expanded = 0
    page_h, page_w = gray.shape
    done: set[tuple[str, str]] = set()

    def expand(panel: Panel, side: str) -> bool:
        if (panel.id, side) in done:
            return False
        done.add((panel.id, side))
        viewport = panel.viewport or panel.source
        x0, y0, x1, y1 = viewport.x, viewport.y, viewport.right, viewport.bottom
        if side == "left":
            x0 = max(0.0, x0 - BRIDGE_VIEWPORT)
        elif side == "right":
            x1 = min(1.0, x1 + BRIDGE_VIEWPORT)
        elif side == "top":
            y0 = max(0.0, y0 - BRIDGE_VIEWPORT)
        else:
            y1 = min(1.0, y1 + BRIDGE_VIEWPORT)
        panel.viewport = Rect(x0, y0, x1 - x0, y1 - y0).clipped()
        panel.window = None
        panel.image = None
        panel.ensure_geometry(page_width, page_height)
        return True

    for i, first in enumerate(panels):
        for second in panels[i + 1 :]:
            a, b = first.source, second.source
            overlap_y = min(a.bottom, b.bottom) - max(a.y, b.y)
            if overlap_y >= 0.4 * min(a.h, b.h):
                if a.right <= b.x + 0.01 and b.x - a.right <= 0.05:
                    x0, x1 = a.right, b.x
                elif b.right <= a.x + 0.01 and a.x - b.right <= 0.05:
                    x0, x1 = b.right, a.x
                else:
                    continue
                ya, yb = int(max(a.y, b.y) * page_h), int(
                    min(a.bottom, b.bottom) * page_h
                )
                if yb - ya < 5:
                    continue
                xa = max(0, int((x0 - 0.005) * page_w))
                xb = min(page_w, int((x1 + 0.005) * page_w) + 1)
                if xb <= xa:
                    continue
                best_white = 0.0
                for x in range(xa, xb):
                    best_white = max(
                        best_white, float((gray[ya:yb, x] >= 242).mean())
                    )
                if BRIDGE_WHITE_MIN <= best_white <= BRIDGE_WHITE_MAX:
                    changed = expand(first, "right" if a.x < b.x else "left")
                    changed = expand(second, "left" if a.x < b.x else "right") or changed
                    if changed:
                        expanded += 1

    return expanded


class KumikoDetector:
    """Gutter/whitespace segmentation first, Kumiko for pages it cannot split.

    The gutter pass is recursive X-Y cut on page-background white. It is fast,
    deterministic and preserves actual rectangular panel boundaries. Kumiko is
    used only when the gutter pass finds fewer than two panels (borderless or
    irregular layouts). A text/credits page is read full-page.
    """

    name = "kumiko"

    def __init__(self, *, spread_mode: str = "split", margin: float = 0.03) -> None:
        if spread_mode not in {"split", "whole"}:
            raise PanelDataError("spread_mode must be 'split' or 'whole'")
        self.spread_mode = spread_mode
        self.margin = margin

    def detect(
        self,
        pages: list[PageImage],
        *,
        direction: str,
        metadata: dict[str, str],
        margin: float | None = None,
        **_,
    ) -> DetectorResult:
        if not pages or not isinstance(pages[0], PageImage):
            raise PanelDataError("KumikoDetector requires decoded PageImage objects")
        margin = self.margin if margin is None else margin
        with suppress(Exception):
            import cv2

            cv2.setNumThreads(1)  # predictable CPU use under container quotas
        rtl = direction == "rtl"
        review_reasons = {
            "possible_missed_panels",
            "full_page_low_ink",
            "spread_half_low_ink",
            "empty",
            "crash",
            "merged",
            "merged_narrow",
            "bridged_gutter",
            "overlap",
            "coverage",
            "hole",
            "removed_anomaly",
            "deoverlap",
            "possible_merged_panel",
            "candidate_disagreement",
            "spread_half_possible_missed",
            "spread_half_empty",
            "spread_half_crash",
            "spread_span_possible",
        }
        page_infos: list[PageInfo] = []
        stats: list[dict[str, Any]] = []
        warnings: list[str] = []
        started = time.time()
        with TemporaryDirectory(prefix="panelforge_kumiko_") as td:
            tmp = Path(td)
            for index, page in enumerate(pages):
                page_start = time.time()
                gray_for_page = page_gray(page.data)
                try:
                    if page.is_spread and self.spread_mode == "split":
                        result = self._detect_spread(page, tmp, index, rtl)
                    else:
                        result = self._detect_one_image(
                            page.data, page.width, page.height, tmp, f"page-{index:04d}", rtl
                        )
                except Exception as exc:
                    result = _PageResult(
                        [], [f"crash: {type(exc).__name__}"], "crash", "kumiko", 0,
                        time.time() - page_start,
                    )
                    warnings.append(f"page {index + 1}: detection failed: {exc}")

                rects = sort_reading_order(result.rects, direction)
                if result.kind == "panels" and len(rects) <= 1:
                    kind, gutters = _full_page_kind(page.data)
                    result = _PageResult([], result.reasons + [kind], kind,
                                         result.method, result.raw_panels, result.seconds, gutters)

                info = PageInfo(
                    index=index,
                    source_name=page.source_name,
                    width=page.width,
                    height=page.height,
                    reading_direction=direction,
                    is_spread=page.is_spread,
                )
                for ordinal, rect in enumerate(rects, start=1):
                    viewport = _viewport_for(rect)
                    panel = Panel(
                        id=f"k{index + 1:04d}-{ordinal:03d}",
                        ordinal=ordinal,
                        source=rect,
                        viewport=viewport if viewport != rect else None,
                        provenance=PanelSource(
                            detector="kumiko",
                            detector_version=KUMIKO_VERSION,
                            method=result.method,
                            confidence=None,
                            manual_override=False,
                        ),
                    )
                    panel.ensure_geometry(page.width, page.height, margin=margin)
                    info.panels.append(panel)
                bridged_viewports = _expand_bridged_viewports(
                    gray_for_page, info.panels, page.width, page.height
                )
                info.review_required = any(r in review_reasons for r in result.reasons)
                info.review_reasons = list(dict.fromkeys(result.reasons))
                page_infos.append(info)
                stats.append(
                    {
                        "page": index + 1,
                        "seconds": round(result.seconds, 3),
                        "raw_panels": result.raw_panels,
                        "final_panels": len(info.panels),
                        "kind": result.kind,
                        "review": info.review_required,
                        "reasons": info.review_reasons,
                        "gutters": list(result.gutters),
                        "spread": page.is_spread,
                        "method": result.method,
                        "selected": result.selected,
                        "refined_panels": result.refined_panels,
                        "candidate_counts": list(result.candidate_counts),
                        "unresolved": result.unresolved,
                        "bridged_viewports": bridged_viewports,
                    }
                )

        book = {
            "title": metadata.get("title", ""),
            "author": metadata.get("author", ""),
            "publisher": metadata.get("publisher", ""),
            "language": metadata.get("language", "en"),
            "reading_direction": direction,
        }
        panel_set = PanelSet(book=book, pages=page_infos, warnings=warnings)
        panel_set.validate(margin=margin)
        review_pages = [p.index + 1 for p in page_infos if p.review_required]
        return DetectorResult(
            panel_set=panel_set,
            warnings=warnings,
            pages_requiring_review=review_pages,
            stats={
                "detector": "kumiko+gutter",
                "detector_version": KUMIKO_VERSION,
                "seconds": round(time.time() - started, 3),
                "pages": stats,
                "review_pages": review_pages,
                "full_page_pages": [
                    s["page"] for s in stats if s["final_panels"] == 0
                ],
            },
        )

    def _detect_one_image(
        self,
        image_bytes: bytes,
        width: int,
        height: int,
        tmp: Path,
        tag: str,
        rtl: bool,
    ) -> _PageResult:
        started = time.time()
        gutter = analyze(image_bytes)
        if gutter.text_page:
            return _PageResult(
                [], ["text_page"], "text_page", "text", 0, time.time() - started,
                (0, 0),
            )
        gray = page_gray(image_bytes)

        kumiko_error: Exception | None = None
        path = tmp / f"{tag}.jpg"
        path.write_bytes(image_bytes)
        try:
            raw, _size = _run_kumiko(path, rtl)
        except Exception as exc:
            raw = []
            kumiko_error = exc

        gutter_result: _PageResult | None = None
        kumiko_result: _PageResult | None = None
        gutter_refined_count = 0
        kumiko_refined_count = 0

        if gutter.panels:
            refined, _blocked = refine_boxes(
                gray, list(gutter.panels), hints=raw
            )
            merged, _merged = merge_small_fragments(refined)
            gutter_refined_count = len(merged)
            gutter_result = _postprocess(
                merged,
                image_bytes,
                method="gutter+refine" if len(merged) != len(gutter.panels) else "gutter",
                raw_panels=len(gutter.panels),
                seconds=time.time() - started,
            )
        if raw:
            refined, _blocked = refine_boxes(
                gray, raw, hints=list(gutter.panels)
            )
            merged, _merged = merge_small_fragments(refined)
            kumiko_refined_count = len(merged)
            kumiko_result = _postprocess(
                merged,
                image_bytes,
                method="kumiko+refine" if len(merged) != len(raw) else "kumiko",
                raw_panels=len(raw),
                seconds=time.time() - started,
            )

        if gutter_result is None and kumiko_result is None:
            if gutter.panels:
                kind, gutters = _full_page_kind(image_bytes)
                return _PageResult(
                    [], [kind], kind, "gutter", len(gutter.panels),
                    time.time() - started, gutters,
                )
            bridged = split_bridged_panels(image_bytes)
            if len(bridged) >= 2:
                bres = _postprocess(
                    bridged,
                    image_bytes,
                    method="gutter-bridged",
                    raw_panels=len(bridged),
                    seconds=time.time() - started,
                )
                bres.reasons.append("bridged_gutter")
                return bres
            kind, gutters = _full_page_kind(image_bytes)
            reasons = ["crash"] if kumiko_error is not None and not gutter.panels else [kind]
            return _PageResult(
                [], reasons, "crash" if reasons == ["crash"] else kind,
                "kumiko", len(gutter.panels), time.time() - started, gutters,
            )

        gutter_panels = len(gutter_result.rects) if gutter_result else 0
        kumiko_panels = len(kumiko_result.rects) if kumiko_result else 0
        gutter_missing = (
            missing_split_count(gray, gutter_result.rects)
            if gutter_result is not None and gutter_result.kind == "panels"
            else 999
        )
        # The gutter pass remains the conservative primary detector. Kumiko's
        # refined boxes replace it when the gutter result still contains a
        # usable undetected split (its border statistics can fail on a region
        # whose outer frame is truncated by the page edge) and Kumiko found
        # more panels. A plain count difference with no gutter merge evidence
        # is not enough: Kumiko over-splits borderless Western splash pages.
        use_kumiko = (
            kumiko_result is not None
            and kumiko_result.kind == "panels"
            and (
                gutter_result is None
                or gutter_result.kind != "panels"
                or (gutter_missing > 0 and kumiko_panels > gutter_panels)
            )
        )
        if use_kumiko:
            best = kumiko_result
            source = "kumiko"
            raw_count = len(raw)
            refined_count = kumiko_refined_count
        elif gutter_result is not None:
            best = gutter_result
            source = "gutter"
            raw_count = len(gutter.panels)
            refined_count = gutter_refined_count
        else:
            best = kumiko_result  # type: ignore[assignment]
            source = "kumiko"
            raw_count = len(raw)
            refined_count = kumiko_refined_count

        best.selected = source
        best.refined_panels = refined_count
        best.candidate_counts = (gutter_panels, kumiko_panels)
        if best.kind != "panels" or not best.rects:
            kind, gutters = _full_page_kind(image_bytes)
            best = _PageResult(
                [], (best.reasons or [kind]), kind, best.method,
                raw_count, best.seconds, gutters, source, 0,
                (gutter_panels, kumiko_panels), refined_count,
            )
            return best

        # Review evidence: a separator the chosen set still failed to use.
        # Disagreement between candidate sets is recorded in the stats, but it
        # is only a review flag when a real, usable split was left unused.
        missing = missing_split_count(gray, best.rects)
        best.unresolved = missing
        if missing:
            best.reasons.append("possible_merged_panel")
        return best

    def _detect_spread(
        self, page: PageImage, tmp: Path, index: int, rtl: bool
    ) -> _PageResult:
        started = time.time()
        left_path, right_path, mid, width, _height = _split_halves(page, tmp, index)
        left_img = left_path.read_bytes()
        right_img = right_path.read_bytes()
        left = self._detect_one_image(left_img, mid, page.height, tmp, f"page-{index:04d}-left", rtl)
        right = self._detect_one_image(
            right_img, width - mid, page.height, tmp, f"page-{index:04d}-right", rtl
        )
        left_scale = mid / width
        right_scale = (width - mid) / width
        left_rects = _transform_half(
            sort_reading_order(left.rects, "rtl" if rtl else "ltr"), 0.0, left_scale
        )
        right_rects = _transform_half(
            sort_reading_order(right.rects, "rtl" if rtl else "ltr"),
            left_scale, right_scale,
        )
        reasons: list[str] = []
        for result in (left, right):
            if result.kind == "panels":
                continue
            if result.kind == "text_page":
                reasons.append("spread_half_text_page")
            elif result.kind == "full_page":
                reasons.append("spread_half_full_page")
                if "full_page_low_ink" in result.reasons:
                    reasons.append("spread_half_low_ink")
            elif result.kind == "possible_missed_panels":
                reasons.append("spread_half_possible_missed")
            elif result.kind in {"empty", "crash"}:
                reasons.append("spread_half_empty" if result.kind == "empty"
                               else "spread_half_crash")
            else:
                reasons.append("spread_half_full_page")
        elapsed = time.time() - started
        if not left_rects and not right_rects:
            if left.kind == "text_page" and right.kind == "text_page":
                kind = "text_page"
            elif "possible_missed" in " ".join(reasons):
                kind = "possible_missed_panels"
            elif "empty" in " ".join(reasons) or "crash" in " ".join(reasons):
                kind = "empty"
            else:
                kind = "full_page"
            return _PageResult(
                [], reasons + [kind], kind, "spread", left.raw_panels + right.raw_panels,
                elapsed, (0, 0),
            )
        ordered = (right_rects + left_rects) if rtl else (left_rects + right_rects)
        if any(
            a.right >= left_scale - 0.01
            and b.x <= left_scale + 0.01
            and min(a.bottom, b.bottom) - max(a.y, b.y) > 0.05
            for a in left_rects
            for b in right_rects
        ):
            reasons.append("spread_span_possible")
        return _PageResult(
            ordered, reasons, "panels", "gutter-spread" if "gutter" in {left.method, right.method}
            else "kumiko-spread",
            left.raw_panels + right.raw_panels, elapsed, (0, 0),
        )
