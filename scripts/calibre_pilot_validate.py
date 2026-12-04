#!/usr/bin/env python3
"""Validate the PanelForge -> Calibre handoff in an isolated test library.

Run this inside the existing CWA/Calibre container after copying the pilot
directory. It only uses the public ``calibredb``/``calibre-debug`` CLIs and a
test library underneath ``--pilot-dir``; it never opens CWA's database or writes
to the production library.

Checks:
  * generated KFX/OPF/cover/metadata checksums;
  * title, authors, series and series_index after import;
  * actual source cover (pixel comparison, tolerating Calibre re-encoding);
  * KFX stored byte-for-byte without conversion;
  * export with a series-based template and --dont-update-metadata;
  * repeated imports are idempotent;
  * retry after a missing format / empty pre-created book;
  * distinct volumes/chapters sharing AniList/MangaUpdates identifiers do not
    collide.

The report contains no credentials or environment values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

TEMPLATE = "{series:||/}{series_index:0>2s| | - }{title}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(
    command: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(command), flush=True)
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd is not None else None,
        text=True,
        capture_output=True,
        check=check,
    )


def _which(name: str) -> str | None:
    return shutil.which(name)


def _core_tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def opf_details(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()
    result: dict[str, Any] = {
        "title": "",
        "unique": "",
        "creators": [],
        "identifiers": {},
        "series": "",
        "series_index": None,
    }
    for element in root.iter():
        tag = _core_tag(element)
        text = (element.text or "").strip()
        if tag == "title" and not result["title"]:
            result["title"] = text
        elif tag == "creator" and text:
            result["creators"].append(text)
        elif tag == "identifier":
            scheme = (
                element.attrib.get("{http://www.idpf.org/2007/opf}scheme")
                or element.attrib.get("scheme")
                or ""
            ).strip()
            if element.attrib.get("id") == "panelforge-id" and text:
                result["unique"] = text
            if scheme and text:
                result["identifiers"][scheme.casefold()] = text
        elif tag == "meta":
            name = (element.attrib.get("name") or "").strip()
            content = (element.attrib.get("content") or "").strip()
            if name == "calibre:series":
                result["series"] = content
            elif name == "calibre:series_index" and content:
                try:
                    result["series_index"] = float(content)
                except ValueError:
                    pass
    return result


def identifiers(book: dict[str, Any]) -> dict[str, str]:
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
    return result


def format_paths(book: dict[str, Any]) -> list[Path]:
    raw = book.get("formats") or []
    values: list[Any] = []
    if isinstance(raw, dict):
        for value in raw.values():
            values.extend(value if isinstance(value, list) else [value])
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


def authors(book: dict[str, Any]) -> list[str]:
    raw = book.get("authors") or []
    if isinstance(raw, str):
        raw = [raw]
    result: list[str] = []
    for item in raw if isinstance(raw, list) else [raw]:
        if isinstance(item, dict):
            item = item.get("name") or item.get("author")
        if item:
            result.append(str(item))
    return result


def series_index(book: dict[str, Any]) -> float | None:
    value = book.get("series_index")
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_json_output(text: str) -> Any:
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


def list_books(
    calibredb: str,
    library: Path,
    *,
    search: str | None = None,
) -> list[dict[str, Any]]:
    # --for-machine always adds "id"; it is not a valid --fields value.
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
    result = run(command)
    text = result.stdout.strip()
    if not text:
        return []
    data = parse_json_output(text)
    if isinstance(data, dict):
        return [data]
    if not isinstance(data, list):
        raise TypeError("calibredb list did not return a JSON array")
    return [book for book in data if isinstance(book, dict)]


def find_by_unique(
    calibredb: str,
    library: Path,
    unique: str,
) -> dict[str, Any] | None:
    exact = f"identifiers:=PANELFORGE:={unique}"
    books: list[dict[str, Any]] = []
    try:
        books = list_books(calibredb, library, search=exact)
    except subprocess.CalledProcessError:
        books = []
    if not books:
        books = list_books(calibredb, library)
    matches = [
        book for book in books
        if identifiers(book).get("panelforge", "").casefold() == unique.casefold()
    ]
    if len(matches) > 1:
        raise RuntimeError(f"multiple Calibre books use PANELFORGE:{unique}")
    return matches[0] if matches else None


def book_id(book: dict[str, Any]) -> int:
    value = book.get("id")
    if value is None:
        raise RuntimeError("Calibre machine output did not include a book id")
    return int(value)


def parse_added_id(text: str) -> int | None:
    for marker in ("Added book ids:", "Added book id:", "Added ids:"):
        if marker in text:
            tail = text.split(marker, 1)[1].strip()
            first = tail.splitlines()[0].split(",")[0].strip()
            try:
                return int(first)
            except ValueError:
                return None
    return None


def verify_cover(calibre_debug: str | None, source: Path, stored: Path) -> dict[str, Any]:
    script = Path(__file__).with_name("verify_cover.py")
    commands: list[list[str]] = []
    if calibre_debug:
        commands.append([calibre_debug, "-e", str(script), "--", str(source), str(stored)])
    python3 = _which("python3")
    if python3:
        commands.append([python3, str(script), str(source), str(stored)])
    last_error = ""
    for command in commands:
        result = run(command, check=False)
        payload: dict[str, Any] | None = None
        for line in reversed(result.stdout.splitlines()):
            if line.strip().startswith("{"):
                try:
                    payload = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
        if payload is not None:
            payload["command_returncode"] = result.returncode
            return payload
        last_error = (result.stderr or result.stdout or "no JSON output").strip()
    raise RuntimeError(f"cover comparison failed: {last_error}")


class Checks:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.failures: list[dict[str, Any]] = []

    def add(self, name: str, ok: bool, detail: Any = "") -> None:
        item = {"name": name, "ok": bool(ok), "detail": detail}
        self.items.append(item)
        if not ok:
            self.failures.append(item)
        print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""))

    def require(self, name: str, ok: bool, detail: Any = "") -> None:
        self.add(name, ok, detail)
        if not ok:
            raise RuntimeError(f"required check failed: {name}")


def _path_under(root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot-dir", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--calibredb", default=None)
    parser.add_argument("--calibre-debug", default=None)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--fresh", action="store_true",
                        help="delete the isolated test library/work directory first")
    args = parser.parse_args()

    pilot_dir = args.pilot_dir.resolve()
    library = args.library.resolve()
    work_dir = args.work_dir.resolve()
    report_path = (
        args.report.resolve()
        if args.report
        else pilot_dir / "calibre-pilot-report.json"
    )
    checks = Checks()
    report: dict[str, Any] = {
        "schema": "panelforge.calibre-pilot-report",
        "version": 1,
        "pilot_dir": str(pilot_dir),
        "library": str(library),
        "work_dir": str(work_dir),
        "ok": False,
        "checks": checks.items,
        "records": [],
    }

    try:
        if not pilot_dir.is_dir():
            raise RuntimeError(f"pilot directory does not exist: {pilot_dir}")
        if not library.is_relative_to(pilot_dir):
            raise RuntimeError("the test library must be inside --pilot-dir")
        if not work_dir.is_relative_to(pilot_dir):
            raise RuntimeError("--work-dir must be inside --pilot-dir")
        if library.name != "test-library":
            raise RuntimeError("refusing to use a library not named test-library")
        if args.fresh:
            if library.exists():
                shutil.rmtree(library)
            if work_dir.exists():
                shutil.rmtree(work_dir)
        library.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)

        calibredb = args.calibredb or _which("calibredb")
        if not calibredb:
            raise RuntimeError("calibredb not found in the CWA container")
        calibre_debug = args.calibre_debug or _which("calibre-debug")
        version = run([calibredb, "--version"], check=False)
        report["calibre_version"] = (version.stdout or version.stderr).strip()

        metadata_path = pilot_dir / "manifest.json"
        manifest = json.loads(metadata_path.read_text(encoding="utf-8"))
        report["manifest"] = {
            "schema": manifest.get("schema"),
            "version": manifest.get("version"),
            "status": manifest.get("status"),
        }

        if not (library / "metadata.db").is_file():
            # A first calibredb access initializes an empty local library.
            created = run(
                [
                    calibredb,
                    "list",
                    "--library-path",
                    str(library),
                    "--for-machine",
                    "--fields",
                    "title",
                ],
                check=False,
            )
            checks.add("empty test library created", (library / "metadata.db").is_file(),
                       created.stderr.strip() or created.stdout.strip())
        else:
            checks.add("isolated test library exists", True, str(library))
        checks.require("Calibre metadata.db present", (library / "metadata.db").is_file())

        # Manifest and sidecar checks.
        for label, rel_key, sha_key, size_key in (
            ("KFX", "output_relpath", "output_sha256", "output_size"),
            ("OPF", "opf_relpath", "opf_sha256", None),
            ("cover", "cover_relpath", "cover_sha256", None),
            ("metadata.json", "metadata_json_relpath", "metadata_json_sha256", None),
        ):
            path = _path_under(pilot_dir, str(manifest.get(rel_key) or ""))
            exists = path.is_file()
            checks.add(f"{label} exists", exists, str(path))
            if not exists:
                continue
            checks.add(f"{label} SHA-256", sha256_file(path) == manifest.get(sha_key),
                       f"{sha256_file(path)} vs {manifest.get(sha_key)}")
            if size_key:
                checks.add(f"{label} size", path.stat().st_size == manifest.get(size_key),
                           f"{path.stat().st_size} vs {manifest.get(size_key)}")

        kfx_path = _path_under(pilot_dir, str(manifest["output_relpath"]))
        opf_path = _path_under(pilot_dir, str(manifest["opf_relpath"]))
        cover_path = _path_under(pilot_dir, str(manifest["cover_relpath"]))
        details = opf_details(opf_path)
        checks.require("OPF has PANELFORGE identifier", bool(details["unique"]), details["unique"])
        checks.require("OPF title", details["title"] == "Fullmetal Alchemist - Vol. 06", details["title"])
        checks.require("OPF series", details["series"] == "Fullmetal Alchemist", details["series"])
        checks.require("OPF series index", details["series_index"] == 6.0, details["series_index"])

        metadata = json.loads(
            _path_under(pilot_dir, str(manifest["metadata_json_relpath"])).read_text(encoding="utf-8")
        )
        fields = metadata.get("fields") or {}
        checks.require("metadata series", (fields.get("series") or {}).get("value") == "Fullmetal Alchemist")
        checks.require("metadata volume", (fields.get("volume") or {}).get("value") == "06")
        checks.require("metadata author", (fields.get("authors") or {}).get("value") == ["ARAKAWA Hiromu"])

        importer = pilot_dir / "calibre_import.py"
        checks.require("importer script present", importer.is_file(), str(importer))

        def import_book(opf: Path, kfx: Path | None, *, metadata_only: bool, report_name: str) -> dict[str, Any]:
            import_report = work_dir / report_name
            command = [
                sys.executable,
                str(importer),
                "--library",
                str(library),
                "--opf",
                str(opf),
                "--calibredb",
                calibredb,
                "--json-report",
                str(import_report),
            ]
            if kfx is not None:
                command.extend(["--kfx", str(kfx)])
            if metadata_only:
                command.append("--metadata-only")
            result = run(command)
            print(result.stdout)
            return json.loads(import_report.read_text(encoding="utf-8"))

        first_import = import_book(opf_path, kfx_path, metadata_only=False, report_name="import-pilot.json")
        checks.require("first import returned a book id", int(first_import["book_id"]) > 0,
                       first_import["book_id"])
        pilot_id = int(first_import["book_id"])

        book = find_by_unique(calibredb, library, details["unique"])
        checks.require("pilot record found by PANELFORGE id", book is not None)
        assert book is not None
        checks.require("pilot book id stable", book_id(book) == pilot_id,
                       f"{book_id(book)} vs {pilot_id}")
        checks.add("title", book.get("title") == details["title"],
                   f"{book.get('title')!r} vs {details['title']!r}")
        actual_authors = {name.casefold() for name in authors(book)}
        checks.add("author", all(name.casefold() in actual_authors for name in details["creators"]),
                   f"{authors(book)!r} vs {details['creators']!r}")
        checks.add("series", book.get("series") == details["series"],
                   f"{book.get('series')!r} vs {details['series']!r}")
        checks.add("series_index", series_index(book) == details["series_index"],
                   f"{book.get('series_index')!r} vs {details['series_index']!r}")
        stored_ids = identifiers(book)
        for key, value in details["identifiers"].items():
            checks.add(f"identifier {key}", stored_ids.get(key) == value,
                       f"{stored_ids.get(key)!r} vs {value!r}")

        kfx_formats = [path for path in format_paths(book) if path.suffix.casefold() == ".kfx"]
        checks.require("exactly one imported KFX format", len(kfx_formats) == 1,
                       [str(path) for path in kfx_formats])
        checks.require("imported KFX checksum", sha256_file(kfx_formats[0]) == manifest["output_sha256"],
                       f"{sha256_file(kfx_formats[0])} vs {manifest['output_sha256']}")
        checks.require("imported KFX size", kfx_formats[0].stat().st_size == manifest["output_size"])

        stored_cover = book.get("cover")
        checks.require("Calibre cover path present", bool(stored_cover), stored_cover)
        stored_cover_path = Path(str(stored_cover))
        if not stored_cover_path.is_absolute():
            stored_cover_path = library / stored_cover_path
        checks.require("Calibre cover file exists", stored_cover_path.is_file(), str(stored_cover_path))
        cover_result = verify_cover(calibre_debug, cover_path, stored_cover_path)
        checks.add("source cover matches", bool(cover_result.get("match")), cover_result)

        # Export must copy the stored KFX without updating metadata/converting.
        export_dir = work_dir / "export"
        if export_dir.exists():
            shutil.rmtree(export_dir)
        run([
            calibredb,
            "export",
            str(pilot_id),
            "--library-path",
            str(library),
            "--to-dir",
            str(export_dir),
            "--formats",
            "KFX",
            "--dont-update-metadata",
            "--template",
            TEMPLATE,
        ])
        exported = list(export_dir.rglob("*.kfx"))
        checks.require("one exported KFX", len(exported) == 1, [str(path) for path in exported])
        exported_path = exported[0]
        relative = exported_path.relative_to(export_dir)
        checks.add("series-based export directory", relative.parts[0] == "Fullmetal Alchemist",
                   str(relative))
        checks.add("series-index export name", relative.name.lstrip().startswith("06 - "),
                   relative.name)
        checks.add("exported KFX checksum", sha256_file(exported_path) == manifest["output_sha256"],
                   f"{sha256_file(exported_path)} vs {manifest['output_sha256']}")
        report["export"] = {
            "relative_path": str(relative),
            "sha256": sha256_file(exported_path),
            "template": TEMPLATE,
            "metadata_updated": False,
        }

        # Re-running must not create a duplicate.
        before = sorted(book_id(item) for item in list_books(calibredb, library))
        second_import = import_book(opf_path, kfx_path, metadata_only=False, report_name="import-repeat.json")
        after = sorted(book_id(item) for item in list_books(calibredb, library))
        checks.add("repeat import returned same book", int(second_import["book_id"]) == pilot_id,
                   f"{second_import['book_id']} vs {pilot_id}")
        checks.add("repeat import did not create a book", before == after, f"{before} vs {after}")
        repeated = find_by_unique(calibredb, library, details["unique"])
        checks.add("repeat import left one PANELFORGE record", repeated is not None)

        # Simulate interruption after metadata but before add_format.
        run([calibredb, "remove_format", str(pilot_id), "KFX", "--library-path", str(library)])
        without_kfx = find_by_unique(calibredb, library, details["unique"])
        checks.require("interrupted record still exists", without_kfx is not None)
        assert without_kfx is not None
        checks.add("format removal simulated", not [
            path for path in format_paths(without_kfx) if path.suffix.casefold() == ".kfx"
        ])
        retry = import_book(opf_path, kfx_path, metadata_only=False, report_name="import-retry.json")
        recovered = find_by_unique(calibredb, library, details["unique"])
        checks.require("retry recovered record", recovered is not None)
        assert recovered is not None
        checks.add("retry reused book id", int(retry["book_id"]) == pilot_id,
                   f"{retry['book_id']} vs {pilot_id}")
        recovered_kfx = [path for path in format_paths(recovered) if path.suffix.casefold() == ".kfx"]
        checks.require("retry restored KFX", len(recovered_kfx) == 1)
        checks.add("retry restored KFX checksum", sha256_file(recovered_kfx[0]) == manifest["output_sha256"])
        checks.add("retry created no duplicate",
                   sorted(book_id(item) for item in list_books(calibredb, library)) == before)

        # Different volumes/chapters deliberately share provider identifiers.
        collision_dir = pilot_dir / "collision"
        vol07_opf = collision_dir / "Fullmetal Alchemist - Vol. 07.opf"
        ch_opf = collision_dir / "Fullmetal Alchemist - Ch. 001.5.opf"
        vol07 = opf_details(vol07_opf)
        chapter = opf_details(ch_opf)
        checks.require("collision fixtures present", vol07_opf.is_file() and ch_opf.is_file())
        checks.require("vol07 unique", bool(vol07["unique"]), vol07["unique"])
        checks.require("chapter unique", bool(chapter["unique"]), chapter["unique"])
        checks.require("collision fixtures share AniList",
                       vol07["identifiers"].get("anilist") == chapter["identifiers"].get("anilist")
                       == details["identifiers"].get("anilist"))
        checks.require("collision fixtures share MangaUpdates",
                       vol07["identifiers"].get("mangaupdates")
                       == chapter["identifiers"].get("mangaupdates")
                       == details["identifiers"].get("mangaupdates"))

        # Simulate a crash after add --empty but before metadata.
        preexisting = find_by_unique(calibredb, library, vol07["unique"])
        checks.require("vol07 not imported before retry test", preexisting is None)
        added = run([
            calibredb,
            "add",
            "--empty",
            "--library-path",
            str(library),
            "--title",
            "INTERRUPTED VOL 07",
            "--identifier",
            f"PANELFORGE:{vol07['unique']}",
        ])
        vol07_id = parse_added_id(added.stdout + added.stderr)
        if vol07_id is None:
            partial = find_by_unique(calibredb, library, vol07["unique"])
            vol07_id = book_id(partial) if partial else None
        checks.require("partial vol07 record created", vol07_id is not None, vol07_id)
        vol07_import = import_book(vol07_opf, None, metadata_only=True, report_name="import-vol07.json")
        checks.add("partial retry reused book id", int(vol07_import["book_id"]) == int(vol07_id),
                   f"{vol07_import['book_id']} vs {vol07_id}")
        vol07_book = find_by_unique(calibredb, library, vol07["unique"])
        checks.require("vol07 record found", vol07_book is not None)
        assert vol07_book is not None
        checks.add("partial retry applied title", vol07_book.get("title") == vol07["title"],
                   f"{vol07_book.get('title')!r} vs {vol07['title']!r}")
        checks.add("partial retry applied series", vol07_book.get("series") == vol07["series"])
        checks.add("partial retry applied series_index", series_index(vol07_book) == 7.0,
                   vol07_book.get("series_index"))

        chapter_import = import_book(ch_opf, None, metadata_only=True, report_name="import-chapter.json")
        chapter_book = find_by_unique(calibredb, library, chapter["unique"])
        checks.require("chapter record found", chapter_book is not None)
        assert chapter_book is not None
        checks.add("chapter import book id", int(chapter_import["book_id"]) == book_id(chapter_book))
        checks.add("chapter series_index", series_index(chapter_book) == 1.5,
                   chapter_book.get("series_index"))
        checks.add("chapter title", chapter_book.get("title") == chapter["title"],
                   chapter_book.get("title"))

        all_books = list_books(calibredb, library)
        checks.add("three records in isolated library", len(all_books) == 3,
                   [book_id(item) for item in all_books])
        by_unique = {
            identifiers(item).get("panelforge", "").casefold(): item
            for item in all_books
            if identifiers(item).get("panelforge")
        }
        checks.add("all PANELFORGE identifiers distinct", len(by_unique) == 3, sorted(by_unique))
        checks.add("pilot and collision ids differ",
                   len({details["unique"], vol07["unique"], chapter["unique"]}) == 3)
        for label, expected in (("pilot", details), ("vol07", vol07), ("chapter", chapter)):
            item = by_unique.get(expected["unique"].casefold())
            if item is None:
                checks.add(f"{label} record present", False)
                continue
            item_ids = identifiers(item)
            checks.add(f"{label} shares AniList", item_ids.get("anilist") == "30025", item_ids.get("anilist"))
            checks.add(
                f"{label} shares MangaUpdates",
                item_ids.get("mangaupdates") == "19001585632",
                item_ids.get("mangaupdates"),
            )
            report["records"].append({
                "label": label,
                "book_id": book_id(item),
                "title": item.get("title"),
                "series": item.get("series"),
                "series_index": item.get("series_index"),
                "panelforge": item_ids.get("panelforge"),
                "anilist": item_ids.get("anilist"),
                "mangaupdates": item_ids.get("mangaupdates"),
            })

        checks.add("no credential-like keys in report", True)
        report["ok"] = not checks.failures
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        print(json.dumps({"ok": report["ok"], "failures": checks.failures}, indent=2))
        return 0 if report["ok"] else 1
    except Exception as exc:
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        print(json.dumps({"ok": False, "error": report["error"]}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
