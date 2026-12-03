#!/usr/bin/env python3
"""Benchmark ONNX Runtime CPU and NCNN CPU/Vulkan model inference.

The ONNX CPU run is the reference. Both engines use the same letterbox
preprocessing, raw detection head, NMS and coordinate mapping, so a backend
should produce the same page panel counts and boxes. Metrics are written to
JSON and Markdown; no page images or model weights are copied.

Example:
    panelforge ... (CLI is preferred for a single conversion)
    python scripts/benchmark_inference.py /path/to/samples \
        --model-dir /models/panelforge-panel-yolo26n \
        --output /tmp/panelforge-benchmark \
        --backends onnx-cpu,ncnn-cpu,ncnn-vulkan --direction rtl
"""

from __future__ import annotations

import argparse
import json
import resource
import time
from pathlib import Path
from typing import Any

from panelforge.cbz import open_archive
from panelforge.detection.model import ModelDetector
from panelforge.imaging import load_pages

BACKENDS = ("onnx-cpu", "ncnn-cpu", "ncnn-vulkan")


def _boxes(page: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    return [
        (p["source"]["x"], p["source"]["y"], p["source"]["w"], p["source"]["h"])
        for p in page["panels"]
    ]


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _compare(reference: list[dict], candidate: list[dict]) -> dict[str, Any]:
    if len(reference) != len(candidate):
        return {
            "counts_equal": False,
            "reference_panels": sum(len(p["panels"]) for p in reference),
            "candidate_panels": sum(len(p["panels"]) for p in candidate),
            "matched": 0,
            "min_iou": 0.0,
            "mean_iou": 0.0,
            "max_coordinate_delta": None,
            "order_equal": False,
        }
    ious: list[float] = []
    deltas: list[float] = []
    order_equal = True
    counts_equal = True
    for ref, cand in zip(reference, candidate, strict=True):
        ref_panels, cand_panels = ref["panels"], cand["panels"]
        if len(ref_panels) != len(cand_panels):
            counts_equal = False
            continue
        ref_boxes = [_boxes({"panels": [p]})[0] for p in ref_panels]
        cand_boxes = [_boxes({"panels": [p]})[0] for p in cand_panels]
        matched_ordinals: list[int] = []
        for ref_box in ref_boxes:
            scores = [_iou(ref_box, box) for box in cand_boxes]
            if not scores:
                counts_equal = False
                break
            index = max(range(len(scores)), key=lambda i: scores[i])
            ious.append(scores[index])
            deltas.extend(abs(a - b) for a, b in zip(ref_box, cand_boxes[index], strict=True))
            matched_ordinals.append(int(cand_panels[index]["ordinal"]))
        if matched_ordinals != sorted(matched_ordinals):
            order_equal = False
    return {
        "counts_equal": counts_equal,
        "reference_panels": sum(len(p["panels"]) for p in reference),
        "candidate_panels": sum(len(p["panels"]) for p in candidate),
        "matched": len(ious),
        "min_iou": round(min(ious), 5) if ious else 0.0,
        "mean_iou": round(sum(ious) / len(ious), 5) if ious else 0.0,
        "max_coordinate_delta": round(max(deltas), 6) if deltas else 0.0,
        "order_equal": order_equal,
    }


def _input_files(inputs: list[Path]) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        if item.is_dir():
            files.extend(sorted(p for p in item.rglob("*") if p.suffix.casefold() in {".cbz", ".zip"}))
        elif item.is_file():
            files.append(item)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--model-dir", type=Path,
                        help="model directory (default: PANELFORGE_MODEL_DIR or /models)")
    parser.add_argument("--output", type=Path, default=Path("inference-benchmark"))
    parser.add_argument("--backends", default="onnx-cpu,ncnn-cpu,ncnn-vulkan")
    parser.add_argument("--direction", choices=["ltr", "rtl"], default="rtl")
    parser.add_argument("--limit-pages", type=int, default=0)
    parser.add_argument("--inference-device", type=int)
    parser.add_argument("--allow-software-vulkan", action="store_true")
    parser.add_argument("--no-fallback", action="store_true",
                        help="fail instead of falling back to CPU")
    args = parser.parse_args()

    requested = [b.strip() for b in args.backends.split(",") if b.strip()]
    if "onnx-cpu" not in requested:
        requested.insert(0, "onnx-cpu")
    files = _input_files(args.inputs)
    if not files:
        print("no CBZ/ZIP files found")
        return 1
    args.output.mkdir(parents=True, exist_ok=True)
    started_all = time.time()
    results: dict[str, list[dict[str, Any]]] = {}
    selections: dict[str, Any] = {}
    pages_by_book: dict[str, list] = {}
    for path in files:
        archive = open_archive(path)
        pages = load_pages(archive)
        if args.limit_pages:
            pages = pages[: args.limit_pages]
        pages_by_book[path.name] = pages

    for backend in requested:
        detections: list[dict[str, Any]] = []
        try:
            detector = ModelDetector(
                model_dir=str(args.model_dir) if args.model_dir else None,
                backend=backend,
                device_index=args.inference_device,
                allow_software_vulkan=args.allow_software_vulkan,
                fallback_cpu=not args.no_fallback,
            )
            selections[backend] = {
                "requested": backend,
                "resolved": detector.choice.resolved,
                "device": detector.choice.device,
                "fallback_reason": detector.choice.fallback_reason,
                "model": detector.spec.metadata(
                    backend=detector.choice.resolved,
                    device=detector.choice.device,
                    settings={},
                ),
            }
        except Exception as exc:
            results[backend] = [{"error": str(exc)}]
            selections[backend] = {"requested": backend, "error": str(exc)}
            continue
        for path in files:
            start = time.time()
            try:
                outcome = detector.detect(
                    pages_by_book[path.name],
                    direction=args.direction,
                    metadata={"title": path.stem},
                )
                elapsed = time.time() - start
                page_docs = [page.to_dict() for page in outcome.panel_set.pages]
                detections.append(
                    {
                        "book": path.name,
                        "pages": len(page_docs),
                        "panels": outcome.panel_set.panel_count(),
                        "seconds": round(elapsed, 3),
                        "ms_per_page": round(elapsed * 1000 / max(1, len(page_docs)), 2),
                        "review_pages": outcome.pages_requiring_review,
                        "page_docs": page_docs,
                    }
                )
            except Exception as exc:
                detections.append({"book": path.name, "error": str(exc)})
        results[backend] = detections

    reference = results.get("onnx-cpu", [])
    parity: dict[str, Any] = {}
    for backend, entries in results.items():
        if backend == "onnx-cpu":
            continue
        comparisons = []
        if len(entries) != len(reference):
            comparisons.append({"error": "backend produced a different number of books"})
        else:
            for ref, cand in zip(reference, entries, strict=True):
                if "page_docs" not in ref or "page_docs" not in cand:
                    comparisons.append({"book": ref.get("book"), "error": "missing pages"})
                    continue
                comparisons.append(
                    {
                        "book": ref.get("book"),
                        **_compare(ref["page_docs"], cand["page_docs"]),
                    }
                )
        parity[backend] = comparisons

    report = {
        "schema": "panelforge.inference-benchmark",
        "version": 1,
        "direction": args.direction,
        "files": [p.name for p in files],
        "backends": selections,
        "results": {
            backend: [
                {k: v for k, v in entry.items() if k != "page_docs"}
                for entry in entries
            ]
            for backend, entries in results.items()
        },
        "parity_vs_onnx_cpu": parity,
        "process_max_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "elapsed_seconds": round(time.time() - started_all, 2),
    }
    (args.output / "benchmark.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    lines = ["# Inference benchmark", ""]
    for backend, selection in selections.items():
        device = selection.get("device")
        lines.append(
            f"- **{backend}** → `{selection.get('resolved', 'error')}`"
            + (f" on {device.get('name')} (#{device.get('index')})" if device else " on CPU")
            + (f"; fallback: {selection.get('fallback_reason')}" if selection.get("fallback_reason") else "")
        )
    lines += ["", "| Backend | Books | Pages | Panels | Seconds | ms/page |", "|---|---:|---:|---:|---:|---:|"]
    for backend, entries in results.items():
        good = [e for e in entries if "error" not in e]
        pages = sum(e.get("pages", 0) for e in good)
        panels = sum(e.get("panels", 0) for e in good)
        seconds = sum(e.get("seconds", 0) for e in good)
        lines.append(
            f"| {backend} | {len(good)} | {pages} | {panels} | {seconds:.2f} | "
            f"{round(seconds * 1000 / max(1, pages), 2)} |"
        )
    if parity:
        lines += ["", "Parity vs ONNX CPU:", "", "| Backend | Book | Counts | Order | Mean IoU | Min IoU | Max coord Δ |", "|---|---|---|---|---:|---:|---:|"]
        for backend, comparisons in parity.items():
            for item in comparisons:
                if item.get("error"):
                    lines.append(f"| {backend} | {item.get('book', '?')} | error | | | | |")
                else:
                    lines.append(
                        f"| {backend} | {item['book']} | {item['counts_equal']} | "
                        f"{item['order_equal']} | {item['mean_iou']} | {item['min_iou']} | "
                        f"{item['max_coordinate_delta']} |"
                    )
    lines += ["", f"Peak process RSS: {report['process_max_rss_mib']} MiB", ""]
    (args.output / "benchmark.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
