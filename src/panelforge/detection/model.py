"""Optional specialist-model panel detector (ONNX CPU baseline / NCNN Vulkan).

The default detector remains the conventional CV hybrid. This backend is
selected explicitly with ``--detector model`` and records the model identity,
weights checksum, backend, selected GPU and inference settings in the exported
metadata.
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable
from typing import Any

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
from .kumiko import _postprocess
from .ordering import sort_reading_order
from .refine import page_gray
from .review import classify_review
from .viewport import viewports_for_panels

MODEL_DETECTOR_VERSION = "panelforge-model-v2"


class ModelDetector:
    name = "model"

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

    def _inference_metadata(self) -> dict[str, Any]:
        return self.spec.metadata(
            backend=self.choice.resolved,
            device=self.choice.device,
            settings={
                "requested_backend": self.choice.requested,
                "decoded_backend": self.choice.resolved,
                "device_index": self.choice.device.get("index")
                if self.choice.device
                else None,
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
            raise PanelDataError("ModelDetector requires decoded PageImage objects")
        page_infos: list[PageInfo] = []
        stats_pages: list[dict[str, Any]] = []
        warnings: list[str] = []
        started = time.time()
        for index, page in enumerate(pages):
            page_start = time.time()
            reasons: list[str] = []
            rects: list[Rect] = []
            text_boxes: list[dict[str, Any]] = []
            raw_count = 0
            page_diagnostics: dict[str, Any] = {}
            try:
                if analyze(page.data).text_page:
                    reasons.append("text_page")
                else:
                    image = Image.open(io.BytesIO(page.data)).convert("RGB")
                    pre = preprocess(image, self.spec.input_size)
                    output = self.choice.backend.infer(pre)
                    decoded = decode_proposals(
                        output,
                        self.spec,
                        pre,
                        confidence=self.confidence,
                        iou=self.iou,
                    )
                    detections = decoded["panels"]
                    text_boxes = decoded["text_boxes"]
                    diagnostics = decoded["diagnostics"]
                    raw_count = len(detections)
                    rects = [
                        Rect(
                            d["x"],
                            d["y"],
                            d["w"],
                            d["h"],
                        ).clipped()
                        for d in detections
                        if d["w"] > 0 and d["h"] > 0
                    ]
                    model_rects = list(rects)
                    result = _postprocess(
                        rects,
                        page.data,
                        method=self.choice.resolved,
                        raw_panels=len(rects),
                        seconds=time.time() - page_start,
                        min_coverage=0.50,
                        preserve_framed_strips=True,
                    )
                    rects = result.rects
                    reasons = list(result.reasons)
                    if result.kind != "panels":
                        # A full-page illustration is a valid result, not a
                        # missed-panel warning. Preserve the CV classifier's
                        # distinction between intentional full pages and pages
                        # with strong internal panel borders.
                        if result.kind == "possible_missed_panels":
                            reasons.append("possible_missed_panels")
                        elif result.kind in {"overlap", "merged", "coverage"}:
                            reasons.append("model_no_panels")
                    page_diagnostics = {
                        **diagnostics,
                        "text_boxes": text_boxes,
                        "raw_proposals": decoded["raw_proposals"],
                        "nms_suppressed_boxes": decoded["nms_suppressed"],
                        "dedupe_suppressed_boxes": decoded["dedupe_suppressed"],
                        "model_rects": [r.to_dict() for r in model_rects],
                        "postprocess": {
                            "kind": result.kind,
                            "reasons": list(result.reasons),
                            "rects": [r.to_dict() for r in rects],
                        },
                    }
            except Exception as exc:
                warnings.append(f"page {index + 1}: model inference failed: {exc}")
                reasons = ["model_error"]
                rects = []
            ordered = sort_reading_order(rects, direction) if rects else []
            if len(ordered) == 1:
                reasons.append("model_no_panels")
                ordered = []
            info = PageInfo(
                index=index,
                source_name=page.source_name,
                width=page.width,
                height=page.height,
                reading_direction=direction,
                is_spread=page.is_spread,
            )
            viewport_results, text_associations = viewports_for_panels(
                ordered, text_boxes, gray=page_gray(page.data)
            ) if ordered else ([], [])
            page_diagnostics["text_associations"] = text_associations
            page_diagnostics["viewports"] = [
                result.viewport.to_dict() for result in viewport_results
            ]
            for ordinal, (rect, viewport_result) in enumerate(
                zip(ordered, viewport_results, strict=True), start=1
            ):
                viewport = viewport_result.viewport
                panel = Panel(
                    id=f"m{index + 1:04d}-{ordinal:03d}",
                    ordinal=ordinal,
                    source=rect,
                    viewport=viewport if viewport != rect else None,
                    provenance=PanelSource(
                        detector="model",
                        detector_version=MODEL_DETECTOR_VERSION,
                        method=self.choice.resolved,
                        confidence=None,
                        manual_override=False,
                    ),
                )
                panel.ensure_geometry(page.width, page.height, margin=margin)
                info.panels.append(panel)
            bridged = sum(1 for result in viewport_results if result.expanded)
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
            stats_pages.append(
                {
                    "page": index + 1,
                    "seconds": round(time.time() - page_start, 3),
                    "raw_detections": raw_count,
                    "final_panels": len(info.panels),
                    "review": info.review_required,
                    "severity": info.review_severity,
                    "reasons": info.review_reasons,
                    "spread": page.is_spread,
                    "bridged_viewports": bridged,
                    "backend": self.choice.resolved,
                    "model_diagnostics": page_diagnostics,
                }
            )
        inference = self._inference_metadata()
        inference["fallback_reason"] = self.choice.fallback_reason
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
                "detector": "model",
                "detector_version": MODEL_DETECTOR_VERSION,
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
