#!/usr/bin/env python3
"""Run automatic detection (and optionally KFX export) over a directory of CBZs.

Use this on the real Hunter x Hunter / Daemons samples when they are available
locally. It never copies or commits the archives; all outputs go to the chosen
directory.

Example:

    python scripts/evaluate_samples.py /path/to/samples /path/to/out --convert

Outputs per archive:
    <stem>/panels.json
    <stem>/detection-report.json
    <stem>/previews/*.png
    <stem>/<stem>.kfx          (with --convert)
    summary.json
    summary.md
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from panelforge.errors import PanelForgeError
from panelforge.pipeline import detect_panels, export, write_previews


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path, help="directory containing .cbz/.zip samples")
    ap.add_argument("output", type=Path, help="output directory")
    ap.add_argument("--convert", action="store_true", help="also export KFX")
    ap.add_argument("--direction", choices=["ltr", "rtl"], help="override reading direction")
    ap.add_argument("--framing", choices=["adaptive", "legacy"], default="adaptive")
    ap.add_argument("--limit", type=int, default=0, help="process at most N archives")
    args = ap.parse_args()

    archives = sorted(
        p for p in args.input.rglob("*")
        if p.is_file() and p.suffix.casefold() in {".cbz", ".zip"}
    )
    if args.limit:
        archives = archives[: args.limit]
    if not archives:
        print(f"no CBZ/ZIP files under {args.input}")
        return 1
    args.output.mkdir(parents=True, exist_ok=True)
    summary = []
    for archive in archives:
        stem = archive.stem
        target = args.output / stem
        target.mkdir(parents=True, exist_ok=True)
        started = time.time()
        entry: dict[str, object] = {"input": str(archive), "name": archive.name}
        try:
            detection = detect_panels(
                archive, detector_name="kumiko", direction=args.direction,
                framing=args.framing,
            )
            detection.panel_set.save(target / "panels.json")
            previews = write_previews(archive, target / "previews", detection)
            (target / "detection-report.json").write_text(
                json.dumps(detection.report_dict(), indent=2) + "\n", encoding="utf-8"
            )
            entry.update(
                {
                    "ok": True,
                    "sha256": detection.panel_set.book.get("source", {}).get("sha256"),
                    "pages": len(detection.panel_set.pages),
                    "panels": detection.panel_set.panel_count(),
                    "direction": detection.panel_set.reading_direction,
                    "review_pages": detection.pages_requiring_review,
                    "full_page_pages": detection.stats.get("full_page_pages", []),
                    "previews": len(previews),
                    "detect_seconds": detection.stats.get("seconds"),
                }
            )
            if args.convert:
                kfx = target / f"{stem}.kfx"
                outcome = export(
                    archive, kfx, detector_name="kumiko", direction=args.direction,
                    framing=args.framing,
                )
                entry.update(
                    {
                        "kfx": str(kfx),
                        "kfx_bytes": outcome.result.size_bytes,
                        "validation_ok": outcome.report.ok if outcome.report else None,
                    }
                )
        except PanelForgeError as exc:
            entry.update({"ok": False, "error": str(exc)})
        except Exception as exc:  # keep evaluating the other samples
            entry.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        entry["elapsed_seconds"] = round(time.time() - started, 2)
        summary.append(entry)
        status = "ok" if entry.get("ok") else "FAIL"
        print(f"{status:4} {archive.name}: {entry.get('panels', '?')} panels, "
              f"review {entry.get('review_pages', [])}, {entry['elapsed_seconds']}s")

    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# Detection evaluation",
        "",
        "| Archive | Pages | Panels | Review pages | Full-page pages | Seconds | KFX |",
        "|---|---:|---:|---|---|---:|---|",
    ]
    for e in summary:
        lines.append(
            f"| {e['name']} | {e.get('pages', '?')} | {e.get('panels', '?')} | "
            f"{e.get('review_pages', [])} | {e.get('full_page_pages', [])} | "
            f"{e.get('elapsed_seconds')} | {e.get('kfx', '')} |"
        )
    (args.output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    failed = [e for e in summary if not e.get("ok")]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
