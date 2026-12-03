#!/usr/bin/env python3
"""Benchmark whole-page vs localized YOLO26 inference.

The model has a fixed 640x640 input. Localized crops are upscaled into that
input, so a crop gives the network more pixels per panel without changing the
trained weights. This script measures whether the extra passes recover panels
the whole-page pass missed, and how many duplicate/novel candidates they add.
It does not merge the passes into a detector.

Usage:
    python scripts/benchmark_multipass.py samples/ --output out/ \
        --annotations ~/panelforge-test/eval/annotations-multipass.json
"""

from __future__ import annotations

import argparse
import io
import json
import time
from pathlib import Path

from PIL import Image

from panelforge.cbz import open_archive
from panelforge.detection.inference import (
    choose_backend,
    decode_proposals,
    load_model,
    preprocess,
)
from panelforge.imaging import load_pages


def _iou(a: dict[str, float], b: dict[str, float]) -> float:
    ix0 = max(a["x"], b["x"])
    iy0 = max(a["y"], b["y"])
    ix1 = min(a["x"] + a["w"], b["x"] + b["w"])
    iy1 = min(a["y"] + a["h"], b["y"] + b["h"])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    union = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / union if union > 0 else 0.0


def _run(backend, spec, image: Image.Image, origin: tuple[int, int], page: tuple[int, int]) -> list[dict[str, float]]:
    width, height = page
    x0, y0 = origin
    pre = preprocess(image, spec.input_size)
    decoded = decode_proposals(backend.infer(pre), spec, pre)
    tw, th = image.size
    out = []
    for record in decoded["panels"]:
        out.append(
            {
                "x": (x0 + record["x"] * tw) / width,
                "y": (y0 + record["y"] * th) / height,
                "w": record["w"] * tw / width,
                "h": record["h"] * th / height,
                "confidence": float(record["confidence"]),
            }
        )
    return out


def _annotations(path: Path | None) -> dict[tuple[str, int], list[list[float]]]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        (entry["book"], int(entry["page"])): entry.get("panels", [])
        for entry in data.get("pages", [])
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tiles", type=int, default=2, help="NxN localized passes")
    parser.add_argument("--overlap", type=float, default=0.10)
    parser.add_argument("--annotations", type=Path)
    parser.add_argument("--backend", default="onnx-cpu")
    args = parser.parse_args()
    annotations = _annotations(args.annotations)
    spec = load_model()
    backend = choose_backend(spec, args.backend).backend
    args.output.mkdir(parents=True, exist_ok=True)

    books = []
    for input_path in args.inputs:
        paths = sorted(input_path.glob("*.cbz")) if input_path.is_dir() else [input_path]
        books.extend(paths)

    books_report = []
    total_seconds = 0.0
    for cbz in books:
        pages = load_pages(open_archive(cbz))
        book = {
            "book": cbz.stem,
            "pages": len(pages),
            "whole": 0,
            "localized_unique": 0,
            "novel_vs_whole": 0,
            "duplicates": 0,
            "seconds": 0.0,
            "annotated": [],
        }
        for index, page in enumerate(pages):
            image = Image.open(io.BytesIO(page.data)).convert("RGB")
            width, height = image.size
            started = time.time()
            whole = _run(backend, spec, image, (0, 0), (width, height))
            tile_records: list[dict[str, float]] = []
            n = max(1, args.tiles)
            for ty in range(n):
                for tx in range(n):
                    left = max(0.0, tx / n - args.overlap)
                    right = min(1.0, (tx + 1) / n + args.overlap)
                    top = max(0.0, ty / n - args.overlap)
                    bottom = min(1.0, (ty + 1) / n + args.overlap)
                    box = (
                        int(left * width),
                        int(top * height),
                        int(right * width),
                        int(bottom * height),
                    )
                    tile_records.extend(
                        _run(backend, spec, image.crop(box), (box[0], box[1]), (width, height))
                    )
            unique: list[dict[str, float]] = []
            duplicates = 0
            for record in sorted(tile_records, key=lambda r: -r["confidence"]):
                if any(_iou(record, other) >= 0.50 for other in unique):
                    duplicates += 1
                else:
                    unique.append(record)
            novel = [
                record for record in unique
                if not any(_iou(record, other) >= 0.40 for other in whole)
            ]
            book["whole"] += len(whole)
            book["localized_unique"] += len(unique)
            book["novel_vs_whole"] += len(novel)
            book["duplicates"] += duplicates
            book["seconds"] += time.time() - started
            expected = annotations.get((cbz.stem, index + 1))
            if expected is not None:
                gt = [
                    {"x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3]}
                    for rect in expected
                ]
                whole_hit = sum(
                    1 for rect in gt if any(_iou(rect, item) >= 0.50 for item in whole)
                )
                union_hit = sum(
                    1 for rect in gt
                    if any(_iou(rect, item) >= 0.50 for item in whole + unique)
                )
                false_novel = sum(
                    1 for item in novel
                    if not any(_iou(item, rect) >= 0.50 for rect in gt)
                )
                book["annotated"].append(
                    {
                        "page": index + 1,
                        "expected": len(gt),
                        "whole_hit": whole_hit,
                        "union_hit": union_hit,
                        "novel": len(novel),
                        "false_novel": false_novel,
                    }
                )
        total_seconds += book["seconds"]
        print(
            f"{book['book']}: whole {book['whole']} localized_unique "
            f"{book['localized_unique']} novel {book['novel_vs_whole']} "
            f"duplicates {book['duplicates']} {book['seconds']:.1f}s",
            flush=True,
        )
        books_report.append(book)

    report = {
        "schema": "panelforge.multipass-benchmark",
        "version": 1,
        "model": {
            "id": spec.id,
            "version": spec.version,
            "input_size": spec.input_size,
            "backend": args.backend,
        },
        "tiles": args.tiles,
        "overlap": args.overlap,
        "books": books_report,
        "totals": {
            "pages": sum(book["pages"] for book in books_report),
            "whole": sum(book["whole"] for book in books_report),
            "localized_unique": sum(book["localized_unique"] for book in books_report),
            "novel_vs_whole": sum(book["novel_vs_whole"] for book in books_report),
            "duplicates": sum(book["duplicates"] for book in books_report),
            "seconds": round(total_seconds, 3),
        },
    }
    (args.output / "multipass-benchmark.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    rows = [
        "# Multi-pass inference benchmark",
        "",
        (
            f"Fixed {spec.input_size}px input, {args.tiles}x{args.tiles} localized "
            f"passes with {int(args.overlap * 100)}% overlap, {args.backend}."
        ),
        "",
        "| Book | Pages | Whole | Localized unique | Novel | Duplicates | Seconds |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for book in books_report:
        rows.append(
            f"| {book['book']} | {book['pages']} | {book['whole']} | "
            f"{book['localized_unique']} | {book['novel_vs_whole']} | "
            f"{book['duplicates']} | {book['seconds']:.1f} |"
        )
    totals = report["totals"]
    rows.extend(
        [
            "",
            (
                f"Totals: {totals['pages']} pages, {totals['whole']} whole-page panels, "
                f"{totals['localized_unique']} localized unique candidates, "
                f"{totals['novel_vs_whole']} novel vs whole, "
                f"{totals['duplicates']} duplicates."
            ),
            "",
            "Annotated-page recall (whole vs whole+localized union) and false novel candidates:",
            "",
            "| Book | Page | Expected | Whole hit | Union hit | Novel | False novel |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for book in books_report:
        for row in book["annotated"]:
            rows.append(
                f"| {book['book']} | {row['page']} | {row['expected']} | "
                f"{row['whole_hit']} | {row['union_hit']} | {row['novel']} | "
                f"{row['false_novel']} |"
            )
    (args.output / "multipass-benchmark.md").write_text(
        "\n".join(rows) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
