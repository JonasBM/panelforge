#!/usr/bin/env python3
"""Optional external Calibre import of a PanelForge KFX + OPF sidecar.

This script is deliberately not part of the PanelForge image or service. Run it
on a host/persistent container where Calibre's public ``calibredb`` CLI exists.
It never invokes ebook-convert and never touches the CWA/Calibre SQLite DB
directly.

The import is deliberately idempotent so an interrupted run can be retried:

1. Find an existing book by its exact PANELFORGE/PANELFORGE identifier.
2. Create an empty book with that identifier only when none exists.
3. Apply the OPF metadata (including its relative cover reference).
4. Attach the existing KFX format, or verify the already attached bytes.

Re-running never creates a second book for the same PANELFORGE identifier.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_calibredb(explicit: str | None) -> str:
    if explicit:
        return explicit
    found = shutil.which("calibredb")
    if not found:
        raise SystemExit("calibredb not found; install Calibre or pass --calibredb")
    return found


def _core_tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _opf_details(opf: Path) -> dict[str, Any]:
    root = ET.parse(opf).getroot()
    title = ""
    unique = ""
    creators: list[str] = []
    identifiers: dict[str, str] = {}
    series = ""
    series_index: float | None = None
    for element in root.iter():
        tag = _core_tag(element)
        text = (element.text or "").strip()
        if tag == "title" and not title:
            title = text
        elif tag == "creator" and text:
            creators.append(text)
        elif tag == "identifier":
            scheme = (
                element.attrib.get("{http://www.idpf.org/2007/opf}scheme")
                or element.attrib.get("scheme")
                or ""
            ).strip()
            if element.attrib.get("id") == "panelforge-id" and text:
                unique = text
            if scheme and text:
                identifiers[scheme.casefold()] = text
        elif tag == "meta":
            name = (element.attrib.get("name") or "").strip()
            content = (element.attrib.get("content") or "").strip()
            if name == "calibre:series":
                series = content
            elif name == "calibre:series_index" and content:
                try:
                    series_index = float(content)
                except ValueError:
                    series_index = None
    if not unique:
        raise SystemExit(f"{opf}: missing PANELFORGE identifier")
    return {
        "title": title,
        "unique": unique,
        "creators": creators,
        "identifiers": identifiers,
        "series": series,
        "series_index": series_index,
    }


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    dry_run: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(shlex.quote(part) for part in command), flush=True)
    if dry_run:
        return subprocess.CompletedProcess(command, 0, "", "")
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd is not None else None,
        text=True,
        capture_output=True,
        check=check,
    )


def _identifiers(book: dict[str, Any]) -> dict[str, str]:
    raw = book.get("identifiers") or {}
    result: dict[str, str] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if value is not None:
                result[str(key).casefold()] = str(value)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                key = item.get("type") or item.get("name")
                value = item.get("value")
                if key is not None and value is not None:
                    result[str(key).casefold()] = str(value)
            elif isinstance(item, str) and ":" in item:
                key, value = item.split(":", 1)
                result[key.casefold()] = value
    elif isinstance(raw, str) and ":" in raw:
        key, value = raw.split(":", 1)
        result[key.casefold()] = value
    return result


def _format_paths(book: dict[str, Any]) -> list[Path]:
    raw = book.get("formats") or []
    values: list[Any] = []
    if isinstance(raw, dict):
        for value in raw.values():
            if isinstance(value, list):
                values.extend(value)
            else:
                values.append(value)
    elif isinstance(raw, list):
        values = raw
    else:
        values = [raw]
    result: list[Path] = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("path") or value.get("name")
        if value:
            result.append(Path(str(value)))
    return result


def _parse_json_output(text: str) -> Any:
    text = text.strip()
    if not text:
        return []
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        starts = [index for index in (text.find("["), text.find("{")) if index >= 0]
        end = max(text.rfind("]"), text.rfind("}"))
        if not starts or end <= min(starts):
            raise
        return json.loads(text[min(starts):end + 1])


def _list_books(
    calibredb: str,
    library: Path,
    *,
    search: str | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    # --for-machine always includes "id"; it is not a valid --fields value.
    fields = "title,authors,series,series_index,identifiers,formats,cover"
    command = [
        calibredb,
        "list",
        "--library-path",
        str(library),
        "--for-machine",
        "--fields",
        fields,
    ]
    if search:
        command.extend(["--search", search])
    result = _run(command, dry_run=dry_run)
    if dry_run:
        return []
    text = result.stdout.strip()
    if not text:
        return []
    try:
        data = _parse_json_output(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"could not parse calibredb list JSON: {exc}") from exc
    if isinstance(data, dict):
        return [data]
    if not isinstance(data, list):
        raise SystemExit("calibredb list did not return a JSON array")
    return [book for book in data if isinstance(book, dict)]


def _find_existing(
    calibredb: str,
    library: Path,
    unique: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any] | None:
    # Calibre's exact identifier search syntax is
    # identifiers:=TYPE:=VALUE. Older/newer versions can differ, so fall back
    # to a complete machine listing and match the identifier map ourselves.
    exact = f"identifiers:=PANELFORGE:={unique}"
    books: list[dict[str, Any]] = []
    try:
        books = _list_books(calibredb, library, search=exact, dry_run=dry_run)
    except subprocess.CalledProcessError:
        books = []
    if not books:
        books = _list_books(calibredb, library, dry_run=dry_run)
    matches = [
        book for book in books
        if _identifiers(book).get("panelforge", "").casefold() == unique.casefold()
    ]
    if len(matches) > 1:
        ids = ", ".join(str(book.get("id")) for book in matches)
        raise SystemExit(
            f"ambiguous PANELFORGE identifier {unique}: multiple books ({ids})"
        )
    return matches[0] if matches else None


def _book_id_from_output(text: str) -> int | None:
    for marker in ("Added book ids:", "Added book id:", "Added ids:"):
        if marker in text:
            tail = text.split(marker, 1)[1].strip()
            first = tail.splitlines()[0].split(",")[0].strip()
            try:
                return int(first)
            except ValueError:
                return None
    return None


def _create_empty(
    calibredb: str,
    library: Path,
    *,
    title: str,
    unique: str,
    dry_run: bool,
) -> int:
    result = _run(
        [
            calibredb,
            "add",
            "--empty",
            "--library-path",
            str(library),
            "--title",
            title,
            "--identifier",
            f"PANELFORGE:{unique}",
        ],
        dry_run=dry_run,
    )
    if dry_run:
        return 0
    book_id = _book_id_from_output(result.stdout + result.stderr)
    if book_id is not None:
        return book_id
    book = _find_existing(calibredb, library, unique)
    if book is None or book.get("id") is None:
        raise SystemExit(
            "could not determine the new Calibre book id; output was: "
            + (result.stdout + result.stderr).strip()
        )
    return int(book["id"])


def _set_metadata(
    calibredb: str,
    library: Path,
    book_id: int,
    opf: Path,
    *,
    dry_run: bool,
) -> None:
    # calibre's OPF cover rebasing is relative to the process working directory.
    # Running from the OPF directory keeps its relative cover href correct.
    _run(
        [
            calibredb,
            "set_metadata",
            str(book_id),
            str(opf),
            "--library-path",
            str(library),
        ],
        cwd=opf.parent,
        dry_run=dry_run,
    )


def _add_format(
    calibredb: str,
    library: Path,
    book_id: int,
    kfx: Path,
    *,
    dry_run: bool,
) -> None:
    _run(
        [
            calibredb,
            "add_format",
            str(book_id),
            str(kfx),
            "--library-path",
            str(library),
        ],
        dry_run=dry_run,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--opf", type=Path, required=True)
    parser.add_argument("--kfx", type=Path)
    parser.add_argument("--metadata-only", action="store_true",
                        help="apply OPF metadata without attaching a KFX; test fixture only")
    parser.add_argument("--calibredb", default=None)
    parser.add_argument("--update", action="store_true",
                        help="replace an attached KFX when its bytes differ")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json-report", type=Path)
    args = parser.parse_args()

    if not args.opf.is_file():
        raise SystemExit(f"missing file: {args.opf}")
    if args.metadata_only and args.kfx:
        raise SystemExit("--kfx cannot be combined with --metadata-only")
    if not args.metadata_only:
        if args.kfx is None:
            raise SystemExit("--kfx is required unless --metadata-only is used")
        if not args.kfx.is_file():
            raise SystemExit(f"missing file: {args.kfx}")

    calibredb = _find_calibredb(args.calibredb)
    details = _opf_details(args.opf)
    unique = str(details["unique"])
    expected_kfx_sha = _sha256(args.kfx) if args.kfx is not None else ""

    existing = _find_existing(calibredb, args.library, unique, dry_run=args.dry_run)
    created = existing is None
    if existing is None:
        book_id = _create_empty(
            calibredb,
            args.library,
            title=str(details["title"] or (args.kfx.stem if args.kfx else unique)),
            unique=unique,
            dry_run=args.dry_run,
        )
    else:
        book_id = int(existing["id"])

    _set_metadata(calibredb, args.library, book_id, args.opf, dry_run=args.dry_run)

    format_action = "metadata-only"
    imported_kfx = ""
    imported_sha = ""
    if args.kfx is not None:
        current = _find_existing(calibredb, args.library, unique, dry_run=args.dry_run)
        kfx_paths: list[Path] = []
        if current is not None:
            kfx_paths = [
                path for path in _format_paths(current)
                if path.suffix.casefold() == ".kfx"
            ]
        if kfx_paths and not args.dry_run:
            current_sha = _sha256(kfx_paths[0])
            if current_sha == expected_kfx_sha:
                format_action = "unchanged"
                imported_kfx = str(kfx_paths[0])
                imported_sha = current_sha
            elif not args.update:
                raise SystemExit(
                    "an attached KFX already exists with different bytes; "
                    "pass --update to replace it"
                )
        if format_action != "unchanged":
            _add_format(calibredb, args.library, book_id, args.kfx, dry_run=args.dry_run)
            format_action = "added" if not kfx_paths else "replaced"

        if not args.dry_run:
            current = _find_existing(calibredb, args.library, unique)
            if current is None:
                raise SystemExit("imported book disappeared after add_format")
            kfx_paths = [
                path for path in _format_paths(current)
                if path.suffix.casefold() == ".kfx"
            ]
            if len(kfx_paths) != 1:
                raise SystemExit(
                    f"expected exactly one KFX format, found {len(kfx_paths)}"
                )
            imported_kfx = str(kfx_paths[0])
            imported_sha = _sha256(kfx_paths[0])
            if imported_sha != expected_kfx_sha:
                raise SystemExit("imported KFX checksum does not match the source KFX")

    report = {
        "schema": "panelforge.calibre-import",
        "version": 1,
        "library": str(args.library),
        "book_id": book_id,
        "created": created,
        "unique_identifier": unique,
        "title": details["title"],
        "authors": details["creators"],
        "series": details["series"],
        "series_index": details["series_index"],
        "identifiers": details["identifiers"],
        "kfx_source": str(args.kfx) if args.kfx is not None else "",
        "kfx_imported": imported_kfx,
        "kfx_sha256": imported_sha,
        "format_action": format_action,
        "dry_run": bool(args.dry_run),
    }
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
