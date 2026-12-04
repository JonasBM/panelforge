#!/usr/bin/env python3
"""Compare adaptive and legacy Guided View framing on cached detection results.

The source CBZs are read-only and may contain copyrighted material; nothing is
copied into the repository. Detection is not rerun: this script loads cached
``panels.json``/``detection-report.json`` output and frames the existing panel
sources using cached model text boxes.

Example:

    python scripts/evaluate_framing.py ~/panelforge-test/results-editor-rc \
        --samples ~/panelforge-test/samples --output ~/panelforge-test/results-framing

Metrics:

* ``area`` — mean viewport area / source area. 1.0 is source-tight.
* ``expanded`` — automatic panels with any content-required expansion.
* ``covered`` — meaningful text boxes whose balloon is inside a viewport.
* ``crossing`` — meaningful text boxes intersecting two or more panel sources.
* ``fill`` — mean fraction of a target-aspect screen occupied by the
  aspect-preserving zoom window. It is bounded by the panel aspect and is not
  a reason to enlarge a viewport.
* ``full-width`` — windows that reach the full display width.
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any

from panelforge.cbz import open_archive
from panelforge.detection.framing import (
    DEFAULT_TARGET_ASPECT,
    FRAMING_POLICIES,
    frame_panel_set,
)
from panelforge.imaging import load_pages
from panelforge.models import PanelSet


def _find_source(samples: Path, book_name: str) -> Path | None:
    matches = [
        path for path in samples.rglob("*.cbz")
        if path.stem == book_name or path.name == f"{book_name}.cbz"
    ]
    return matches[0] if matches else None


def _totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    panels = sum(row["panels"] for row in rows)
    source_area = sum(row["source_area"] for row in rows)
    viewport_area = sum(row["viewport_area"] for row in rows)
    screen_fill = sum(row["screen_fill_sum"] for row in rows)
    magnification = sum(
        row["mean_source_magnification"] * row["panels"] for row in rows
    )
    meaningful = sum(row["text_meaningful"] for row in rows)
    covered = sum(row["text_covered"] for row in rows)
    return {
        "books": len(rows),
        "panels": panels,
        "mean_viewport_area_ratio": (
            round(viewport_area / source_area, 4) if source_area else 0.0
        ),
        "mean_screen_fill": round(screen_fill / panels, 4) if panels else 0.0,
        "mean_source_magnification": (
            round(magnification / panels, 4) if panels else 0.0
        ),
        "expanded": sum(row["expanded"] for row in rows),
        "text_meaningful": meaningful,
        "text_covered": covered,
        "text_uncovered": sum(row["text_uncovered"] for row in rows),
        "text_coverage": (
            round(covered / meaningful, 4) if meaningful else 1.0
        ),
        "text_crossing": sum(row["text_crossing"] for row in rows),
        "full_width_windows": sum(row["full_width_windows"] for row in rows),
        "full_width_sources": sum(row["full_width_sources"] for row in rows),
        "full_width_source_windows": sum(
            row["full_width_source_windows"] for row in rows
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "results", type=Path,
        help="directory containing one subdirectory per book with panels.json",
    )
    parser.add_argument(
        "--samples", type=Path,
        help="directory to search recursively for the matching source CBZ; "
             "without it the text-box padding fallback is used",
    )
    parser.add_argument(
        "--policies", default="adaptive,legacy",
        help="comma-separated policies to compare (default: adaptive,legacy)",
    )
    parser.add_argument("--target-aspect", type=float, default=DEFAULT_TARGET_ASPECT)
    parser.add_argument(
        "--output", type=Path,
        help="write framing-<policy>.json and summary.json/md here",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    policies = [p.strip() for p in args.policies.split(",") if p.strip()]
    unknown = sorted(set(policies) - FRAMING_POLICIES)
    if unknown:
        parser.error(f"unknown policy: {', '.join(unknown)}")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)

    by_policy: dict[str, list[dict[str, Any]]] = {p: [] for p in policies}
    for book_dir in sorted(args.results.iterdir()):
        panels_path = book_dir / "panels.json"
        report_path = book_dir / "detection-report.json"
        if not book_dir.is_dir() or not panels_path.is_file() or not report_path.is_file():
            continue
        panel_set = PanelSet.load(panels_path)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        source = _find_source(args.samples, book_dir.name) if args.samples else None
        pages = load_pages(open_archive(source)) if source is not None else None
        for policy in policies:
            framed = copy.deepcopy(panel_set)
            framing = frame_panel_set(
                framed,
                pages=pages,
                report=report,
                policy=policy,
                target_aspect=args.target_aspect,
            )
            row = {
                "book": book_dir.name,
                "policy": policy,
                "source_found": source is not None,
                **{k: framing[k] for k in (
                    "panels", "source_area", "viewport_area",
                    "mean_viewport_area_ratio", "expanded", "mean_screen_fill",
                    "mean_source_magnification", "screen_fill_sum",
                    "text_meaningful", "text_crossing",
                    "text_covered", "text_uncovered", "full_width_windows",
                    "full_width_sources", "full_width_source_windows",
                )},
            }
            # Recompute the aggregate screen-fill sum from this book's pages so
            # totals are panel-weighted across books.
            row["screen_fill_sum"] = sum(
                page["mean_screen_fill"] * page["panels"]
                for page in framing["pages"]
            )
            by_policy[policy].append(row)
            if args.output:
                policy_dir = args.output / book_dir.name
                policy_dir.mkdir(parents=True, exist_ok=True)
                (policy_dir / f"framing-{policy}.json").write_text(
                    json.dumps(framing, indent=2) + "\n", encoding="utf-8"
                )

    summary = {
        "schema": "panelforge.framing-evaluation",
        "version": 1,
        "target_aspect": args.target_aspect,
        "results": str(args.results),
        "samples": str(args.samples) if args.samples else None,
        "policies": {
            policy: {"books": rows, "totals": _totals(rows)}
            for policy, rows in by_policy.items()
            if rows
        },
    }
    if args.output:
        (args.output / "summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        lines = [
            "# Framing evaluation",
            "",
            f"Target display aspect: {args.target_aspect}. Cached detection only.",
            "",
            (
                "| Policy | Panels | Area ratio | Magnification | Expanded | "
                "Text coverage | Screen fill | Full-width windows |"
            ),
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for policy, item in summary["policies"].items():
            t = item["totals"]
            lines.append(
                f"| {policy} | {t['panels']} | {t['mean_viewport_area_ratio']} | "
                f"{t['mean_source_magnification']} | {t['expanded']} | "
                f"{t['text_covered']}/{t['text_meaningful']} "
                f"({t['text_coverage']}) | {t['mean_screen_fill']} | "
                f"{t['full_width_windows']} |"
            )
        (args.output / "summary.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"{'policy':10} {'books':>5} {'panels':>6} {'area':>6} {'mag':>5} "
              f"{'exp':>4} {'text':>11} {'fill':>6} {'fw':>4}")
        for policy, item in summary["policies"].items():
            t = item["totals"]
            print(
                f"{policy:10} {t['books']:>5} {t['panels']:>6} "
                f"{t['mean_viewport_area_ratio']:>6.3f} "
                f"{t['mean_source_magnification']:>5.3f} {t['expanded']:>4} "
                f"{t['text_covered']:>5}/{t['text_meaningful']:<5} "
                f"{t['mean_screen_fill']:>6.3f} {t['full_width_windows']:>4}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
