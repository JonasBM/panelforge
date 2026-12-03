#!/usr/bin/env python3
"""Compare detected panels against local, manually annotated pages.

The annotations and source images stay outside the repository (they may be
copyrighted). Usage:

    python scripts/evaluate_annotations.py annotations.json results-dir
    python scripts/evaluate_annotations.py annotations.json before-dir after-dir

``results-dir`` contains one subdirectory per book with ``panels.json``.
"""

from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path
from typing import Any

IOU_MATCH = 0.50
IOU_OVERLAP = 0.25


def _rects(panels: list[dict[str, Any]]) -> list[tuple[float, float, float, float]]:
    out = []
    for panel in panels:
        source = panel.get("source") or {}
        out.append(
            (
                float(source.get("x", 0.0)),
                float(source.get("y", 0.0)),
                float(source.get("w", 0.0)),
                float(source.get("h", 0.0)),
            )
        )
    return out


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _center_inside(box: tuple[float, ...], point: tuple[float, float]) -> bool:
    x, y = point
    return box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3]


def _contains(outer: tuple[float, ...], inner: tuple[float, ...]) -> bool:
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and outer[0] + outer[2] >= inner[0] + inner[2]
        and outer[1] + outer[3] >= inner[1] + inner[3]
    )


def evaluate_page(expected: list[tuple[float, ...]], detected: list[dict[str, Any]]) -> dict:
    got = _rects(detected)
    ordinals = [int(p.get("ordinal", i + 1)) for i, p in enumerate(detected)]
    ious: list[list[float]] = [[_iou(e, g) for g in got] for e in expected]
    matched = 0
    matched_iou: list[float] = []
    assigned: list[tuple[int, int]] = []
    for ei, row in enumerate(ious):
        best = max(range(len(row)), key=lambda gi: row[gi]) if row else None
        if best is not None and row[best] >= IOU_MATCH:
            matched += 1
            matched_iou.append(row[best])
            assigned.append((ei, best))
    missed = len(expected) - matched

    merged = 0
    for box in got:
        centers = [
            (e[0] + e[2] / 2, e[1] + e[3] / 2)
            for e in expected
            if _center_inside(box, (e[0] + e[2] / 2, e[1] + e[3] / 2))
        ]
        if len(centers) >= 2 or sum(1 for e in expected if _contains(box, e) and _iou(box, e) >= IOU_OVERLAP) >= 2:
            merged += 1

    split = 0
    for expected_box in expected:
        covering = 0
        for got_box in got:
            cx, cy = got_box[0] + got_box[2] / 2, got_box[1] + got_box[3] / 2
            inside = _center_inside(expected_box, (cx, cy))
            overlap = _iou(expected_box, got_box)
            if inside and overlap >= IOU_OVERLAP:
                covering += 1
        if covering >= 2:
            split += 1

    order_pairs = 0
    order_ok = 0
    assigned.sort()
    for (_, ga), (_, gb) in itertools.pairwise(assigned):
        order_pairs += 1
        if ordinals[gb] > ordinals[ga]:
            order_ok += 1
    matched_got = {gi for _, gi in assigned}
    false_positives = len(got) - len(matched_got)
    precision = matched / len(got) if got else (1.0 if not expected else 0.0)
    recall = matched / len(expected) if expected else 1.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    return {
        "expected": len(expected),
        "detected": len(got),
        "matched": matched,
        "false_positives": false_positives,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "merged": merged,
        "split": split,
        "missed": missed,
        "mean_iou": round(sum(matched_iou) / len(matched_iou), 3) if matched_iou else 0.0,
        "order_accuracy": round(order_ok / order_pairs, 3) if order_pairs else 1.0,
    }


def evaluate(annotations: Path, results: Path, split: str | None = None) -> list[dict]:
    data = json.loads(annotations.read_text(encoding="utf-8"))
    rows = []
    for entry in data["pages"]:
        if split is not None and entry.get("split") != split:
            continue
        panels_path = results / entry["book"] / "panels.json"
        if not panels_path.is_file():
            rows.append({"book": entry["book"], "page": entry["page"], "error": "missing"})
            continue
        panel_set = json.loads(panels_path.read_text(encoding="utf-8"))
        page = panel_set["pages"][entry["page"] - 1]
        expected = [tuple(float(v) for v in rect) for rect in entry["panels"]]
        row = {
            "book": entry["book"],
            "page": entry["page"],
            **evaluate_page(expected, page.get("panels", [])),
        }
        rows.append(row)
    return rows


def _totals(rows: list[dict]) -> dict:
    keys = (
        "expected", "detected", "matched", "false_positives", "merged", "split",
        "missed",
    )
    totals = {key: sum(row.get(key, 0) for row in rows) for key in keys}
    ious = [row["mean_iou"] for row in rows if row.get("mean_iou")]
    totals["mean_iou"] = round(sum(ious) / len(ious), 3) if ious else 0.0
    totals["recall"] = (
        round(totals["matched"] / totals["expected"], 3) if totals["expected"] else 0.0
    )
    totals["precision"] = (
        round(totals["matched"] / totals["detected"], 3)
        if totals["detected"]
        else (1.0 if not totals["expected"] else 0.0)
    )
    totals["f1"] = (
        round(
            2 * totals["precision"] * totals["recall"]
            / (totals["precision"] + totals["recall"]),
            3,
        )
        if totals["precision"] + totals["recall"]
        else 0.0
    )
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("annotations", type=Path)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("--split", help="only evaluate entries with this split label")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = {}
    for results in args.results:
        rows = evaluate(args.annotations, results, args.split)
        report[str(results)] = {"pages": rows, "totals": _totals(rows)}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for name, item in report.items():
            print(f"\n{name}")
            print(f"{'book':42} {'pg':>3} {'exp':>3} {'det':>3} {'match':>5} "
                  f"{'FP':>3} {'P':>5} {'R':>5} {'F1':>5} {'merge':>5} "
                  f"{'split':>5} {'miss':>4} {'IoU':>5} {'order':>5}")
            for row in item["pages"]:
                if row.get("error"):
                    print(f"{row['book'][:42]:42} {row['page']:>3}  {row['error']}")
                    continue
                print(
                    f"{row['book'][:42]:42} {row['page']:>3} {row['expected']:>3} "
                    f"{row['detected']:>3} {row['matched']:>5} "
                    f"{row['false_positives']:>3} {row['precision']:>5.2f} "
                    f"{row['recall']:>5.2f} {row['f1']:>5.2f} {row['merged']:>5} "
                    f"{row['split']:>5} {row['missed']:>4} {row['mean_iou']:>5.2f} "
                    f"{row['order_accuracy']:>5.2f}"
                )
            totals = item["totals"]
            print(
                f"TOTAL matched {totals['matched']}/{totals['expected']} "
                f"(recall {totals['recall']}, precision {totals['precision']}, "
                f"F1 {totals['f1']}), false positives {totals['false_positives']}, "
                f"merged {totals['merged']}, split {totals['split']}, "
                f"missed {totals['missed']}, mean IoU {totals['mean_iou']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
