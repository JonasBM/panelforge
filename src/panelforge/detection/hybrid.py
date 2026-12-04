"""YOLO-primary detection with targeted conventional-CV refinement.

The specialist model supplies the panel proposals and text regions. The CV
pass is not unioned blindly: it is only allowed to add a panel when it is a
plausible, inked rectangle adjacent to (or an inset of) an existing model
panel, or to recover a page on which the model produced nothing. Every added,
removed or suppressed proposal is retained in the page diagnostics.
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable
from typing import Any

import numpy as np
from PIL import Image

from ..errors import PanelDataError
from ..imaging import PageImage
from ..models import PageInfo, Panel, PanelSet, PanelSource, Rect
from .base import DetectorResult
from .gutters import analyze
from .inference import (
    BackendChoice,
    ModelSpec,
    choose_backend,
    decode_proposals,
    load_model,
    preprocess,
)
from .kumiko import _deoverlap, _framed_blank_strip, _postprocess
from .ordering import sort_reading_order
from .refine import merge_small_fragments, page_gray, refine_boxes
from .review import classify_review
from .viewport import _balloon_box, viewports_for_panels

HYBRID_VERSION = "panelforge-hybrid-v3-recovery"
MIN_CV_AREA = 0.003
MAX_CV_AREA = 0.20
SPLIT_TOLERANCE = 0.02
MIN_CV_SIDE = 0.025
MAX_CV_ASPECT = 8.0
MIN_INK = 0.008
ADD_LOW_CONFIDENCE = 0.15


def _iou(a: Rect, b: Rect) -> float:
    ix0 = max(a.x, b.x)
    iy0 = max(a.y, b.y)
    ix1 = min(a.right, b.right)
    iy1 = min(a.bottom, b.bottom)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    union = a.area + b.area - inter
    return inter / union if union > 0 else 0.0


def _ink(gray: np.ndarray, rect: Rect) -> float:
    h, w = gray.shape
    x0 = max(0, int(rect.x * w))
    y0 = max(0, int(rect.y * h))
    x1 = min(w, round(rect.right * w))
    y1 = min(h, round(rect.bottom * h))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return float(np.mean(gray[y0:y1, x0:x1] < 240))


def _white_fraction(gray: np.ndarray, rect: Rect) -> float:
    h, w = gray.shape
    x0 = max(0, int(rect.x * w))
    y0 = max(0, int(rect.y * h))
    x1 = min(w, round(rect.right * w))
    y1 = min(h, round(rect.bottom * h))
    if x1 <= x0 or y1 <= y0:
        return 1.0
    return float(np.mean(gray[y0:y1, x0:x1] >= 242))


def _text_overlap(rect: Rect, text_boxes: list[dict[str, Any]]) -> float:
    area = max(rect.area, 1e-9)
    best = 0.0
    for text in text_boxes:
        box = Rect(text["x"], text["y"], text["w"], text["h"]).clipped()
        ix0, iy0 = max(rect.x, box.x), max(rect.y, box.y)
        ix1, iy1 = min(rect.right, box.right), min(rect.bottom, box.bottom)
        if ix1 > ix0 and iy1 > iy0:
            best = max(best, (ix1 - ix0) * (iy1 - iy0) / area)
    return best


def _adjacent(a: Rect, b: Rect) -> bool:
    gap_x = max(b.x - a.right, a.x - b.right)
    gap_y = max(b.y - a.bottom, a.y - b.bottom)
    overlap_x = min(a.right, b.right) - max(a.x, b.x)
    overlap_y = min(a.bottom, b.bottom) - max(a.y, b.y)
    return (
        (abs(gap_x) <= 0.02 and overlap_y >= 0.25 * min(a.h, b.h))
        or (abs(gap_y) <= 0.02 and overlap_x >= 0.25 * min(a.w, b.w))
    )


def _light_boundary(
    gray: np.ndarray, *, vertical: bool, coordinate: float,
    span0: float, span1: float,
) -> float:
    """Best white-gutter fraction in a narrow band around a proposed edge.

    A genuine panel boundary has a light gutter (or a white gutter next to a
    frame line) spanning the shared edge. Internal art lines, hatching and
    text-only proposals do not. This is the independent evidence required
    before a CV proposal may split a model panel.
    """
    h, w = gray.shape
    if span1 <= span0:
        return 0.0
    best = 0.0
    for step in range(-3, 4):
        offset = step * 0.008
        if vertical:
            x0 = max(0, int((coordinate + offset - 0.004) * w))
            x1 = min(w, int((coordinate + offset + 0.004) * w))
            y0 = max(0, int(span0 * h))
            y1 = min(h, int(span1 * h))
            band = gray[y0:y1, x0:x1]
        else:
            y0 = max(0, int((coordinate + offset - 0.004) * h))
            y1 = min(h, int((coordinate + offset + 0.004) * h))
            x0 = max(0, int(span0 * w))
            x1 = min(w, int(span1 * w))
            band = gray[y0:y1, x0:x1]
        if band.size:
            best = max(best, float((band >= 242).mean()))
    return best


def _split_edge(
    rect: Rect, parent: Rect,
) -> tuple[bool, float, float, float] | None:
    """Return (vertical, coordinate, span0, span1) for a candidate split."""
    vertical = rect.h >= 0.60 * parent.h and rect.w < 0.80 * parent.w
    horizontal = rect.w >= 0.60 * parent.w and rect.h < 0.80 * parent.h
    if vertical:
        if rect.x > parent.x + 0.01:
            coord = rect.x
        elif rect.right < parent.right - 0.01:
            coord = rect.right
        else:
            return None
        return True, coord, max(rect.y, parent.y), min(rect.bottom, parent.bottom)
    if horizontal:
        if rect.y > parent.y + 0.01:
            coord = rect.y
        elif rect.bottom < parent.bottom - 0.01:
            coord = rect.bottom
        else:
            return None
        return False, coord, max(rect.x, parent.x), min(rect.right, parent.right)
    return None


def _border_support(gray: np.ndarray, rect: Rect) -> tuple[float, float]:
    h, w = gray.shape
    x0 = max(0, int(rect.x * w))
    y0 = max(0, int(rect.y * h))
    x1 = min(w, round(rect.right * w))
    y1 = min(h, round(rect.bottom * h))
    if x1 - x0 < 5 or y1 - y0 < 5:
        return 0.0, 0.0
    band = max(2, int(0.012 * min(w, h)))
    crop = gray[y0:y1, x0:x1]
    dark = crop < 100
    sides = [
        float(dark[:, :band].any(axis=1).mean()),
        float(dark[:, -band:].any(axis=1).mean()),
        float(dark[:band, :].any(axis=0).mean()),
        float(dark[-band:, :].any(axis=0).mean()),
    ]
    return sum(sides), max(sides)


def _balloon_coverage(
    rect: Rect, text_boxes: list[dict[str, Any]], gray: np.ndarray
) -> float:
    """Fraction of a candidate covered by text balloons/captions.

    A CV or low-confidence candidate that is almost entirely a white balloon
    is a false panel: the artwork panel around it was already detected.
    """
    total = 0.0
    for text in text_boxes:
        box = Rect(text["x"], text["y"], text["w"], text["h"]).clipped()
        ix0, iy0 = max(rect.x, box.x), max(rect.y, box.y)
        ix1, iy1 = min(rect.right, box.right), min(rect.bottom, box.bottom)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if (ix1 - ix0) * (iy1 - iy0) / max(box.area, 1e-9) < 0.15:
            continue
        balloon = _balloon_box(box, gray)
        bx0, by0 = max(rect.x, balloon.x), max(rect.y, balloon.y)
        bx1, by1 = min(rect.right, balloon.right), min(rect.bottom, balloon.bottom)
        if bx1 > bx0 and by1 > by0:
            total += (bx1 - bx0) * (by1 - by0)
    return min(total / max(rect.area, 1e-9), 1.0)


def _overlap_ratio(rect: Rect, other: Rect) -> float:
    ix0, iy0 = max(rect.x, other.x), max(rect.y, other.y)
    ix1, iy1 = min(rect.right, other.right), min(rect.bottom, other.bottom)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0) / max(rect.area, 1e-9)


def _split_parent_for_addition(
    parent: Rect, rect: Rect, gray: np.ndarray, *, require_boundary: bool = True
) -> tuple[Rect, list[Rect]] | None:
    """Replace a parent panel with a new candidate and non-overlapping pieces.

    Partial overlaps between a model panel and a narrow CV/low-confidence
    candidate are almost always a boundary mismatch, not two independent
    overlapping activations. Split the parent at the candidate edge instead.
    """
    pieces: list[Rect] = []
    adjusted = rect
    if (
        rect.h >= 0.80 * parent.h
        and rect.y <= parent.y + 0.02
        and rect.bottom >= parent.bottom - 0.02
        and rect.x >= parent.x + 0.005
    ):
        if require_boundary and _light_boundary(
            gray, vertical=True, coordinate=rect.x,
            span0=max(rect.y, parent.y), span1=min(rect.bottom, parent.bottom),
        ) < 0.75:
            return None
        pieces.append(Rect(parent.x, parent.y, rect.x - parent.x, parent.h))
        if rect.right < parent.right - 0.005:
            pieces.append(
                Rect(rect.right, parent.y, parent.right - rect.right, parent.h)
            )
    elif (
        rect.w >= 0.80 * parent.w
        and rect.x <= parent.x + 0.02
        and rect.right >= parent.right - 0.02
        and rect.y >= parent.y + 0.005
    ):
        if require_boundary and _light_boundary(
            gray, vertical=False, coordinate=rect.y,
            span0=max(rect.x, parent.x), span1=min(rect.right, parent.right),
        ) < 0.75:
            return None
        # Snap a nearly full-width strip to the parent's width. Its short edge
        # is often just inside the page border, which would otherwise leave an
        # artificial vertical sliver.
        adjusted = Rect(parent.x, rect.y, parent.w, rect.h)
        if rect.y > parent.y + 0.005:
            pieces.append(Rect(parent.x, parent.y, parent.w, rect.y - parent.y))
        if rect.bottom < parent.bottom - 0.005:
            pieces.append(
                Rect(parent.x, rect.bottom, parent.w, parent.bottom - rect.bottom)
            )
    else:
        if require_boundary and (
            rect.x <= parent.x + 0.005
            or rect.y <= parent.y + 0.005
            or rect.right >= parent.right - 0.005
            or rect.bottom >= parent.bottom - 0.005
        ):
            # A candidate that spills outside the parent is a boundary
            # mismatch, not a true inset. Do not recarve the parent for it.
            return None
        if require_boundary and _light_boundary(
            gray, vertical=False, coordinate=rect.y,
            span0=max(rect.x, parent.x), span1=min(rect.right, parent.right),
        ) < 0.75 and _light_boundary(
            gray, vertical=True, coordinate=rect.x,
            span0=max(rect.y, parent.y), span1=min(rect.bottom, parent.bottom),
        ) < 0.75:
            return None
        if rect.y > parent.y + 0.005:
            pieces.append(Rect(parent.x, parent.y, parent.w, rect.y - parent.y))
        if rect.bottom < parent.bottom - 0.005:
            pieces.append(
                Rect(parent.x, rect.bottom, parent.w, parent.bottom - rect.bottom)
            )
        if rect.x > parent.x + 0.005:
            pieces.append(
                Rect(parent.x, rect.y, rect.x - parent.x, rect.h)
            )
        if rect.right < parent.right - 0.005:
            pieces.append(
                Rect(rect.right, rect.y, parent.right - rect.right, rect.h)
            )
    kept = [
        piece.clipped()
        for piece in pieces
        if (
            piece.area >= 0.012
            and min(piece.w, piece.h) >= MIN_CV_SIDE
            and _ink(gray, piece) >= MIN_INK
        )
    ]
    if not kept:
        return None
    return adjusted.clipped(), kept


def _drop_unsupported_thin(
    panels: list[Rect], gray: np.ndarray, text_boxes: list[dict[str, Any]]
) -> tuple[list[Rect], list[dict[str, Any]]]:
    kept: list[Rect] = []
    decisions: list[dict[str, Any]] = []
    for rect in panels:
        if min(rect.w, rect.h) >= 0.05 or _framed_blank_strip(gray, rect):
            kept.append(rect)
            continue
        centre = rect.y + rect.h / 2
        text_supported = _text_overlap(rect, text_boxes) >= 0.02
        if text_supported and 0.06 <= centre <= 0.94:
            kept.append(rect)
            continue
        decisions.append(
            {"action": "remove_unsupported_thin", "rect": rect.to_dict()}
        )
    return kept, decisions


def _merge_unsupported_stacked(
    panels: list[Rect], gray: np.ndarray
) -> tuple[list[Rect], list[dict[str, Any]]]:
    """Merge full-width stacked fragments with no light boundary between them.

    This is deliberately narrow: both pieces must be full-width, share the same
    horizontal extent, and be separated only by internal artwork. A real panel
    boundary has a light gutter; pages with gutters are left untouched.
    """
    panels = [Rect(p.x, p.y, p.w, p.h) for p in panels]
    merges: list[dict[str, Any]] = []
    changed = True
    while changed:
        changed = False
        panels.sort(key=lambda p: (p.y, p.x))
        for i, first in enumerate(panels):
            if first.w < 0.60:
                continue
            for j, second in enumerate(panels):
                if i == j or second.w < 0.60:
                    continue
                if abs(second.x - first.x) > 0.03 or abs(second.w - first.w) > 0.03:
                    continue
                gap = second.y - first.bottom
                if gap < -0.004 or gap > 0.01:
                    continue
                boundary = max(first.bottom, second.y)
                white = _light_boundary(
                    gray, vertical=False, coordinate=boundary,
                    span0=max(first.x, second.x),
                    span1=min(first.right, second.right),
                )
                if white >= 0.45:
                    continue
                union = Rect(
                    min(first.x, second.x), min(first.y, second.y),
                    max(first.right, second.right) - min(first.x, second.x),
                    max(first.bottom, second.bottom) - min(first.y, second.y),
                ).clipped()
                if min(union.w, union.h) < 0.05:
                    continue
                merges.append(
                    {
                        "action": "merge_unsupported_division",
                        "rect": union.to_dict(),
                        "from": [first.to_dict(), second.to_dict()],
                        "boundary_white": round(white, 2),
                    }
                )
                panels = [p for k, p in enumerate(panels) if k not in {i, j}]
                panels.append(union)
                changed = True
                break
            if changed:
                break
    return panels, merges


def _merge_narrow_model_fragments(
    panels: list[Rect], text_boxes: list[dict[str, Any]]
) -> tuple[list[Rect], list[dict[str, Any]]]:
    """Merge a run of same-height model fragments split at internal art lines."""
    panels = [Rect(p.x, p.y, p.w, p.h) for p in panels]
    merges: list[dict[str, Any]] = []
    changed = True
    while changed:
        changed = False
        panels.sort(key=lambda p: (round(p.y, 4), p.x, p.w))
        for i, first in enumerate(panels):
            if first.w >= 0.09 or _text_overlap(first, text_boxes) >= 0.02:
                continue
            group = [i]
            union = first
            for j, candidate in enumerate(panels):
                if j == i:
                    continue
                if abs(candidate.y - first.y) > 0.02 or abs(candidate.bottom - first.bottom) > 0.02:
                    continue
                if candidate.right <= union.x or candidate.x >= union.right:
                    gap = max(candidate.x - union.right, union.x - candidate.right)
                    if gap > 0.02:
                        continue
                if candidate.w < 0.09 and _text_overlap(candidate, text_boxes) >= 0.02:
                    continue
                group.append(j)
                union = Rect(
                    min(union.x, candidate.x),
                    min(union.y, candidate.y),
                    max(union.right, candidate.right) - min(union.x, candidate.x),
                    max(union.bottom, candidate.bottom) - min(union.y, candidate.y),
                )
            if len(group) < 2 or union.w > 0.65:
                continue
            if any(_text_overlap(panels[index], text_boxes) >= 0.02 for index in group):
                continue
            merged = union
            merges.append(
                {
                    "action": "merge_false_split",
                    "rect": merged.to_dict(),
                    "from": [panels[index].to_dict() for index in group],
                }
            )
            panels = [panel for index, panel in enumerate(panels) if index not in group]
            panels.append(merged)
            changed = True
            break
    return panels, merges


def _split_contained_cv(
    panels: list[Rect],
    cv_proposals: list[Rect],
    gray: np.ndarray,
    text_boxes: list[dict[str, Any]],
) -> tuple[list[Rect], list[dict[str, Any]]]:
    """Split a model panel around a well-supported CV inset/narrow panel."""
    results: list[Rect] = []
    decisions: list[dict[str, Any]] = []
    for parent in panels:
        candidate = None
        for rect in cv_proposals:
            if (
                not _plausible(rect)
                or min(rect.w, rect.h) < 0.08
                or rect.area < 0.02
                or rect.area > 0.60 * parent.area
                or rect.x < parent.x - SPLIT_TOLERANCE
                or rect.y < parent.y - SPLIT_TOLERANCE
                or rect.right > parent.right + SPLIT_TOLERANCE
                or rect.bottom > parent.bottom + SPLIT_TOLERANCE
            ):
                continue
            ix0, iy0 = max(rect.x, parent.x), max(rect.y, parent.y)
            ix1, iy1 = min(rect.right, parent.right), min(rect.bottom, parent.bottom)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            overlap = (ix1 - ix0) * (iy1 - iy0)
            if overlap / rect.area < 0.80:
                continue
            edge = _split_edge(rect, parent)
            if edge is None:
                continue
            vertical, coordinate, span0, span1 = edge
            if _light_boundary(
                gray, vertical=vertical, coordinate=coordinate,
                span0=span0, span1=span1,
            ) < 0.75:
                continue
            # Protect large continuous regions from being recarved at an
            # internal white line. Targeted splits only; a genuine missing
            # panel is a narrow/inset region, not a large half-page slice.
            if (
                rect.area > 0.45 * parent.area
                or min(rect.w, rect.h) > 0.25
                or max(rect.w, rect.h) > 0.40
            ):
                continue
            if (
                rect.area > 0.35 * parent.area
                and _text_overlap(rect, text_boxes) < 0.02
            ):
                continue
            if _balloon_coverage(rect, text_boxes, gray) >= 0.45:
                continue
            if _white_fraction(gray, rect) >= 0.85 and _ink(gray, rect) < 0.15:
                continue
            if candidate is None or rect.area > candidate.area:
                candidate = rect
        if candidate is None:
            results.append(parent)
            continue
        rect = candidate.clipped()
        vertical = (
            rect.h >= 0.60 * parent.h
            and rect.w < 0.80 * parent.w
        )
        horizontal = (
            rect.w >= 0.60 * parent.w
            and rect.h < 0.80 * parent.h
        )
        pieces: list[Rect] = []
        if vertical:
            pieces = [
                Rect(parent.x, parent.y, rect.x - parent.x, parent.h),
                rect,
                Rect(rect.right, parent.y, parent.right - rect.right, parent.h),
            ]
        elif horizontal:
            pieces = [
                Rect(parent.x, parent.y, parent.w, rect.y - parent.y),
                rect,
                Rect(parent.x, rect.bottom, parent.w, parent.bottom - rect.bottom),
            ]
        pieces = [piece.clipped() for piece in pieces if piece.area >= 0.012]
        if len(pieces) < 2:
            results.append(parent)
            continue
        results.extend(pieces)
        decisions.append(
            {
                "action": "split_contained_cv",
                "from": parent.to_dict(),
                "candidate": rect.to_dict(),
                "pieces": [piece.to_dict() for piece in pieces],
            }
        )
    return results, decisions


def _plausible(rect: Rect) -> bool:
    return (
        MIN_CV_AREA <= rect.area <= MAX_CV_AREA
        and min(rect.w, rect.h) >= MIN_CV_SIDE
        and max(rect.w / max(rect.h, 1e-9), rect.h / max(rect.w, 1e-9))
        <= MAX_CV_ASPECT
    )


def _score_for(rect: Rect, records: list[dict[str, Any]]) -> float | None:
    best = None
    best_iou = 0.0
    for record in records:
        candidate = Rect(
            record["x"], record["y"], record["w"], record["h"]
        ).clipped()
        value = _iou(rect, candidate)
        if value > best_iou:
            best_iou = value
            best = float(record.get("confidence", 0.0))
    return best if best_iou >= 0.5 else None


class HybridDetector:
    name = "hybrid"
    version = HYBRID_VERSION

    def __init__(
        self,
        *,
        model_dir: str | None = None,
        backend: str = "onnx-cpu",
        device_index: int | None = None,
        allow_software_vulkan: bool = False,
        fallback_cpu: bool = True,
        threads: int = 1,
        confidence: float | None = None,
        iou: float | None = None,
    ) -> None:
        self.spec: ModelSpec = load_model(model_dir)
        self.confidence = self.spec.confidence if confidence is None else confidence
        self.iou = self.spec.iou if iou is None else iou
        self.allow_software_vulkan = allow_software_vulkan
        self.choice: BackendChoice = choose_backend(
            self.spec,
            backend,
            device_index=device_index,
            allow_software_vulkan=allow_software_vulkan,
            fallback_cpu=fallback_cpu,
            threads=threads,
        )

    def _metadata(self) -> dict[str, Any]:
        return self.spec.metadata(
            backend=self.choice.resolved,
            device=self.choice.device,
            settings={
                "requested_backend": self.choice.requested,
                "decoded_backend": self.choice.resolved,
                "allow_software_vulkan": self.allow_software_vulkan,
                "fallback_reason": self.choice.fallback_reason,
                "confidence": self.confidence,
                "iou": self.iou,
                "input_size": self.spec.input_size,
                "letterbox_fill": 114,
                "panel_class": self.spec.panel_class,
                "preprocess": "RGB, letterbox, /255",
                "box_quantization": None,
                "text_confidence": 0.15,
                "hybrid": self.version,
                "viewport": "content-aware text union, 1.2% context, 0.4% pad",
            },
        )

    def detect(
        self,
        pages: list[PageImage],
        *,
        direction: str,
        metadata: dict[str, str],
        margin: float = 0.03,
        progress: Callable[[int, int, str], None] | None = None,
        **_,
    ) -> DetectorResult:
        if not pages or not isinstance(pages[0], PageImage):
            raise PanelDataError("HybridDetector requires decoded PageImage objects")
        page_infos: list[PageInfo] = []
        stats_pages: list[dict[str, Any]] = []
        warnings: list[str] = []
        started = time.time()

        for index, page in enumerate(pages):
            page_start = time.time()
            reasons: list[str] = []
            diagnostics: dict[str, Any] = {}
            model_rects: list[Rect] = []
            text_boxes: list[dict[str, Any]] = []
            raw_proposals: list[dict[str, Any]] = []
            try:
                if analyze(page.data).text_page:
                    reasons.append("text_page")
                    model_rects = []
                else:
                    image = Image.open(io.BytesIO(page.data)).convert("RGB")
                    pre = preprocess(image, self.spec.input_size)
                    decoded = decode_proposals(
                        self.choice.backend.infer(pre),
                        self.spec,
                        pre,
                        confidence=self.confidence,
                        iou=self.iou,
                    )
                    text_boxes = decoded["text_boxes"]
                    raw_proposals = decoded["raw_proposals"]
                    proposals = [
                        Rect(d["x"], d["y"], d["w"], d["h"]).clipped()
                        for d in decoded["panels"]
                        if d["w"] > 0 and d["h"] > 0
                    ]
                    result = _postprocess(
                        proposals,
                        page.data,
                        method=self.choice.resolved,
                        raw_panels=len(proposals),
                        seconds=time.time() - page_start,
                        min_coverage=0.50,
                        preserve_framed_strips=True,
                    )
                    model_rects = list(result.rects)
                    reasons.extend(result.reasons)
                    if result.kind == "possible_missed_panels":
                        reasons.append("possible_missed_panels")
                    elif result.kind in {"overlap", "merged", "coverage"}:
                        reasons.append("model_no_panels")
                    diagnostics.update(
                        {
                            "model_raw_proposals": raw_proposals,
                            "model_text_boxes": text_boxes,
                            "model_nms_suppressed": decoded["nms_suppressed"],
                            "model_dedupe_suppressed": decoded["dedupe_suppressed"],
                            "model_final": [r.to_dict() for r in model_rects],
                            "model_postprocess": {
                                "kind": result.kind,
                                "reasons": list(result.reasons),
                            },
                        }
                    )
            except Exception as exc:
                warnings.append(f"page {index + 1}: hybrid model inference failed: {exc}")
                reasons = ["model_error"]
                model_rects = []

            selected = list(model_rects)
            gray = page_gray(page.data)
            decisions: list[dict[str, Any]] = []
            # Remove model regions that contain no meaningful ink and no text.
            kept_model: list[Rect] = []
            for rect in selected:
                ink = _ink(gray, rect)
                text_ratio = _text_overlap(rect, text_boxes)
                if ink < MIN_INK and text_ratio < 0.02:
                    reasons.append("hybrid_removed_empty")
                    decisions.append(
                        {"action": "remove_empty", "rect": rect.to_dict(), "ink": ink}
                    )
                elif (
                    min(rect.w, rect.h) < MIN_CV_SIDE
                    and text_ratio < 0.02
                    and not _framed_blank_strip(gray, rect)
                ):
                    reasons.append("hybrid_removed_sliver")
                    decisions.append(
                        {"action": "remove_sliver", "rect": rect.to_dict()}
                    )
                else:
                    kept_model.append(rect)
            selected = kept_model

            selected, merge_decisions = _merge_narrow_model_fragments(
                selected, text_boxes
            )
            if merge_decisions:
                reasons.append("hybrid_merged_false_split")
                decisions.extend(merge_decisions)

            # CV proposals only supplement; they never replace the model set.
            gutter = analyze(page.data)
            cv_proposals: list[Rect] = []
            if gutter.panels and not gutter.text_page:
                refined, _blocked = refine_boxes(
                    gray, list(gutter.panels), hints=model_rects
                )
                merged, _ = merge_small_fragments(refined)
                cv_proposals = merged
            # A model can split one panel at internal vertical lines. When a
            # plausible CV panel contains two or more model fragments, at least
            # one of which is a narrow/small fragment with no text, use the CV
            # panel as the merged candidate. This is deliberately narrower than
            # a general model/CV union.
            for cv_rect in cv_proposals:
                if not _plausible(cv_rect):
                    continue
                inside = [
                    panel for panel in selected
                    if _iou(cv_rect, panel) >= 0.35
                    or (
                        cv_rect.x <= panel.x
                        and cv_rect.y <= panel.y
                        and cv_rect.right >= panel.right
                        and cv_rect.bottom >= panel.bottom
                    )
                ]
                if len(inside) < 2:
                    continue
                if not any(
                    (min(panel.w, panel.h) < 0.09 or panel.area < 0.035)
                    and _text_overlap(panel, text_boxes) < 0.02
                    for panel in inside
                ):
                    continue
                union_x0 = min(panel.x for panel in inside)
                union_y0 = min(panel.y for panel in inside)
                union_x1 = max(panel.right for panel in inside)
                union_y1 = max(panel.bottom for panel in inside)
                union_area = (union_x1 - union_x0) * (union_y1 - union_y0)
                if not (0.75 * union_area <= cv_rect.area <= 1.35 * union_area):
                    continue
                border_sum, border_max = _border_support(gray, cv_rect)
                if border_sum < 1.15 or border_max < 0.45:
                    continue
                selected = [panel for panel in selected if panel not in inside]
                selected.append(cv_rect)
                reasons.append("hybrid_merged_false_split")
                decisions.append(
                    {
                        "action": "merge_false_split",
                        "rect": cv_rect.to_dict(),
                        "from": [panel.to_dict() for panel in inside],
                        "border_sum": round(border_sum, 2),
                    }
                )
            selected, split_decisions = _split_contained_cv(
                selected, cv_proposals, gray, text_boxes
            )
            if split_decisions:
                reasons.append("hybrid_split_missing_panel")
                decisions.extend(split_decisions)
            for rect in cv_proposals:
                if not _plausible(rect):
                    continue
                if any(_iou(rect, existing) >= 0.30 for existing in selected):
                    continue
                contained = False
                for existing in selected:
                    ix0, iy0 = max(rect.x, existing.x), max(rect.y, existing.y)
                    ix1, iy1 = min(rect.right, existing.right), min(rect.bottom, existing.bottom)
                    if ix1 > ix0 and iy1 > iy0:
                        overlap = (ix1 - ix0) * (iy1 - iy0)
                        if overlap / max(rect.area, 1e-9) > 0.80:
                            contained = True
                            break
                if contained:
                    decisions.append(
                        {"action": "reject_cv_contained", "rect": rect.to_dict()}
                    )
                    continue
                ink = _ink(gray, rect)
                if ink < MIN_INK:
                    continue
                white = _white_fraction(gray, rect)
                if white >= 0.62 and ink < 0.25:
                    reasons.append("hybrid_cv_rejected")
                    decisions.append(
                        {
                            "action": "reject_cv_balloon_or_blank",
                            "rect": rect.to_dict(),
                            "ink": round(ink, 3),
                            "white": round(white, 3),
                        }
                    )
                    continue
                balloon = _balloon_coverage(rect, text_boxes, gray)
                if balloon >= 0.45:
                    reasons.append("hybrid_cv_rejected")
                    decisions.append(
                        {
                            "action": "reject_cv_balloon",
                            "rect": rect.to_dict(),
                            "balloon_ratio": round(balloon, 2),
                        }
                    )
                    continue
                border_sum, border_max = _border_support(gray, rect)
                text_supported = _text_overlap(rect, text_boxes) >= 0.02
                if not text_supported and (border_sum < 1.15 or border_max < 0.45):
                    decisions.append(
                        {
                            "action": "reject_cv_no_support",
                            "rect": rect.to_dict(),
                            "border_sum": round(border_sum, 2),
                            "border_max": round(border_max, 2),
                        }
                    )
                    continue
                supported = any(
                    _adjacent(rect, existing)
                    or (existing.area > rect.area * 3 and _iou(rect, existing) > 0.05)
                    for existing in selected
                )
                if not supported:
                    decisions.append(
                        {"action": "reject_cv_unsupported_location", "rect": rect.to_dict()}
                    )
                    continue
                parents = [
                    existing for existing in selected
                    if _overlap_ratio(rect, existing) >= 0.25
                ]
                if len(parents) >= 2:
                    reasons.append("hybrid_cv_rejected")
                    decisions.append(
                        {
                            "action": "reject_cv_crosses_panels",
                            "rect": rect.to_dict(),
                            "parents": [parent.to_dict() for parent in parents],
                        }
                    )
                    continue
                if len(parents) == 1:
                    resolution = _split_parent_for_addition(parents[0], rect, gray)
                    if resolution is None:
                        reasons.append("hybrid_cv_rejected")
                        decisions.append(
                            {"action": "reject_cv_no_remainder", "rect": rect.to_dict()}
                        )
                        continue
                    adjusted, pieces = resolution
                    selected = [
                        existing for existing in selected if existing is not parents[0]
                    ]
                    selected.extend(pieces)
                    selected.append(adjusted)
                    reasons.append("hybrid_added_cv")
                    decisions.append(
                        {
                            "action": "add_cv",
                            "rect": adjusted.to_dict(),
                            "split_from": parents[0].to_dict(),
                            "ink": round(ink, 4),
                        }
                    )
                    continue
                selected.append(rect)
                reasons.append("hybrid_added_cv")
                decisions.append(
                    {"action": "add_cv", "rect": rect.to_dict(), "ink": round(ink, 4)}
                )
            # Low-confidence model proposals can recover a narrow panel that
            # was below the primary threshold, but only when adjacent to the
            # chosen set and plausibly inked.
            for record in raw_proposals:
                score = float(record.get("confidence", 0.0))
                if score >= self.confidence or score < ADD_LOW_CONFIDENCE:
                    continue
                rect = Rect(record["x"], record["y"], record["w"], record["h"]).clipped()
                if not _plausible(rect):
                    continue
                if any(_iou(rect, existing) >= 0.30 for existing in selected):
                    continue
                if not any(_adjacent(rect, existing) for existing in selected):
                    continue
                ink = _ink(gray, rect)
                if ink < MIN_INK:
                    continue
                text_supported = _text_overlap(rect, text_boxes) >= 0.02
                border_sum, border_max = _border_support(gray, rect)
                # A white dialogue panel is not a balloon false-positive when
                # it contains text AND has a real frame. This recovers missed
                # narrative panels such as a mostly-white speech panel.
                framed_text = (
                    text_supported and border_sum >= 1.15 and border_max >= 0.45
                )
                white = _white_fraction(gray, rect)
                if white >= 0.62 and ink < 0.25 and not framed_text:
                    reasons.append("hybrid_cv_rejected")
                    decisions.append(
                        {
                            "action": "reject_low_confidence_balloon_or_blank",
                            "rect": rect.to_dict(),
                            "ink": round(ink, 3),
                            "white": round(white, 3),
                        }
                    )
                    continue
                balloon = _balloon_coverage(rect, text_boxes, gray)
                if balloon >= 0.45 and not framed_text:
                    reasons.append("hybrid_cv_rejected")
                    decisions.append(
                        {
                            "action": "reject_low_confidence_balloon",
                            "rect": rect.to_dict(),
                            "balloon_ratio": round(balloon, 2),
                        }
                    )
                    continue
                if not text_supported and (border_sum < 1.15 or border_max < 0.45):
                    decisions.append(
                        {
                            "action": "reject_low_confidence_no_support",
                            "rect": rect.to_dict(),
                            "border_sum": round(border_sum, 2),
                            "border_max": round(border_max, 2),
                        }
                    )
                    continue
                parents = [
                    existing for existing in selected
                    if _overlap_ratio(rect, existing) >= 0.25
                ]
                if len(parents) >= 2:
                    reasons.append("hybrid_cv_rejected")
                    decisions.append(
                        {
                            "action": "reject_low_confidence_crosses_panels",
                            "rect": rect.to_dict(),
                            "parents": [parent.to_dict() for parent in parents],
                        }
                    )
                    continue
                if len(parents) == 1:
                    resolution = _split_parent_for_addition(parents[0], rect, gray, require_boundary=False)
                    if resolution is None:
                        reasons.append("hybrid_cv_rejected")
                        decisions.append(
                            {
                                "action": "reject_low_confidence_no_remainder",
                                "rect": rect.to_dict(),
                            }
                        )
                        continue
                    adjusted, pieces = resolution
                    selected = [
                        existing for existing in selected if existing is not parents[0]
                    ]
                    selected.extend(pieces)
                    selected.append(adjusted)
                    reasons.append("hybrid_added_low_confidence")
                    decisions.append(
                        {
                            "action": "add_low_confidence",
                            "rect": adjusted.to_dict(),
                            "split_from": parents[0].to_dict(),
                            "score": score,
                        }
                    )
                    continue
                selected.append(rect)
                reasons.append("hybrid_added_low_confidence")
                decisions.append(
                    {"action": "add_low_confidence", "rect": rect.to_dict(), "score": score}
                )
            unresolved = [
                record for record in raw_proposals
                if float(record.get("confidence", 0.0)) >= 0.35
                and not any(
                    _iou(
                        Rect(record["x"], record["y"], record["w"], record["h"]),
                        existing,
                    )
                    >= 0.30
                    for existing in selected
                )
            ]
            selected, thin_removed = _drop_unsupported_thin(selected, gray, text_boxes)
            if thin_removed:
                reasons.append("hybrid_removed_sliver")
                decisions.extend(thin_removed)
            selected, unsupported_merges = _merge_unsupported_stacked(selected, gray)
            if unsupported_merges:
                reasons.append("hybrid_merged_unsupported_division")
                decisions.extend(unsupported_merges)
            if unresolved:
                reasons.append("hybrid_unresolved_proposal")

            selected, deoverlapped = _deoverlap(selected)
            if deoverlapped and "deoverlap" not in reasons:
                reasons.append("deoverlap")

            ordered = sort_reading_order(selected, direction) if selected else []
            if len(ordered) == 1:
                reasons.append("model_no_panels")
                ordered = []
            viewports, associations = viewports_for_panels(
                ordered, text_boxes, gray=gray
            )
            info = PageInfo(
                index=index,
                source_name=page.source_name,
                width=page.width,
                height=page.height,
                reading_direction=direction,
                is_spread=page.is_spread,
            )
            for ordinal, (rect, view_result) in enumerate(
                zip(ordered, viewports, strict=True), start=1
            ):
                viewport = view_result.viewport
                panel = Panel(
                    id=f"h{index + 1:04d}-{ordinal:03d}",
                    ordinal=ordinal,
                    source=rect,
                    viewport=viewport if viewport != rect else None,
                    provenance=PanelSource(
                        detector=self.name,
                        detector_version=self.version,
                        method=f"{self.choice.resolved}+cv",
                        confidence=_score_for(rect, raw_proposals),
                        manual_override=False,
                    ),
                )
                panel.ensure_geometry(page.width, page.height, margin=margin)
                info.panels.append(panel)
            info.review_reasons = list(dict.fromkeys(reasons))
            info.review_severity = classify_review(
                info.review_reasons, has_panels=bool(info.panels)
            )
            info.review_required = info.review_severity == "review"
            page_infos.append(info)
            if progress is not None:
                progress(
                    index + 1, len(pages),
                    f"detecting page {index + 1}/{len(pages)}",
                )
            diagnostics.update(
                {
                    "cv_proposals": [r.to_dict() for r in cv_proposals],
                    "decisions": decisions,
                    "final_panels": [r.to_dict() for r in ordered],
                    "text_associations": associations,
                    "viewports": [v.viewport.to_dict() for v in viewports],
                    "unresolved_model_proposals": unresolved,
                }
            )
            stats_pages.append(
                {
                    "page": index + 1,
                    "seconds": round(time.time() - page_start, 3),
                    "model_panels": len(model_rects),
                    "final_panels": len(info.panels),
                    "review": info.review_required,
                    "severity": info.review_severity,
                    "reasons": info.review_reasons,
                    "spread": page.is_spread,
                    "backend": self.choice.resolved,
                    "hybrid_diagnostics": diagnostics,
                }
            )

        inference = self._metadata()
        book = {
            "title": metadata.get("title", ""),
            "author": metadata.get("author", ""),
            "publisher": metadata.get("publisher", ""),
            "language": metadata.get("language", "en"),
            "reading_direction": direction,
            "inference": inference,
        }
        panel_set = PanelSet(book=book, pages=page_infos, warnings=warnings)
        panel_set.validate(margin=margin)
        review_pages = [p.index + 1 for p in page_infos if p.review_required]
        return DetectorResult(
            panel_set=panel_set,
            warnings=warnings,
            pages_requiring_review=review_pages,
            stats={
                "detector": self.name,
                "detector_version": self.version,
                "model_version": self.spec.version,
                "seconds": round(time.time() - started, 3),
                "pages": stats_pages,
                "review_pages": review_pages,
                "full_page_pages": [
                    p["page"] for p in stats_pages if p["final_panels"] == 0
                ],
                "inference": inference,
            },
        )
