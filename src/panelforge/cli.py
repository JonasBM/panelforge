"""PanelForge command-line interface."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import traceback
from pathlib import Path

from . import __version__
from .config import Settings
from .doctor import run_doctor
from .errors import (
    EXIT_ERROR,
    EXIT_OK,
    EXIT_VALIDATION,
    PanelForgeError,
)
from .pipeline import (
    batch,
    detect_panels,
    export,
    inspect,
    preview,
    validate_output,
    write_previews,
)

LOG = logging.getLogger("panelforge")


def _size(n: int | None) -> str:
    if n is None:
        return "?"
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GiB"


def _add_debug(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--debug", action="store_true", default=argparse.SUPPRESS,
                        help="show tracebacks and debug logging")


def _add_common_metadata(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--title", help="override book title")
    parser.add_argument("--author", help="override author")
    parser.add_argument("--publisher", help="override publisher")
    parser.add_argument("--language", help="override language tag (e.g. en, ja)")
    parser.add_argument("--description", help="override description")


def _add_inference_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model-dir", type=Path,
                        help="model directory containing manifest.json "
                             "(default: PANELFORGE_MODEL_DIR or /models)")
    parser.add_argument("--inference-backend",
                        choices=["onnx-cpu", "ncnn-cpu", "ncnn-vulkan", "auto"],
                        default="onnx-cpu",
                        help="model inference backend (default: ONNX Runtime CPU)")
    parser.add_argument("--inference-device", type=int,
                        help="NCNN Vulkan device index")
    parser.add_argument("--allow-software-vulkan", action="store_true",
                        help="allow Lavapipe/software Vulkan instead of falling back to CPU")
    parser.add_argument("--no-inference-fallback", action="store_true",
                        help="fail instead of falling back to CPU if Vulkan is unavailable")
    parser.add_argument("--inference-threads", type=int, default=1)
    parser.add_argument("--model-confidence", type=float)
    parser.add_argument("--model-iou", type=float)


def _add_panel_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--panels", type=Path, help="panel metadata JSON file")
    parser.add_argument("--direction", choices=["ltr", "rtl"], help="override reading direction")
    parser.add_argument("--margin", type=float, default=0.03,
                        help="legacy magnified-view margin per side (default 0.03); "
                             "adaptive framing uses zero uniform margin")
    parser.add_argument("--framing", choices=["adaptive", "legacy"], default="adaptive",
                        help="Guided View framing policy (default: adaptive content-first)")
    parser.add_argument("--declare-spread", action="store_true",
                        help="declare yj_double_page_spread when a wide page is present")
    parser.add_argument("--cover-page", type=int,
                        help="1-based source page to use as the cover "
                             "(default: ComicInfo FrontCover, else page 1)")
    _add_inference_options(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="panelforge",
        description="Comic panels to native Kindle KFX Guided View; CLI and persistent service.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--debug", action="store_true", help="show tracebacks and debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("inspect", help="inspect a CBZ archive")
    p.add_argument("input", type=Path)
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("detect", help="detect panels (manual or Kumiko) and write canonical metadata")
    p.add_argument("input", type=Path)
    p.add_argument("--panels", type=Path, help="manual panel spec JSON (default detector: manual)")
    p.add_argument("--detector", choices=["manual", "kumiko", "model", "hybrid", "multipass"], default="manual")
    p.add_argument("--output", type=Path, required=True, help="output canonical panels.json")
    p.add_argument("--previews", type=Path, help="directory for numbered detection previews")
    p.add_argument("--report", type=Path, help="write a detection-quality JSON report")
    p.add_argument("--direction", choices=["ltr", "rtl"])
    p.add_argument("--margin", type=float, default=0.03)
    p.add_argument("--framing", choices=["adaptive", "legacy"], default="adaptive")
    _add_inference_options(p)
    _add_common_metadata(p)
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("preview", help="render numbered panel previews")
    p.add_argument("input", type=Path)
    p.add_argument("--panels", type=Path)
    p.add_argument("--detector", choices=["manual", "kumiko", "model", "hybrid", "multipass"], default="manual")
    p.add_argument("--output", type=Path, required=True, help="output directory")
    p.add_argument("--direction", choices=["ltr", "rtl"])

    p = sub.add_parser("export", help="export a KFX from an archive and panel metadata")
    p.add_argument("input", type=Path)
    p.add_argument("--detector", choices=["manual", "kumiko", "model", "hybrid", "multipass", "full-page"], default="manual")
    p.add_argument("--output", type=Path, help="output .kfx file or directory")
    p.add_argument("--format", choices=["kfx"], default="kfx")
    p.add_argument("--keep-kpf", action="store_true", help="keep the intermediate KPF")
    p.add_argument("--no-validate", action="store_true", help="skip structural validation")
    p.add_argument("--previews", type=Path, help="directory for numbered detection previews")
    p.add_argument("--report", type=Path, help="write a detection-quality JSON report")
    _add_panel_options(p)
    _add_common_metadata(p)
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("convert", help="detect panels (manual, Kumiko or full-page) and export KFX")
    p.add_argument("input", type=Path)
    p.add_argument("--output", type=Path, help="output .kfx file or directory")
    p.add_argument("--format", choices=["kfx"], default="kfx")
    p.add_argument("--detector", choices=["manual", "kumiko", "model", "hybrid", "multipass", "full-page"], default="manual")
    p.add_argument("--keep-kpf", action="store_true")
    p.add_argument("--no-validate", action="store_true")
    p.add_argument("--previews", type=Path, help="directory for numbered detection previews")
    p.add_argument("--report", type=Path, help="write a detection-quality JSON report")
    _add_panel_options(p)
    _add_common_metadata(p)
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("validate", help="structurally validate a KFX file")
    p.add_argument("output", type=Path)
    p.add_argument("--panels", type=Path, help="expected panel metadata")
    p.add_argument("--input", type=Path, help="source archive (needed for compact panel specs)")
    p.add_argument("--direction", choices=["ltr", "rtl"])
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("batch", help="convert a directory of archives with sidecar panel files")
    p.add_argument("input", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--panels-dir", type=Path,
                   help="directory containing <name>.panels.json sidecars")
    p.add_argument("--detector", choices=["manual", "kumiko", "model", "hybrid", "multipass", "full-page"], default="manual")
    p.add_argument("--no-validate", action="store_true")
    p.add_argument("--direction", choices=["ltr", "rtl"])
    p.add_argument("--margin", type=float, default=0.03)
    p.add_argument("--framing", choices=["adaptive", "legacy"], default="adaptive")
    p.add_argument("--declare-spread", action="store_true")
    p.add_argument("--cover-page", type=int,
                   help="1-based cover page (default: ComicInfo FrontCover, else page 1)")
    _add_common_metadata(p)
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("inference-benchmark",
                       help="benchmark ONNX CPU and NCNN CPU/Vulkan model inference")
    p.add_argument("inputs", type=Path, nargs="+",
                   help="CBZ/ZIP files or directories")
    p.add_argument("--model-dir", type=Path)
    p.add_argument("--output", type=Path, default=Path("/work/inference-benchmark"))
    p.add_argument("--backends", default="onnx-cpu,ncnn-cpu,ncnn-vulkan")
    p.add_argument("--direction", choices=["ltr", "rtl"], default="rtl")
    p.add_argument("--limit-pages", type=int, default=0)
    p.add_argument("--inference-device", type=int)
    p.add_argument("--allow-software-vulkan", action="store_true")
    p.add_argument("--no-fallback", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("serve", help="run the persistent web service")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--config-dir", type=Path, default=None)

    p = sub.add_parser("scan", help="run one library scan")
    p.add_argument("--config-dir", type=Path, default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("worker", help="run the processing worker without the web UI")
    p.add_argument("--config-dir", type=Path, default=None)

    p = sub.add_parser("reindex", help="rebuild the database index from sources and metadata")
    p.add_argument("--config-dir", type=Path, default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("cwa-reconcile",
                       help="run one CWA confirmation/error reconciliation pass")
    p.add_argument("--config-dir", type=Path, default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("cwa-recover",
                       help="explicitly re-evaluate an uncertain CWA handoff")
    p.add_argument("--book-id", type=int, required=True)
    p.add_argument("--confirm", action="store_true",
                   help="confirm that the CWA/library record has been inspected")
    p.add_argument("--config-dir", type=Path, default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("backup", help="back up the database and settings")
    p.add_argument("output", type=Path)
    p.add_argument("--config-dir", type=Path, default=None)

    p = sub.add_parser("reset-password", help="reset the administrator password locally")
    p.add_argument("--config-dir", type=Path, default=None)

    p = sub.add_parser("doctor", help="report versions, dependencies and paths")
    _add_debug(p)
    p.add_argument("--json", action="store_true")

    return parser


def _print_inspect(data: dict) -> None:
    print(f"Input:     {data['input']}")
    print(f"SHA-256:   {data['sha256']}")
    print(f"Size:      {_size(data['size_bytes'])}")
    print(f"Pages:     {data['page_count']}")
    print(f"Direction: {data['reading_direction']} ({data['direction_source']})")
    meta = data["metadata"]
    for key in ("title", "author", "publisher", "language"):
        if meta.get(key):
            print(f"{key.capitalize():10}{meta[key]}")
    print("Pages:")
    for page in data["pages"]:
        spread = "  [spread]" if page["is_spread"] else ""
        print(f"  {page['index'] + 1:4d}  {page['source_name']}  "
              f"{page['width']}x{page['height']}{spread}")
    for warning in data.get("warnings", []):
        print(f"warning: {warning}", file=sys.stderr)


def _print_outcome(outcome) -> None:
    r = outcome.result
    print(f"Wrote {r.path}")
    print(f"  size:      {_size(r.size_bytes)}")
    print(f"  pages:     {r.page_count}")
    print(f"  panels:    {r.panel_count}")
    print(f"  direction: {outcome.result.direction}")
    if outcome.report:
        status = "ok" if outcome.report.ok else "FAILED"
        print(f"  validation: {status} ({outcome.report.pages} pages, "
              f"{outcome.report.panels} panels)")
    for warning in outcome.warnings:
        print(f"warning: {warning}", file=sys.stderr)


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "inspect":
        data = inspect(args.input)
        if args.json:
            print(json.dumps(data, indent=2))
        else:
            _print_inspect(data)
        return EXIT_OK

    if args.command == "detect":
        outcome = detect_panels(
            args.input, panels_path=args.panels, direction=args.direction,
            detector_name=args.detector, margin=args.margin,
            framing=getattr(args, "framing", "adaptive"), title=args.title,
            author=args.author, publisher=args.publisher, language=args.language,
            description=args.description,
            model_dir=getattr(args, "model_dir", None),
            inference_backend=getattr(args, "inference_backend", "onnx-cpu"),
            inference_device=getattr(args, "inference_device", None),
            allow_software_vulkan=getattr(args, "allow_software_vulkan", False),
            inference_fallback_cpu=not getattr(args, "no_inference_fallback", False),
            inference_threads=getattr(args, "inference_threads", 1),
            model_confidence=getattr(args, "model_confidence", None),
            model_iou=getattr(args, "model_iou", None),
        )
        outcome.panel_set.save(args.output)
        if args.previews:
            files = write_previews(args.input, args.previews, outcome)
        else:
            files = []
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(outcome.report_dict(), indent=2) + "\n",
                                   encoding="utf-8")
        if args.json:
            print(json.dumps(outcome.report_dict(), indent=2))
        else:
            print(f"Wrote {args.output}")
            print(f"  pages:  {len(outcome.panel_set.pages)}")
            print(f"  panels: {outcome.panel_set.panel_count()}")
            print(f"  direction: {outcome.panel_set.reading_direction}")
            if outcome.pages_requiring_review:
                print(f"  review pages: {outcome.pages_requiring_review}")
            if outcome.stats.get("full_page_pages"):
                print(f"  full-page pages: {outcome.stats['full_page_pages']}")
            if files:
                print(f"  previews: {len(files)} in {args.previews}")
            for warning in outcome.warnings:
                print(f"warning: {warning}", file=sys.stderr)
        return EXIT_OK

    if args.command == "preview":
        files = preview(
            args.input,
            args.output,
            panels_path=args.panels,
            detector_name=args.detector,
            direction=args.direction,
        )
        print(f"Wrote {len(files)} preview(s) to {args.output}")
        return EXIT_OK

    if args.command in {"export", "convert"}:
        detector = getattr(args, "detector", "manual")
        outcome = export(
            args.input,
            args.output,
            panels_path=args.panels,
            direction=args.direction,
            detector_name=detector,
            margin=args.margin,
            framing=getattr(args, "framing", "adaptive"),
            title=args.title,
            author=args.author,
            publisher=args.publisher,
            language=args.language,
            description=args.description,
            cover_page=getattr(args, "cover_page", None),
            keep_kpf=args.keep_kpf,
            validate=not args.no_validate,
            declare_spread=args.declare_spread,
            model_dir=getattr(args, "model_dir", None),
            inference_backend=getattr(args, "inference_backend", "onnx-cpu"),
            inference_device=getattr(args, "inference_device", None),
            allow_software_vulkan=getattr(args, "allow_software_vulkan", False),
            inference_fallback_cpu=not getattr(args, "no_inference_fallback", False),
            inference_threads=getattr(args, "inference_threads", 1),
            model_confidence=getattr(args, "model_confidence", None),
            model_iou=getattr(args, "model_iou", None),
        )
        if args.previews and outcome.detection is not None:
            files = write_previews(args.input, args.previews, outcome.detection)
        else:
            files = []
        if args.report and outcome.detection is not None:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(
                json.dumps(outcome.detection.report_dict(), indent=2) + "\n",
                encoding="utf-8",
            )
        if args.json:
            print(json.dumps(outcome.to_dict(), indent=2))
        else:
            print(f"Wrote {outcome.result.path}")
            print(f"  size:      {_size(outcome.result.size_bytes)}")
            print(f"  pages:     {outcome.result.page_count}")
            print(f"  panels:    {outcome.result.panel_count}")
            print(f"  direction: {outcome.result.direction}")
            if outcome.report:
                status = "ok" if outcome.report.ok else "FAILED"
                print(f"  validation: {status} ({outcome.report.pages} pages, "
                      f"{outcome.report.panels} panels)")
            if files:
                print(f"  previews: {len(files)} in {args.previews}")
            for warning in outcome.warnings:
                print(f"warning: {warning}", file=sys.stderr)
        return EXIT_OK

    if args.command == "inference-benchmark":
        from .benchmark import benchmark_inference

        report = benchmark_inference(
            [Path(p).expanduser() for p in args.inputs],
            model_dir=args.model_dir,
            output=args.output,
            backends=args.backends,
            direction=args.direction,
            limit_pages=args.limit_pages,
            inference_device=args.inference_device,
            allow_software_vulkan=args.allow_software_vulkan,
            no_fallback=args.no_fallback,
        )
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"Benchmark written to {args.output}/benchmark.json and benchmark.md")
            for backend, selection in report["backends"].items():
                device = selection.get("device")
                print(f"  {backend}: {selection.get('resolved', selection.get('error'))}"
                      + (f" on {device.get('name')}" if device else ""))
        return EXIT_OK

    if args.command == "validate":
        report = validate_output(
            args.output, panels_path=args.panels, input_path=args.input,
            direction=args.direction,
        )
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(f"{'OK' if report.ok else 'FAILED'}: {report.path}")
            print(f"  pages: {report.pages}  panels: {report.panels}  "
                  f"direction: {report.direction}  resources: {report.resources}")
            for error in report.errors:
                print(f"error: {error}", file=sys.stderr)
            for warning in report.warnings:
                print(f"warning: {warning}", file=sys.stderr)
        return EXIT_OK if report.ok else EXIT_VALIDATION

    if args.command == "batch":
        results = batch(
            args.input, args.output, panels_dir=getattr(args, "panels_dir", None),
            direction=args.direction, detector_name=args.detector, margin=args.margin,
            framing=getattr(args, "framing", "adaptive"),
            title=args.title, author=args.author, publisher=args.publisher,
            language=args.language, validate=not args.no_validate,
            declare_spread=args.declare_spread,
            cover_page=getattr(args, "cover_page", None),
            model_dir=getattr(args, "model_dir", None),
            inference_backend=getattr(args, "inference_backend", "onnx-cpu"),
            inference_device=getattr(args, "inference_device", None),
            allow_software_vulkan=getattr(args, "allow_software_vulkan", False),
            inference_fallback_cpu=not getattr(args, "no_inference_fallback", False),
            inference_threads=getattr(args, "inference_threads", 1),
            model_confidence=getattr(args, "model_confidence", None),
            model_iou=getattr(args, "model_iou", None),
        )
        failed = [r for r in results if not r.get("ok")]
        if args.json:
            print(json.dumps(results, indent=2))
        else:
            for r in results:
                if r.get("ok"):
                    print(f"ok   {r['input']} -> {r['output']} ({r['panels']} panels)")
                else:
                    print(f"FAIL {r['input']}: {r.get('error')}", file=sys.stderr)
            print(f"{len(results) - len(failed)}/{len(results)} succeeded")
        return EXIT_ERROR if failed else EXIT_OK

    if args.command == "reset-password":
        from getpass import getpass

        from .service.auth import AuthManager
        from .service.settings import ServiceSettings

        settings = ServiceSettings.load(args.config_dir)
        auth = AuthManager(settings)
        if not auth.admin_exists:
            print("error: no administrator account exists", file=sys.stderr)
            return EXIT_ERROR
        first = getpass("New administrator password: ")
        second = getpass("Confirm new password: ")
        if first != second:
            print("error: passwords do not match", file=sys.stderr)
            return EXIT_ERROR
        try:
            auth.reset_password(first)
        except PanelForgeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_ERROR
        print("administrator password updated; existing sessions signed out")
        return EXIT_OK

    if args.command == "serve":
        from .service.api import serve

        serve(config_dir=args.config_dir, host=args.host, port=args.port)
        return EXIT_OK

    if args.command == "scan":
        import json as _json

        from .service.db import Database
        from .service.scanner import scan_once
        from .service.settings import ServiceSettings

        settings = ServiceSettings.load(args.config_dir)
        settings.ensure_dirs()
        db = Database(settings.db_path)
        db.migrate()
        summary = scan_once(settings, db)
        if args.json:
            print(_json.dumps(summary.to_dict(), indent=2))
        else:
            print(f"scan: {summary.new_books} new, {summary.changed_books} changed, "
                  f"{summary.moved_books} moved, {summary.missing_books} missing, "
                  f"{summary.queued} queued")
            for error in summary.errors:
                print(f"error: {error}", file=sys.stderr)
        return EXIT_OK if not summary.errors else EXIT_ERROR

    if args.command == "worker":
        from .service.worker import worker_main

        settings = ServiceSettings.load(args.config_dir)
        settings.ensure_dirs()
        import threading

        worker_main(str(settings.config_dir), threading.Event())
        return EXIT_OK

    if args.command == "reindex":
        import json as _json

        from .service.db import Database
        from .service.reindex import reindex
        from .service.settings import ServiceSettings

        settings = ServiceSettings.load(args.config_dir)
        settings.ensure_dirs()
        db = Database(settings.db_path)
        db.migrate()
        result = reindex(settings, db)
        if args.json:
            print(_json.dumps(result, indent=2))
        else:
            print(f"reindex: recovered {result['recovered']} publication(s)")
            for warning in result["warnings"]:
                print(f"warning: {warning}", file=sys.stderr)
        return EXIT_OK

    if args.command == "cwa-reconcile":
        import json as _json

        from .service import cwa
        from .service.db import Database
        from .service.settings import ServiceSettings

        settings = ServiceSettings.load(args.config_dir)
        settings.ensure_dirs()
        db = Database(settings.db_path)
        db.migrate()
        messages = cwa.reconcile(settings, db)
        status = cwa.status(settings, db)
        payload = {
            "enabled": status["enabled"],
            "adapter_ready": status["readiness"]["adapter_ready"],
            "counts": status["counts"],
            "messages": messages,
        }
        if args.json:
            print(_json.dumps(payload, indent=2))
        else:
            print(
                f"cwa: adapter={'ready' if payload['adapter_ready'] else 'not ready'} "
                f"confirmed={payload['counts']['confirmed']} "
                f"submitted={payload['counts']['submitted']} "
                f"uncertain={payload['counts']['uncertain']} "
                f"failed={payload['counts']['failed']}"
            )
            for message in messages:
                print(message)
        return EXIT_OK

    if args.command == "cwa-recover":
        import json as _json

        from .service import cwa
        from .service.db import Database
        from .service.settings import ServiceSettings

        if not args.confirm:
            print("error: --confirm is required after inspecting the CWA record",
                  file=sys.stderr)
            return EXIT_ERROR
        settings = ServiceSettings.load(args.config_dir)
        settings.ensure_dirs()
        db = Database(settings.db_path)
        db.migrate()
        try:
            result = cwa.recover_uncertain(settings, db, args.book_id)
        except cwa.CwaError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_ERROR
        if args.json:
            print(_json.dumps(result, indent=2))
        else:
            print(
                f"CWA recovery {result.get('status')}: book {args.book_id} "
                f"request {result.get('request_id')}"
            )
        return EXIT_OK

    if args.command == "backup":
        import shutil

        from .service.db import Database
        from .service.settings import ServiceSettings

        settings = ServiceSettings.load(args.config_dir)
        settings.ensure_dirs()
        db = Database(settings.db_path)
        db.migrate()
        destination = args.output
        if destination.is_dir():
            destination = destination / "panelforge.db"
        db.backup(destination)
        shutil.copy2(settings.settings_path, destination.with_name("settings.json"))
        print(f"Backup written to {destination}")
        return EXIT_OK

    if args.command == "doctor":
        report = run_doctor(Settings())
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            p = report["panelforge"]
            print(f"PanelForge {p['version']}  Python {p['python']}  {p['machine']}")
            print(f"container: {p['in_container']}  CPUs: {report['resources']['cpu_count']}")
            print("dependencies:")
            for name, version in report["dependencies"].items():
                print(f"  {name:14} {version or 'MISSING'}")
            print(f"exporter kfx: {report['exporter']['kfx']}")
            if report["exporter"].get("error"):
                print(f"  error: {report['exporter']['error']}")
            print("detectors:")
            for name, available in report["detectors"].items():
                if name == "note" or name.endswith("_error"):
                    continue
                print(f"  {name:10} {available}")
            print("paths:")
            for name, item in report["paths"].items():
                print(f"  {name:8} {item['path']}  ({item['detail']})")
            for error in report["config_errors"]:
                print(f"error: {error}", file=sys.stderr)
        return EXIT_OK if report["ok"] else EXIT_ERROR

    return EXIT_ERROR


def _sigterm(_signum, _frame):
    # Unwind Python frames so pipeline finally-blocks remove temporary files.
    raise SystemExit(143)


def main(argv: list[str] | None = None) -> int:
    signal.signal(signal.SIGTERM, _sigterm)
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "debug", False) else logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.getLogger("PIL.PngImagePlugin").setLevel(logging.WARNING)
    try:
        return _dispatch(args)
    except PanelForgeError as exc:
        if args.debug:
            traceback.print_exc()
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # pragma: no cover - unexpected
        if args.debug:
            traceback.print_exc()
        else:
            print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
