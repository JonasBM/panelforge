"""Multi-pass wrapper around the hybrid detector.

This candidate keeps the hybrid result and adds two things that are not part of
the production detector yet:

* an independent dialogue-coverage report built from model text boxes and the
  actual Guided View viewports;
* a targeted second model pass around any dialogue that is still uncovered.

The second pass is diagnostic unless a proposal can be accepted by the same
conservative geometry rules. It never unions broad 2x2 tile proposals into the
panel set; the benchmark in ``scripts/benchmark_multipass.py`` shows that this
would add far more false candidates than real panels.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

from PIL import Image

from ..models import Rect
from .hybrid import HybridDetector
from .inference import decode_proposals, preprocess
from .refine import page_gray
from .review import classify_review
from .viewport import _balloon_box

MULTIPASS_VERSION = "panelforge-multipass-v3-recovery"


def _contains(outer: Rect, inner: Rect, tolerance: float = 0.005) -> bool:
    return (
        outer.x <= inner.x + tolerance
        and outer.y <= inner.y + tolerance
        and outer.right >= inner.right - tolerance
        and outer.bottom >= inner.bottom - tolerance
    )


def _intersects(a: Rect, b: Rect) -> bool:
    return (
        min(a.right, b.right) > max(a.x, b.x)
        and min(a.bottom, b.bottom) > max(a.y, b.y)
    )


def _dialogue_report(
    text_boxes: list[dict[str, Any]],
    sources: list[Rect],
    viewports: list[Rect],
    gray,
) -> dict[str, Any]:
    rows = []
    for index, text in enumerate(text_boxes):
        text_rect = Rect(text["x"], text["y"], text["w"], text["h"]).clipped()
        balloon = _balloon_box(text_rect, gray)
        center_y = text_rect.y + text_rect.h / 2
        tiny = text_rect.area < 0.0015 or text_rect.h < 0.02
        banner = (
            (center_y > 0.94 or center_y < 0.06)
            and text_rect.h < 0.08
            and not any(_contains(source, balloon) for source in sources)
        )
        source_hits = [i for i, source in enumerate(sources) if _contains(source, balloon)]
        viewport_hits = [
            i for i, viewport in enumerate(viewports) if _contains(viewport, balloon)
        ]
        crossing = sum(1 for source in sources if _intersects(source, balloon)) >= 2
        if tiny:
            status = "small_or_sfx"
        elif banner:
            status = "banner_or_title"
        elif viewport_hits:
            status = "contained"
        elif crossing:
            status = "crossing_uncovered"
        elif any(_intersects(source, balloon) for source in sources):
            status = "partial"
        else:
            status = "uncovered"
        rows.append(
            {
                "text_index": index,
                "text": text_rect.to_dict(),
                "balloon": balloon.to_dict(),
                "status": status,
                "source_hits": source_hits,
                "viewport_hits": viewport_hits,
            }
        )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    uncovered = counts.get("uncovered", 0) + counts.get("crossing_uncovered", 0)
    return {"texts": rows, "counts": counts, "uncovered": uncovered}


class MultipassDetector(HybridDetector):
    name = "multipass"

    version = MULTIPASS_VERSION

    def _metadata(self) -> dict[str, Any]:
        metadata = super()._metadata()
        settings = metadata["settings"]
        settings["hybrid"] = MULTIPASS_VERSION
        settings["second_pass"] = (
            "targeted crop around uncovered dialogue; not a broad tiled union"
        )
        settings["dialogue_coverage"] = "balloon box fully inside a Guided View viewport"
        return metadata

    def _targeted_pass(
        self, page, uncovered: list[dict[str, Any]]
    ) -> dict[str, Any]:
        image = Image.open(io.BytesIO(page.data)).convert("RGB")
        width, height = image.size
        boxes = [Rect(**{k: row["balloon"][k] for k in ("x", "y", "w", "h")}) for row in uncovered]
        if not boxes:
            return {"run": False, "reason": "no uncovered dialogue"}
        x0 = max(0.0, min(box.x for box in boxes) - 0.06)
        y0 = max(0.0, min(box.y for box in boxes) - 0.06)
        x1 = min(1.0, max(box.right for box in boxes) + 0.06)
        y1 = min(1.0, max(box.bottom for box in boxes) + 0.06)
        crop = image.crop((int(x0 * width), int(y0 * height), int(x1 * width), int(y1 * height)))
        pre = preprocess(crop, self.spec.input_size)
        decoded = decode_proposals(
            self.choice.backend.infer(pre), self.spec, pre,
            confidence=self.confidence, iou=self.iou,
        )
        crop_w, crop_h = crop.size
        proposals = []
        accepted = []
        for record in decoded["panels"]:
            rect = Rect(
                x0 + record["x"] * crop_w / width,
                y0 + record["y"] * crop_h / height,
                record["w"] * crop_w / width,
                record["h"] * crop_h / height,
            ).clipped()
            contains = [
                row["text_index"]
                for row in uncovered
                if _contains(
                    rect,
                    Rect(**{k: row["balloon"][k] for k in ("x", "y", "w", "h")}),
                )
            ]
            item = {
                "rect": rect.to_dict(),
                "confidence": round(float(record["confidence"]), 3),
                "contains_text": contains,
            }
            proposals.append(item)
            if contains and float(record["confidence"]) >= 0.50:
                accepted.append(item)
        return {
            "run": True,
            "crop": {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0},
            "proposals": proposals,
            "accepted_diagnostic": accepted,
            "applied": False,
            "note": (
                "Proposals are diagnostic only; broad or unvalidated additions are "
                "not merged into the panel set."
            ),
        }

    def detect(
        self, pages, *, direction: str, metadata, margin: float = 0.03,
        progress: Callable[[int, int, str], None] | None = None, **kwargs,
    ):
        result = super().detect(
            pages, direction=direction, metadata=metadata, margin=margin,
            progress=progress, **kwargs,
        )
        summaries = []
        for index, page in enumerate(pages):
            stats_page = result.stats["pages"][index]
            diagnostics = stats_page.get("hybrid_diagnostics", {})
            text_boxes = diagnostics.get("model_text_boxes") or []
            if not text_boxes:
                diagnostics["dialogue"] = {"texts": [], "counts": {}, "uncovered": 0}
                diagnostics["second_pass"] = {"run": False, "reason": "no text boxes"}
                continue
            page_info = result.panel_set.pages[index]
            sources = [panel.source for panel in page_info.panels]
            viewports = [panel.viewport or panel.source for panel in page_info.panels]
            report = _dialogue_report(text_boxes, sources, viewports, page_gray(page.data))
            diagnostics["dialogue"] = report
            uncovered_rows = [
                row for row in report["texts"]
                if row["status"] in {"uncovered", "crossing_uncovered"}
            ]
            second = self._targeted_pass(page, uncovered_rows)
            diagnostics["second_pass"] = second
            if report["uncovered"]:
                reason = "uncovered_dialogue"
                if reason not in page_info.review_reasons:
                    page_info.review_reasons.append(reason)
                page_info.review_severity = classify_review(
                    page_info.review_reasons,
                    has_panels=bool(page_info.panels),
                )
                page_info.review_required = page_info.review_severity == "review"
                stats_page["review"] = page_info.review_required
                stats_page["reasons"] = list(page_info.review_reasons)
            summaries.append(
                {
                    "page": index + 1,
                    "uncovered": report["uncovered"],
                    "second_pass": second.get("run", False),
                    "accepted": len(second.get("accepted_diagnostic", [])),
                }
            )
        result.stats["dialogue_coverage"] = summaries
        result.stats["detector_version"] = MULTIPASS_VERSION
        result.pages_requiring_review = [
            page.index + 1
            for page in result.panel_set.pages
            if page.review_required
        ]
        return result
