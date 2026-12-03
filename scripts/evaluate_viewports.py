#!/usr/bin/env python3
"""Evaluate viewport containment and expansion against local annotations.

Usage:
    python scripts/evaluate_viewports.py annotations-hybrid.json results-yolo26 results-hybrid
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


def _contains(viewport: dict, content: list[float], tolerance: float = 0.01) -> bool:
    vx, vy, vw, vh = (float(viewport[k]) for k in ("x", "y", "w", "h"))
    x, y, w, h = content
    return (
        vx <= x + tolerance
        and vy <= y + tolerance
        and vx + vw >= x + w - tolerance
        and vy + vh >= y + h - tolerance
    )


def evaluate(annotations: Path, results: Path) -> dict:
    data = json.loads(annotations.read_text(encoding="utf-8"))
    rows = []
    for entry in data["pages"]:
        panels_path = results / entry["book"] / "panels.json"
        if not panels_path.is_file():
            continue
        panel_set = json.loads(panels_path.read_text(encoding="utf-8"))
        page = panel_set["pages"][entry["page"] - 1]
        viewports = [
            panel.get("viewport") or panel["source"] for panel in page["panels"]
        ]
        ratios = [
            (viewport["w"] * viewport["h"])
            / max(panel["source"]["w"] * panel["source"]["h"], 1e-9)
            for panel, viewport in zip(page["panels"], viewports, strict=True)
        ]
        required = entry.get("required_content", [])
        contained = sum(
            1 for content in required if any(_contains(v, content) for v in viewports)
        )
        rows.append(
            {
                "book": entry["book"],
                "page": entry["page"],
                "panels": len(page["panels"]),
                "required_content": len(required),
                "content_contained": contained,
                "mean_area_ratio": round(statistics.mean(ratios), 3) if ratios else 0.0,
                "max_area_ratio": round(max(ratios), 3) if ratios else 0.0,
                "viewports_over_2x": sum(1 for ratio in ratios if ratio > 2.0),
            }
        )
    required = sum(row["required_content"] for row in rows)
    contained = sum(row["content_contained"] for row in rows)
    all_ratios = [row["mean_area_ratio"] for row in rows if row["mean_area_ratio"]]
    return {
        "pages": rows,
        "totals": {
            "required_content": required,
            "contained": contained,
            "containment": round(contained / required, 3) if required else 1.0,
            "mean_area_ratio": round(statistics.mean(all_ratios), 3) if all_ratios else 0.0,
            "viewports_over_2x": sum(row["viewports_over_2x"] for row in rows),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("annotations", type=Path)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = {str(path): evaluate(args.annotations, path) for path in args.results}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for name, item in report.items():
            print(f"\n{name}")
            print("book | page | panels | required | contained | mean ratio | max ratio | >2x")
            for row in item["pages"]:
                print(
                    f"{row['book'][:38]:38} | {row['page']:>3} | {row['panels']:>3} | "
                    f"{row['required_content']:>3} | {row['content_contained']:>3} | "
                    f"{row['mean_area_ratio']:>5.2f} | {row['max_area_ratio']:>5.2f} | "
                    f"{row['viewports_over_2x']}"
                )
            totals = item["totals"]
            print(
                f"TOTAL content {totals['contained']}/{totals['required_content']} "
                f"({totals['containment']}), mean area ratio {totals['mean_area_ratio']}, "
                f"viewports >2x {totals['viewports_over_2x']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
