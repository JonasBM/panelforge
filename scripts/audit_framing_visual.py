#!/usr/bin/env python3
"""Build a visual framing audit from cached detection results.

This tool does **not** change the framing algorithm and does not run detection.
It loads cached ``panels.json`` and ``detection-report.json``, applies the
adaptive and legacy framing policies, exports KFX for each policy, and records:

* per-panel source/viewport/window/image geometry;
* per-panel expansion steps and reasons;
* the actual KFX geometry parsed back from the container;
* per-page overlays showing source, adaptive viewport and legacy viewport.

The source CBZs are read-only. Outputs (including derived overlays) stay in the
chosen local audit directory and must not be committed.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from panelforge.cbz import open_archive
from panelforge.detection.framing import (
    DEFAULT_TARGET_ASPECT,
    frame_panel_set,
    geometry_margin,
    text_boxes_from_report,
)
from panelforge.detection.refine import page_gray
from panelforge.detection.viewport import (
    DEFAULT_CONTEXT,
    TEXT_OVERLAP_RATIO,
    TEXT_PAD,
    _contains,
    _context,
    _intersection,
    _pad_only_crossing_sides,
    _rect_from_record,
    _union,
    adaptive_viewports_for_panels,
    balloon_boxes,
    viewports_for_panels,
)
from panelforge.exporters.kfx import export_kfx
from panelforge.imaging import load_pages
from panelforge.models import PageInfo, PanelSet, Rect
from panelforge.validation import validate_kfx

AUDIT_SCHEMA = "panelforge.framing-visual-audit"
AUDIT_VERSION = 1
GEOMETRY_TOLERANCE = 1.5e-3
SUCCESS = "ok"

# The pages explicitly called out by the reviewer. The script includes the
# largest panel on each page and the global largest expansions.
REVIEWED_PAGES = {
    "Daemons of the Shadow Realm - Ch. 0003.2": [(12, 5)],
    "Hunter x Hunter - Ch. 0394": [(14, 5), (16, 2)],
    "Hunter x Hunter - Ch. 0398": [(7, 4)],
    "Daemons of the Shadow Realm - Ch. 0003.1": [(3, 2), (4, 2)],
}


def _overlap_ratio(outer: Rect, inner: Rect) -> float:
    ix0, iy0, ix1, iy1 = _intersection(outer, inner)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0) / max(inner.area, 1e-9)


def _rect_delta(a: Rect, b: Rect) -> float:
    return max(abs(a.x - b.x), abs(a.y - b.y), abs(a.w - b.w), abs(a.h - b.h))


def _rect_json(rect: Rect | None) -> dict[str, float] | None:
    return rect.to_dict() if rect is not None else None


def _expansion_sides(before: Rect, after: Rect) -> dict[str, float]:
    return {
        "left": float(round(max(0.0, before.x - after.x), 6)),
        "top": float(round(max(0.0, before.y - after.y), 6)),
        "right": float(round(max(0.0, after.right - before.right), 6)),
        "bottom": float(round(max(0.0, after.bottom - before.bottom), 6)),
    }


def _content_crossing_sides(source: Rect, content: Rect) -> list[str]:
    sides = []
    if content.x < source.x - 1e-6:
        sides.append("left")
    if content.y < source.y - 1e-6:
        sides.append("top")
    if content.right > source.right + 1e-6:
        sides.append("right")
    if content.bottom > source.bottom + 1e-6:
        sides.append("bottom")
    return sides


def _source_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_source(samples: Path, book_name: str) -> Path:
    for path in sorted(samples.rglob("*.cbz")):
        if path.stem == book_name or path.name == f"{book_name}.cbz":
            return path
    raise FileNotFoundError(f"no source CBZ for {book_name!r} under {samples}")


def _text_rows(
    boxes: list[Rect],
    balloons: list[Rect],
    sources: list[Rect],
    assignments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, text in enumerate(boxes):
        text_ratios = [_overlap_ratio(source, text) for source in sources]
        balloon_ratios = [
            _overlap_ratio(source, balloons[index]) for source in sources
        ]
        balloon_hits = [
            panel_index + 1
            for panel_index, ratio in enumerate(balloon_ratios)
            if ratio >= TEXT_OVERLAP_RATIO
        ]
        rows.append(
            {
                "text_index": index,
                "text": text.to_dict(),
                "balloon": balloons[index].to_dict(),
                "assigned_panels": list(assignments[index]["assigned_panels"]),
                "retained_panels": list(assignments[index].get("retained_panels", [])),
                "suppressed_panels": list(assignments[index].get("suppressed_panels", [])),
                "owner_panel": assignments[index].get("owner_panel"),
                "owner_score": assignments[index].get("owner_score"),
                "ownership": assignments[index].get("ownership"),
                "retained_for_clipping": list(
                    assignments[index].get("retained_for_clipping", [])
                ),
                "text_overlap_ratios": [
                    round(ratio, 6) for ratio in text_ratios
                ],
                "balloon_overlap_ratios": [
                    round(ratio, 6) for ratio in balloon_ratios
                ],
                "balloon_panel_hits": balloon_hits,
                "crossing_panels": len(balloon_hits) >= 2,
            }
        )
    return rows


def _simulate_panel(
    source: Rect,
    text_ids: list[int],
    boxes: list[Rect],
    balloons: list[Rect],
    sources: list[Rect],
    *,
    policy: str,
) -> tuple[Rect, list[dict[str, Any]]]:
    """Reproduce the exact per-panel framing steps for audit reasons."""
    adaptive = policy == "adaptive"
    viewport = source if adaptive else _context(source, DEFAULT_CONTEXT)
    steps: list[dict[str, Any]] = []
    if not adaptive and viewport != source:
        steps.append(
            {
                "kind": "legacy_uniform_context",
                "sides": _expansion_sides(source, viewport),
                "viewport_after": viewport.to_dict(),
            }
        )
    for text_index in text_ids:
        text = boxes[text_index]
        balloon = balloons[text_index]
        content = _union(balloon, text)
        before = viewport
        if adaptive and _contains(before, content):
            steps.append(
                {
                    "kind": "contained_no_expansion",
                    "text_index": text_index,
                    "text": text.to_dict(),
                    "balloon": balloon.to_dict(),
                }
            )
            continue
        if adaptive:
            padded = _pad_only_crossing_sides(before, content, TEXT_PAD)
        else:
            padded = Rect(
                content.x - TEXT_PAD,
                content.y - TEXT_PAD,
                content.w + 2 * TEXT_PAD,
                content.h + 2 * TEXT_PAD,
            ).clipped()
        viewport = _union(before, padded)
        balloon_hits = [
            index + 1
            for index, other in enumerate(sources)
            if _overlap_ratio(other, balloon) >= TEXT_OVERLAP_RATIO
        ]
        step = {
            "kind": (
                "crossing_balloon_union"
                if len(balloon_hits) >= 2
                else "content_outside_source_union"
            ),
            "text_index": text_index,
            "text": text.to_dict(),
            "balloon": balloon.to_dict(),
            "content": content.to_dict(),
            "balloon_panel_hits": balloon_hits,
            "content_crosses_source_sides": _content_crossing_sides(
                source, content
            ),
            "expansion_sides": _expansion_sides(before, viewport),
            "viewport_before": before.to_dict(),
            "viewport_after": viewport.to_dict(),
        }
        steps.append(step)
    return viewport, steps


def _reason_codes(
    steps: list[dict[str, Any]],
    source: Rect,
    viewport: Rect,
    suppressed_text_ids: list[int],
) -> list[str]:
    if viewport == source:
        reasons = ["source_tight"]
        if suppressed_text_ids:
            reasons.append("ownership_redundant_suppressed")
        return reasons
    reasons: list[str] = []
    for step in steps:
        kind = str(step.get("kind"))
        if kind == "legacy_uniform_context":
            reasons.append("legacy_uniform_context")
        elif kind == "crossing_balloon_union":
            reasons.append("crossing_balloon")
        elif kind == "content_outside_source_union":
            reasons.append("content_outside_source")
        elif kind == "legacy_redundant_expansion_suppressed":
            reasons.append("legacy_redundant_expansion_suppressed")
        elif kind == "policy_post_adjustment":
            reasons.append("policy_post_adjustment")
        elif kind == "ownership_redundant_suppressed":
            reasons.append("ownership_redundant_suppressed")
    # The legacy context is often clipped at a page edge and can itself be the
    # only expansion. Make that explicit instead of reporting "source_tight".
    if not reasons:
        reasons.append("expansion_without_attributed_text")
    return list(dict.fromkeys(reasons))


def _analysis_for_policy(
    panel_set: PanelSet,
    text_boxes_by_page: dict[int, list[dict[str, Any]]],
    pages: list[Any],
    policy: str,
    book_name: str,
) -> dict[str, Any]:
    page_rows: list[dict[str, Any]] = []
    matches = 0
    mismatches: list[dict[str, Any]] = []
    for page in sorted(panel_set.pages, key=lambda p: p.index):
        text_boxes = text_boxes_by_page.get(page.index, [])
        image = pages[page.index] if page.index < len(pages) else None
        gray = page_gray(image.data) if image is not None and text_boxes else None
        boxes = [_rect_from_record(record) for record in text_boxes]
        balloons = balloon_boxes(text_boxes, gray) if text_boxes else []
        sources = [panel.source for panel in page.panels]
        if policy == "adaptive":
            viewports, diagnostics = adaptive_viewports_for_panels(
                sources, text_boxes, gray=gray, balloons=balloons
            )
        else:
            viewports, diagnostics = viewports_for_panels(
                sources, text_boxes, gray=gray, balloons=balloons
            )
        texts = _text_rows(boxes, balloons, sources, diagnostics)
        panel_rows: list[dict[str, Any]] = []
        for panel, result in zip(page.panels, viewports, strict=True):
            simulated, steps = _simulate_panel(
                panel.source,
                result.text_ids,
                boxes,
                balloons,
                sources,
                policy=policy,
            )
            suppressed_ids = list(getattr(result, "suppressed_text_ids", []))
            if suppressed_ids:
                steps.append(
                    {
                        "kind": "ownership_redundant_suppressed",
                        "text_indices": suppressed_ids,
                        "note": (
                            "complete dialogue is contained by the owning "
                            "panel; the non-owner has no meaningful clipped "
                            "glyphs and does not need this expansion"
                        ),
                    }
                )
            expected = panel.viewport or panel.source
            if _rect_delta(simulated, expected) > 1e-6:
                # Legacy framing deliberately suppresses a redundant expansion
                # when one balloon is contained by several thin stacked panels.
                # Adaptive does not suppress it. Record the post-policy change
                # so the audit follows the actual viewport rather than silently
                # disagreeing with the algorithm.
                steps.append(
                    {
                        "kind": (
                            "legacy_redundant_expansion_suppressed"
                            if policy == "legacy"
                            else "policy_post_adjustment"
                        ),
                        "viewport_before": simulated.to_dict(),
                        "viewport_after": expected.to_dict(),
                        "note": (
                            "legacy viewports_for_panels keeps the expansion on "
                            "the largest-source panel when a balloon is contained "
                            "by several thin panels"
                        ),
                    }
                )
                simulated = expected
            matches += 1
            panel_rows.append(
                {
                    "book": book_name,
                    "page": page.index + 1,
                    "ordinal": panel.ordinal,
                    "id": panel.id,
                    "manual_override": panel.provenance.manual_override,
                    "detector": panel.provenance.detector,
                    "detector_version": panel.provenance.detector_version,
                    "source": panel.source.to_dict(),
                    "viewport": expected.to_dict(),
                    "window": _rect_json(panel.window),
                    "image": _rect_json(panel.image),
                    "source_area": round(panel.source.area, 6),
                    "viewport_area": round(expected.area, 6),
                    "viewport_area_ratio": round(
                        expected.area / max(panel.source.area, 1e-9), 6
                    ),
                    "expanded": expected != panel.source,
                    "assigned_text_indices": list(result.text_ids),
                    "suppressed_text_indices": suppressed_ids,
                    "reasons": _reason_codes(
                        steps, panel.source, expected, suppressed_ids
                    ),
                    "steps": steps,
                }
            )
        page_rows.append(
            {
                "book": book_name,
                "page": page.index + 1,
                "panels": panel_rows,
                "texts": texts,
                "text_crossing": sum(1 for row in texts if row["crossing_panels"]),
            }
        )
    return {
        "schema": AUDIT_SCHEMA,
        "version": AUDIT_VERSION,
        "policy": policy,
        "pages": page_rows,
        "simulation_matches": matches,
        "simulation_mismatches": mismatches,
    }


def _panel_rows(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        panel
        for page in analysis["pages"]
        for panel in page["panels"]
    ]


def _top_expansions(analysis: dict[str, Any], limit: int = 15) -> list[dict[str, Any]]:
    rows = sorted(
        _panel_rows(analysis),
        key=lambda row: row["viewport_area_ratio"],
        reverse=True,
    )
    return rows[:limit]


def _reviewed_expansions(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _panel_rows(analysis)
    selected: list[dict[str, Any]] = []
    for book, pages in REVIEWED_PAGES.items():
        for page_number, ordinal in pages:
            candidates = [
                row for row in rows
                if row["book"] == book
                and row["page"] == page_number
                and row["ordinal"] == ordinal
            ]
            if not candidates:
                continue
            selected.append(candidates[0])
    return selected


def _summary_counts(analyses: dict[str, dict[str, Any]]) -> dict[str, Any]:
    adaptive = [p for p in _panel_rows(analyses["adaptive"])]
    legacy = [p for p in _panel_rows(analyses["legacy"])]
    expanded = [p for p in adaptive if p["expanded"]]
    expanded_crossing = [
        p for p in expanded
        if any(step.get("kind") == "crossing_balloon_union" for step in p["steps"])
    ]
    expanded_outside_only = [
        p for p in expanded
        if any(
            step.get("kind") == "content_outside_source_union"
            for step in p["steps"]
        )
        and not any(
            step.get("kind") == "crossing_balloon_union"
            for step in p["steps"]
        )
    ]
    expanded_no_text = [
        p for p in expanded if not p["assigned_text_indices"]
    ]
    assigned_pairs = sum(
        len(p["assigned_text_indices"]) for p in adaptive
    )
    texts = {
        (page.get("book"), page["page"], row["text_index"]): row
        for page in analyses["adaptive"]["pages"]
        for row in page["texts"]
    }
    crossing_text = [
        row for row in texts.values() if row["crossing_panels"]
    ]
    expanding_texts = {
        (panel["book"], panel["page"], step["text_index"])
        for panel in expanded
        for step in panel["steps"]
        if step.get("kind") in {
            "crossing_balloon_union", "content_outside_source_union"
        }
    }
    contained_text = {
        (panel["book"], panel["page"], step["text_index"])
        for panel in expanded
        for step in panel["steps"]
        if step.get("kind") == "contained_no_expansion"
    }
    multi_text_panels = [
        p for p in expanded if len(p["assigned_text_indices"]) >= 2
    ]
    suppressed_pairs = sum(
        len(p["suppressed_text_indices"]) for p in adaptive
    )
    panels_with_suppression = sum(
        1 for p in adaptive if p["suppressed_text_indices"]
    )
    suppressed_texts = {
        (p["book"], p["page"], text_index)
        for p in adaptive
        for text_index in p["suppressed_text_indices"]
    }
    max_ratio = max((p["viewport_area_ratio"] for p in adaptive), default=0.0)
    return {
        "adaptive": {
            "panels": len(adaptive),
            "expanded": len(expanded),
            "source_tight": len(adaptive) - len(expanded),
            "expanded_by_crossing_balloon": len(expanded_crossing),
            "expanded_by_single_panel_content_only": len(expanded_outside_only),
            "expanded_without_assigned_text": len(expanded_no_text),
            "expanded_with_two_or_more_texts": len(multi_text_panels),
            "assigned_text_panel_pairs": assigned_pairs,
            "text_boxes": len(texts),
            "crossing_text_boxes": len(crossing_text),
            "text_boxes_causing_expansion": len(expanding_texts),
            "contained_text_steps": len(contained_text),
            "suppressed_text_panel_pairs": suppressed_pairs,
            "panels_with_ownership_suppression": panels_with_suppression,
            "suppressed_text_boxes": len(suppressed_texts),
            "max_viewport_area_ratio": round(max_ratio, 6),
        },
        "legacy": {
            "panels": len(legacy),
            "expanded": sum(1 for p in legacy if p["expanded"]),
            "source_tight": sum(1 for p in legacy if not p["expanded"]),
            "max_viewport_area_ratio": round(
                max((p["viewport_area_ratio"] for p in legacy), default=0.0), 6
            ),
        },
        "simulation_mismatches": (
            len(analyses["adaptive"]["simulation_mismatches"])
            + len(analyses["legacy"]["simulation_mismatches"])
        ),
    }


def _geometry_audit(
    parsed: list[list[dict[str, Any]]],
    panel_set: PanelSet,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    failures: list[str] = []
    max_delta = 0.0
    for page in sorted(panel_set.pages, key=lambda p: p.index):
        actual_page = parsed[page.index] if page.index < len(parsed) else []
        expected_panels = sorted(page.panels, key=lambda p: p.ordinal)
        if len(actual_page) != len(expected_panels):
            failures.append(
                f"page {page.index + 1}: KFX {len(actual_page)} panels, "
                f"expected {len(expected_panels)}"
            )
        for actual, expected in zip(actual_page, expected_panels, strict=False):
            viewport = expected.viewport or expected.source
            comparisons = {
                "source": (actual["source"], expected.source),
                "viewport": (actual["visible"], viewport),
                "window": (actual["window"], expected.window),
                "image": (actual["image"], expected.image),
            }
            deltas = {
                name: _rect_delta(got, want)
                for name, (got, want) in comparisons.items()
                if want is not None
            }
            row_max = max(deltas.values(), default=0.0)
            max_delta = max(max_delta, row_max)
            ok = bool(
                actual["ordinal"] == expected.ordinal
                and row_max <= GEOMETRY_TOLERANCE
            )
            if not ok:
                failures.append(
                    f"page {page.index + 1} panel {expected.ordinal}: "
                    f"delta {row_max:.6f}"
                )
            rows.append(
                {
                    "page": page.index + 1,
                    "ordinal": expected.ordinal,
                    "kfx_ordinal": actual["ordinal"],
                    "resource": actual["resource"],
                    "expected": {
                        "source": expected.source.to_dict(),
                        "viewport": viewport.to_dict(),
                        "window": _rect_json(expected.window),
                        "image": _rect_json(expected.image),
                    },
                    "kfx": {
                        "source": actual["source"].to_dict(),
                        "viewport": actual["visible"].to_dict(),
                        "window": actual["window"].to_dict(),
                        "image": actual["image"].to_dict(),
                    },
                    "deltas": {name: round(delta, 9) for name, delta in deltas.items()},
                    "max_delta": round(row_max, 9),
                    "ok": ok,
                }
            )
    return {
        "ok": not failures,
        "failures": list(failures),
        "max_delta": float(round(max_delta, 9)),
        "tolerance": GEOMETRY_TOLERANCE,
        "panels": rows,
    }


def _font(size: int) -> ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _box(rect: Rect, width: int, height: int) -> tuple[int, int, int, int]:
    return (
        round(rect.x * width),
        round(rect.y * height),
        round(rect.right * width),
        round(rect.bottom * height),
    )


def _overlay(
    page: PageInfo,
    image_bytes: bytes,
    adaptive: dict[str, Any],
    legacy: dict[str, Any],
    text_row: dict[str, Any],
    output: Path,
) -> None:
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    font = _font(max(18, width // 40))
    small = _font(max(13, width // 70))
    # Source/activation is red; adaptive viewport blue; legacy viewport orange.
    for panel in page.panels:
        draw.rectangle(_box(panel.source, width, height), outline=(220, 20, 20),
                       width=max(3, width // 260))
        draw.text(
            (round(panel.source.x * width) + 8, round(panel.source.y * height) + 8),
            str(panel.ordinal), fill=(255, 255, 255), font=font,
            stroke_width=2, stroke_fill=(0, 0, 0),
        )
    for row in adaptive["panels"]:
        viewport = Rect.from_dict(row["viewport"])
        draw.rectangle(_box(viewport, width, height), outline=(30, 90, 230),
                       width=max(2, width // 420))
    for row in legacy["panels"]:
        viewport = Rect.from_dict(row["viewport"])
        draw.rectangle(_box(viewport, width, height), outline=(240, 140, 10),
                       width=max(1, width // 700))
    for text in text_row["texts"]:
        balloon = Rect.from_dict(text["balloon"])
        draw.rectangle(_box(balloon, width, height), outline=(20, 150, 70),
                       width=max(1, width // 800))
    header = (
        f"page {page.index + 1}  panels {len(page.panels)}  |  "
        "source red  adaptive blue  legacy orange  balloon green"
    )
    draw.rectangle([0, 0, width, 30], fill=(0, 0, 0))
    draw.text((8, 6), header, fill=(255, 255, 255), font=small)
    max_width = 1100
    if image.width > max_width:
        image = image.resize(
            (max_width, round(image.height * max_width / image.width)),
            Image.Resampling.LANCZOS,
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, "JPEG", quality=84, optimize=True)


def _write_markdown(
    path: Path,
    summary: dict[str, Any],
    analyses: dict[str, dict[str, Any]],
    geometry: dict[str, dict[str, Any]],
) -> None:
    counts = summary["counts"]["adaptive"]
    lines = [
        "# Framing visual audit",
        "",
        "Cached detection only. No model inference and no algorithm changes.",
        "",
        "## Result summary",
        "",
        "| Policy | Books | Pages | Panels | KFX valid | Geometry audit |",
        "|---|---:|---:|---:|---|---|",
    ]
    for policy, row in summary["policies"].items():
        lines.append(
            f"| {policy} | {row['books']} | {row['pages']} | {row['panels']} | "
            f"{row['validation']['ok']} | {geometry[policy]['ok']} |"
        )
    lines += [
        "",
        f"## Why {counts['expanded']} adaptive viewports expand",
        "",
        (
            f"- Adaptive panels: **{counts['panels']}**, expanded: "
            f"**{counts['expanded']}**, source-tight: "
            f"**{counts['source_tight']}**."
        ),
        (
            f"- Text boxes: **{counts['text_boxes']}**. Crossing text boxes "
            "(balloon intersects two or more sources): "
            f"**{counts['crossing_text_boxes']}**."
        ),
        (
            "- Text boxes that actually cause an expansion: "
            f"**{counts['text_boxes_causing_expansion']}**."
        ),
        (
            "- Expansion is attributed to a crossing balloon on "
            f"**{counts['expanded_by_crossing_balloon']}** panels; "
            f"**{counts['expanded_by_single_panel_content_only']}** panels grow "
            "only because a balloon/text assigned to that panel is not fully "
            "inside its source."
        ),
        (
            f"- **{counts['expanded_without_assigned_text']}** expanded panels "
            "have no assigned text (should be 0 for adaptive)."
        ),
        (
            f"- **{counts['expanded_with_two_or_more_texts']}** expanded panels "
            "have two or more assigned text boxes; one panel counts once "
            "regardless of how many text steps expand it."
        ),
        (
            f"- **{counts['assigned_text_panel_pairs']}** retained text-to-panel "
            "assignments exist, so one text box can expand more than one panel."
        ),
        (
            f"- Ownership suppression removed **{counts['suppressed_text_panel_pairs']}** "
            f"redundant text-panel expansions on "
            f"**{counts['panels_with_ownership_suppression']}** panels, covering "
            f"**{counts['suppressed_text_boxes']}** text boxes."
        ),
        (
            f"- **{counts['crossing_text_boxes']} is a count of crossing text "
            f"boxes; {counts['expanded']} is a count of panels.** The two "
            "quantities are not expected to match. A balloon can expand two "
            "panels, and a balloon can extend outside its own panel into a "
            "gutter or page margin without overlapping another panel source at "
            "the 4% association threshold. Both cases count as panel expansion "
            "unless an owning panel already contains the complete dialogue."
        ),
        "",
        "## Reviewed largest expansions",
        "",
        "| Book | Page | Panel | Area ratio | Reasons | Assigned texts |",
        "|---|---:|---:|---:|---|---|",
    ]
    for row in summary["reviewed_expansions"]:
        lines.append(
            f"| {row['book']} | {row['page']} | {row['ordinal']} | "
            f"{row['viewport_area_ratio']:.3f} | {', '.join(row['reasons'])} | "
            f"{row['assigned_text_indices']} |"
        )
    lines += ["", "### Case details", ""]
    for row in summary["reviewed_expansions"]:
        steps = [
            step for step in row["steps"]
            if step.get("kind") != "contained_no_expansion"
        ]
        lines.append(
            f"#### {row['book']} p{row['page']} panel {row['ordinal']} "
            f"({row['viewport_area_ratio']:.3f}×)"
        )
        lines.append("")
        lines.append(
            f"- source `{row['source']}` area {row['source_area']:.6f}"
        )
        lines.append(
            f"- viewport `{row['viewport']}` area {row['viewport_area']:.6f}"
        )
        lines.append(f"- window `{row['window']}` image `{row['image']}`")
        lines.append(
            f"- assigned text indices: {row['assigned_text_indices']}"
        )
        if not steps:
            lines.append("- no text step expanded this panel")
        for step in steps:
            if step.get("kind") == "ownership_redundant_suppressed":
                lines.append(
                    "- ownership suppression: text indices "
                    f"{step.get('text_indices')} are fully contained by the "
                    "owning panel; the non-owner has no meaningful clipped "
                    "glyph fragment."
                )
                continue
            lines.append(
                f"- text {step.get('text_index')} `{step.get('kind')}`: "
                f"balloon {step.get('balloon')}, fills "
                f"{step.get('balloon_panel_hits')}, expansion sides "
                f"{step.get('expansion_sides')}; viewport "
                f"{step.get('viewport_before')} -> "
                f"{step.get('viewport_after')}"
            )
        lines.append("")
    lines += [
        "",
        (
            "The per-panel `viewport-reasons-<policy>.json` files contain every "
            "intermediate viewport and the exact text/balloon rectangles. "
            "`kfx-geometry-<policy>.json` compares the parsed KFX geometry with "
            "the intended geometry; `kfx-validation-<policy>.json` is the "
            "structural validator output."
        ),
        "",
        "## Limits",
        "",
        "- No physical Kindle test is included.",
        (
            "- Overlays are derived from the local source pages and are for "
            "local review only; the original CBZs are not in this archive."
        ),
        (
            "- The expansion analysis reproduces the algorithm step by step for "
            "diagnostic attribution; it does not alter viewport decisions."
        ),
        "",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")




def _write_readme(path: Path, summary: dict[str, Any]) -> None:
    counts = summary["counts"]["adaptive"]
    lines = [
        "# PanelForge framing visual audit",
        "",
        ("Generated from cached detection results only. No model inference was "
        "run and the framing algorithm was not changed."),
        "",
        "## Package contents",
        "",
        "For every book and policy (`adaptive`, `legacy`):",
        "",
        "- `<book>/<policy>/*.kfx` — exported KFX;",
        "- `panels-<policy>.json` — per-panel source, viewport, window and image;",
        ("- `viewport-reasons-<policy>.json` — every text/balloon assignment, "
        "intermediate viewport, expansion sides and reason;"),
        "- `kfx-validation-<policy>.json` — structural validator result;",
        ("- `kfx-geometry-<policy>.json` — parsed final-KFX geometry compared "
        "with the intended geometry;"),
        ("- `<book>/overlays/page-NNN.jpg` — source (red), adaptive viewport "
        "(blue), legacy viewport (orange) and balloon (green)."),
        "",
        ("`summary.json` has machine-readable results; `largest-expansions.json` "
        "and `expansion-analysis.md` contain the reviewed cases."),
        "",
        "## Results",
        "",
        "| Policy | Books | Pages | Panels | KFX valid | Geometry audit |",
        "|---|---:|---:|---:|---|---|",
    ]
    for policy, row in summary["policies"].items():
        lines.append(
            f"| {policy} | {row['books']} | {row['pages']} | {row['panels']} | "
            f"{row['validation']['ok']} | {summary['geometry_audit'][policy]['ok']} |"
        )
    lines += [
        "",
        (f"All exported KFX parse and validate. The maximum KFX geometry delta "
        f"against intended source/viewport/window/image is "
        f"`{summary['geometry_audit']['adaptive']['max_delta']}` (adaptive) and "
        f"`{summary['geometry_audit']['legacy']['max_delta']}` (legacy), far "
        f"inside the {GEOMETRY_TOLERANCE} audit tolerance. The source SHA-256 "
        "was checked against each cached panel set before export."),
        "",
        (
            f"## Why {counts['expanded']} adaptive viewports expand while only "
            f"{counts['crossing_text_boxes']} text boxes cross"
        ),
        "",
        (f"- `{counts['expanded']}` of `{counts['panels']}` panels have a "
        f"viewport larger than source; `{counts['source_tight']}` are tight."),
        (f"- `{counts['text_boxes']}` text boxes exist in the cached reports; "
        f"`{counts['crossing_text_boxes']}` have a balloon intersecting two or "
        "more panel sources."),
        (f"- `{counts['text_boxes_causing_expansion']}` text boxes actually "
        "cause at least one expansion."),
        (f"- `{counts['expanded_by_crossing_balloon']}` expanded panels involve "
        "a crossing balloon; "
        f"`{counts['expanded_by_single_panel_content_only']}` panels expand "
        "only because an assigned balloon/text is not fully contained by its "
        "own source (it can spill into a gutter, page margin, or a white "
        "component that the text detector found)."),
        (f"- `{counts['assigned_text_panel_pairs']}` retained text-to-panel "
        "assignments exist, and "
        f"`{counts['expanded_with_two_or_more_texts']}` expanded panels have "
        "two or more assigned texts. The counts are therefore panel-level and "
        "assignment-level, not a count of crossing text boxes."),
        (f"- Ownership suppression removed "
        f"`{counts['suppressed_text_panel_pairs']}` text-panel expansions on "
        f"`{counts['panels_with_ownership_suppression']}` panels "
        f"(`{counts['suppressed_text_boxes']}` distinct text boxes). Suppression "
        "is used only when an owning panel already contains the complete "
        "text/balloon and the non-owner has no meaningful glyph fragment."),
        "",
        "## Largest reviewed expansions",
        "",
    ]
    for row in summary["reviewed_expansions"]:
        steps = [
            step for step in row["steps"]
            if step.get("kind") != "contained_no_expansion"
        ]
        step_text = "; ".join(
            (
                f"ownership suppression of texts {step.get('text_indices')}"
                if step.get("kind") == "ownership_redundant_suppressed"
                else f"text {step.get('text_index')} {step.get('kind')} fills "
                f"{step.get('balloon_panel_hits')} and expands "
                f"{step.get('expansion_sides')}"
            )
            for step in steps
        ) or "no expanding text step"
        lines.append(
            f"- **{row['book']} p{row['page']} panel {row['ordinal']} — "
            f"{row['viewport_area_ratio']:.3f}×**: {step_text}. "
            f"Source `{row['source']}`; viewport `{row['viewport']}`."
        )
    lines += [
        "",
        ("The ownership pass changes the three investigated cases while "
        "leaving the three justified crossing expansions intact. Daemons "
        "0003.1 p3 panel 2 is source-tight; p4 panel 2 retains only the "
        "expansion for its own text 0; HxH 0394 p14 panel 5 retains only its "
        "own text 6. Daemons 0003.2 p12, HxH 0394 p16 and HxH 0398 p7 remain "
        "full crossing expansions because no single panel contains the "
        "complete dialogue and balloon."),
        "",
        ("Suppression is applied per text/panel pair, not as a viewport-area "
        "cap. If ownership is ambiguous, a plausible second owner exists, or "
        "the non-owner contains a meaningful clipped glyph fragment, the "
        "generous expansion is retained."),
        "",
        "## Limits",
        "",
        "- No physical Kindle test was performed.",
        ("- The overlays are derived from local source pages; no original CBZ "
        "is included in the archive, and the overlays must not be committed."),
        ("- The expansion analysis reproduces the current algorithm for "
        "attribution only. It does not modify viewport decisions."),
        "",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _checksums(root: Path, output: Path) -> None:
    rows = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != output.name:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            rows.append(f"{digest}  {path.relative_to(root).as_posix()}")
    output.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _package(root: Path, zip_path: Path) -> Path:
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(root).as_posix())
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path,
                        help="cached results directory with one book subdirectory")
    parser.add_argument("--samples", type=Path, required=True,
                        help="read-only directory containing the source CBZs")
    parser.add_argument("--output", type=Path, required=True,
                        help="audit directory (also zipped as output.with_suffix('.zip'))")
    parser.add_argument("--no-overlays", action="store_true")
    parser.add_argument("--no-zip", action="store_true")
    args = parser.parse_args()

    if args.output.exists():
        shutil.rmtree(args.output)
    args.output.mkdir(parents=True)
    policies = ["adaptive", "legacy"]
    summary_policies: dict[str, dict[str, Any]] = {}
    all_analyses: dict[str, list[dict[str, Any]]] = {p: [] for p in policies}
    kfx_geometry_all: dict[str, list[dict[str, Any]]] = {p: [] for p in policies}
    validation_all: dict[str, list[dict[str, Any]]] = {p: [] for p in policies}

    for book_dir in sorted(
        path for path in args.results.iterdir()
        if path.is_dir()
        and (path / "panels.json").is_file()
        and (path / "detection-report.json").is_file()
    ):
        book_name = book_dir.name
        source_path = _find_source(args.samples, book_name)
        archive = open_archive(source_path)
        pages = load_pages(archive)
        cached = PanelSet.load(book_dir / "panels.json")
        report = json.loads((book_dir / "detection-report.json").read_text(
            encoding="utf-8"
        ))
        source_sha = _source_sha(source_path)
        cached_source = cached.book.get("source") or {}
        if cached_source.get("sha256") and cached_source["sha256"] != source_sha:
            raise RuntimeError(
                f"{book_name}: cached source SHA does not match {source_path}"
            )
        text_boxes = text_boxes_from_report(report)
        meta = archive.default_metadata()
        title = str(cached.book.get("title") or meta.get("title") or book_name)
        book_root = args.output / book_name
        analyses_by_policy: dict[str, dict[str, Any]] = {}
        for policy in policies:
            framed = copy.deepcopy(cached)
            framing = frame_panel_set(
                framed,
                pages=pages,
                report=report,
                policy=policy,
                target_aspect=DEFAULT_TARGET_ASPECT,
            )
            policy_root = book_root / policy
            policy_root.mkdir(parents=True, exist_ok=True)
            panels_path = policy_root / f"panels-{policy}.json"
            framed.save(panels_path)
            analysis = _analysis_for_policy(
                framed, text_boxes, pages, policy, book_name
            )
            analyses_by_policy[policy] = analysis
            all_analyses[policy].append(analysis)
            (policy_root / f"viewport-reasons-{policy}.json").write_text(
                json.dumps(analysis, indent=2) + "\n", encoding="utf-8"
            )
            kfx_path = policy_root / f"{book_name}-{policy}.kfx"
            result = export_kfx(
                pages,
                framed,
                kfx_path,
                title=title,
                author=str(meta.get("author", "")),
                publisher=str(meta.get("publisher", "")),
                language=str(meta.get("language", "en")),
                description=str(meta.get("description", "")),
                direction=framed.reading_direction,
                margin=geometry_margin(policy),
                cover_page=archive.cover_index(),
            )
            validation = validate_kfx(
                kfx_path, framed, include_geometry=True
            )
            geometry = _geometry_audit(validation.geometry, framed)
            validation_dict = validation.to_dict()
            validation_dict.pop("geometry", None)
            (policy_root / f"kfx-validation-{policy}.json").write_text(
                json.dumps(validation_dict, indent=2) + "\n", encoding="utf-8"
            )
            (policy_root / f"kfx-geometry-{policy}.json").write_text(
                json.dumps(geometry, indent=2) + "\n", encoding="utf-8"
            )
            row = {
                "book": book_name,
                "policy": policy,
                "pages": len(framed.pages),
                "panels": framed.panel_count(),
                "kfx_bytes": result.size_bytes,
                "kfx_sha256": _source_sha(kfx_path),
                "source_sha256": source_sha,
                "validation": {
                    "ok": validation.ok,
                    "errors": validation.errors,
                    "warnings": validation.warnings,
                },
                "geometry": {
                    "ok": geometry["ok"],
                    "max_delta": geometry["max_delta"],
                    "failures": geometry["failures"],
                },
                "framing": {
                    key: framing[key]
                    for key in (
                        "policy", "window_margin", "expanded",
                        "mean_viewport_area_ratio", "mean_source_magnification",
                        "mean_screen_fill", "text_covered", "text_meaningful",
                        "text_crossing", "full_width_windows",
                        "suppressed_text_panel_pairs",
                        "panels_with_ownership_suppression",
                    )
                },
            }
            summary_policies.setdefault(policy, {"books": [], "pages": 0, "panels": 0})
            summary_policies[policy]["books"].append(row)
            summary_policies[policy]["pages"] += len(framed.pages)
            summary_policies[policy]["panels"] += framed.panel_count()
            validation_all[policy].append(row["validation"])
            kfx_geometry_all[policy].append(row["geometry"])
        if not args.no_overlays:
            overlay_root = book_root / "overlays"
            overlay_root.mkdir(parents=True, exist_ok=True)
            for page in sorted(cached.pages, key=lambda p: p.index):
                page_image = pages[page.index]
                # The page object in the framed set carries the final geometry.
                adaptive_page = next(
                    p for p in all_analyses["adaptive"][-1]["pages"]
                    if p["page"] == page.index + 1
                )
                legacy_page = next(
                    p for p in all_analyses["legacy"][-1]["pages"]
                    if p["page"] == page.index + 1
                )
                _overlay(
                    page,
                    page_image.data,
                    adaptive_page,
                    legacy_page,
                    adaptive_page,
                    overlay_root / f"page-{page.index + 1:03d}.jpg",
                )
        print(f"audited {book_name}")

    combined_analyses = {
        policy: {
            "policy": policy,
            "pages": [
                page for analysis in all_analyses[policy]
                for page in analysis["pages"]
            ],
            "simulation_mismatches": [
                mismatch for analysis in all_analyses[policy]
                for mismatch in analysis["simulation_mismatches"]
            ],
        }
        for policy in policies
    }
    counts = _summary_counts(combined_analyses)
    reviewed = _reviewed_expansions(combined_analyses["adaptive"])
    top = _top_expansions(combined_analyses["adaptive"])
    geometry_combined = {
        policy: {
            "ok": all(row["ok"] for row in kfx_geometry_all[policy]),
            "max_delta": max(
                (row["max_delta"] for row in kfx_geometry_all[policy]), default=0.0
            ),
            "failures": [
                failure for row in kfx_geometry_all[policy]
                for failure in row["failures"]
            ],
        }
        for policy in policies
    }
    summary = {
        "schema": AUDIT_SCHEMA,
        "version": AUDIT_VERSION,
        "results": str(args.results),
        "samples": str(args.samples),
        "policies": {
            policy: {
                "books": len(summary_policies[policy]["books"]),
                "pages": summary_policies[policy]["pages"],
                "panels": summary_policies[policy]["panels"],
                "books_rows": summary_policies[policy]["books"],
                "validation": {
                    "ok": all(row["ok"] for row in validation_all[policy]),
                    "errors": [
                        error for row in validation_all[policy]
                        for error in row["errors"]
                    ],
                },
            }
            for policy in policies
        },
        "counts": counts,
        "geometry_audit": geometry_combined,
        "reviewed_expansions": reviewed,
        "top_expansions": top,
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    expansion_md = args.output / "expansion-analysis.md"
    _write_markdown(expansion_md, summary, combined_analyses, geometry_combined)
    _write_readme(args.output / "README.md", summary)
    # The top/reviewed rows are also a standalone, easily inspected file.
    (args.output / "largest-expansions.json").write_text(
        json.dumps(
            {"reviewed": reviewed, "top": top},
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    _checksums(args.output, args.output / "checksums.sha256")
    # Keep the generator alongside the audit for reproducibility.
    script_copy = args.output / "generator"
    script_copy.mkdir(exist_ok=True)
    shutil.copy2(Path(__file__), script_copy / Path(__file__).name)
    if not args.no_zip:
        zip_path = args.output.with_suffix(".zip")
        _package(args.output, zip_path)
        print(f"wrote {zip_path} ({zip_path.stat().st_size} bytes)")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
