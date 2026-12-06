#!/usr/bin/env python3
"""PanelForge ingestion adapter for CWA's CWA_INGEST_PROCESSOR_CMD hook.

Administrator-owned and installed outside PanelForge. Ordinary files are
delegated unchanged to CWA's original ingest processor. Files carrying a
PanelForge request are validated, imported through the original processor, and
verified using read-only Calibre CLI queries. This adapter never writes the
Calibre library itself.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

VERSION = "1.0.2"
SCHEMA = "panelforge.cwa-request"
CONFIRM_SCHEMA = "panelforge.cwa-confirmation"
ERROR_SCHEMA = "panelforge.cwa-error"


def _env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default)).expanduser()


EXCHANGE = _env_path("PANELFORGE_EXCHANGE_DIR", "/cwa-book-ingest/panelforge")
LIBRARY = _env_path("PANELFORGE_CWA_LIBRARY", "/calibre-library")
CALIBREDB = os.environ.get("PANELFORGE_CWA_CALIBREDB", "/app/calibre/calibredb")
ORIGINAL = os.environ.get(
    "PANELFORGE_CWA_ORIGINAL_PROCESSOR",
    "/app/calibre-web-automated/scripts/ingest_processor.py",
)
READY = EXCHANGE / ".panelforge" / "adapter-ready.json"
LOCK = EXCHANGE / ".panelforge" / "adapter.lock"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _under(root: Path, value: str) -> Path | None:
    try:
        root_resolved = root.resolve()
        if not value or Path(value).is_absolute():
            return None
        path = (root / value).resolve()
        if path != root_resolved and root_resolved not in path.parents:
            return None
        return path
    except OSError:
        return None


def _calibre_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("HOME", "/config")
    env.setdefault("CALIBRE_CONFIG_DIRECTORY", "/config/.config/calibre")
    return env


def _delegate(filepath: str) -> int:
    original = Path(ORIGINAL)
    if not original.is_file():
        print(f"PanelForge adapter: original processor missing: {original}", file=sys.stderr)
        return 1
    if original.suffix == ".py":
        command = [sys.executable, str(original), filepath]
    else:
        command = [str(original), filepath]
    print("PanelForge adapter: delegating to original ingest processor", file=sys.stderr)
    return subprocess.call(command, env=_calibre_env())


def _request_for(filepath: Path) -> tuple[Path | None, dict | None]:
    if filepath.suffix.casefold() != ".kfx":
        return None, None
    request_id = filepath.stem
    path = EXCHANGE / ".panelforge" / "requests" / f"{request_id}.json"
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot read request {path}: {exc}") from exc
    if data.get("schema") != SCHEMA:
        raise RuntimeError("request schema mismatch")
    declared = str(data.get("request_id") or "")
    if declared and declared != request_id:
        raise RuntimeError("request id does not match the delivered filename")
    return path, data


def _valid_request(filepath: Path, request: dict) -> tuple[Path, Path, Path, dict]:
    kfx = _under(EXCHANGE, str(request.get("kfx") or ""))
    opf = _under(EXCHANGE, str(request.get("opf") or ""))
    cover = _under(EXCHANGE, str(request.get("cover") or ""))
    if kfx is None or opf is None or cover is None:
        raise RuntimeError("request path escapes exchange")
    if kfx != filepath.resolve():
        raise RuntimeError("request KFX path does not match delivered file")
    if not kfx.is_file() or not opf.is_file() or not cover.is_file():
        raise RuntimeError("request file is missing")
    digest = _sha(kfx)
    if digest != str(request.get("kfx_sha256") or ""):
        raise RuntimeError("KFX checksum mismatch")
    if _sha(opf) != str(request.get("opf_sha256") or ""):
        raise RuntimeError("OPF checksum mismatch")
    if _sha(cover) != str(request.get("cover_sha256") or ""):
        raise RuntimeError("cover checksum mismatch")
    expected = request.get("metadata") or {}
    opf_meta = _opf_metadata(opf)
    if not opf_meta["title"] or opf_meta["title"] != str(expected.get("title") or ""):
        raise RuntimeError("OPF title is missing or does not match the request")
    if sorted(opf_meta["authors"]) != sorted(str(a) for a in (expected.get("authors") or [])):
        raise RuntimeError("OPF creators do not match the request")
    if str(opf_meta["series"] or "") != str(expected.get("series") or ""):
        raise RuntimeError("OPF series does not match the request")
    expected_index = expected.get("series_index")
    if expected_index is not None:
        try:
            if float(opf_meta["series_index"]) != float(expected_index):
                raise RuntimeError("OPF series index does not match the request")
        except (TypeError, ValueError) as exc:
            raise RuntimeError("OPF series index is invalid") from exc
    expected_ids = {
        str(k).casefold(): str(v) for k, v in (expected.get("identifiers") or {}).items()
    }
    for key, value in expected_ids.items():
        if opf_meta["identifiers"].get(key) != value:
            raise RuntimeError(f"OPF identifier {key} does not match the request")
    return kfx, opf, cover, opf_meta


def _opf_metadata(path: Path) -> dict:
    root = ET.parse(path).getroot()
    title = ""
    authors = []
    series = ""
    series_index = None
    identifiers = {}
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        text = (element.text or "").strip()
        if tag == "title" and not title:
            title = text
        elif tag == "creator" and text:
            authors.append(text)
        elif tag == "identifier":
            scheme = (
                element.attrib.get("{http://www.idpf.org/2007/opf}scheme")
                or element.attrib.get("scheme")
                or ""
            ).casefold()
            if scheme and text:
                identifiers[scheme] = text
        elif tag == "meta":
            name = (element.attrib.get("name") or "").lower()
            content = (element.attrib.get("content") or "").strip()
            if name == "calibre:series":
                series = content
            elif name == "calibre:series_index" and content:
                try:
                    series_index = float(content)
                except ValueError:
                    pass
    return {
        "title": title,
        "authors": authors,
        "series": series,
        "series_index": series_index,
        "identifiers": identifiers,
    }


def _float_or_none(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _required_identifiers(request: dict, opf_meta: dict) -> dict[str, str]:
    required = {
        str(key).casefold(): str(value)
        for key, value in ((request.get("metadata") or {}).get("identifiers") or {}).items()
        if value is not None
    }
    for key in (
        "panelforge", "panelforge-logical", "panelforge-sha256",
        "panelforge-volume", "panelforge-chapter", "panelforge-edition",
    ):
        value = (opf_meta.get("identifiers") or {}).get(key)
        if value:
            required[key] = str(value)
    logical = str(request.get("logical_id") or "")
    if logical:
        required["panelforge-logical"] = logical
    return required


def _validate_immutable_identity(request: dict, book: dict, opf_meta: dict) -> None:
    """Validate identity that CWA enrichment must never change."""
    request_id = str(request.get("request_id") or "")
    logical = str(request.get("logical_id") or "")
    if not logical:
        raise RuntimeError(f"request {request_id} has no logical identifier")
    actual_ids = _identifiers(book)
    if actual_ids.get("panelforge-logical", "").casefold() != logical.casefold():
        raise RuntimeError("logical identifier is missing or does not match")

    required = _required_identifiers(request, opf_meta)
    for key, value in required.items():
        if key == "panelforge-logical":
            continue
        if actual_ids.get(key) != value:
            raise RuntimeError(f"immutable identifier {key} is missing or does not match")

    expected_sha = str(request.get("kfx_sha256") or "")
    actual_sha = _kfx_sha(book)
    if not expected_sha or actual_sha != expected_sha:
        raise RuntimeError("KFX checksum does not match the imported record")

    if not str(book.get("title") or "").strip():
        raise RuntimeError("imported record has no display title")


def _catalog_mismatches(request: dict, book: dict) -> list[str]:
    metadata = request.get("metadata") or {}
    expected_series = str(metadata.get("series") or "")
    actual_series = str(book.get("series") or "")
    expected_index = _float_or_none(metadata.get("series_index"))
    actual_index = _float_or_none(book.get("series_index"))
    mismatches = []
    if actual_series != expected_series:
        mismatches.append("series")
    if expected_index != actual_index:
        mismatches.append("series_index")
    return mismatches


def _validate_imported_identity(request: dict, book: dict, opf_meta: dict) -> None:
    """Full post-import validation after any authoritative catalog correction."""
    _validate_immutable_identity(request, book, opf_meta)
    mismatches = _catalog_mismatches(request, book)
    if mismatches:
        labels = ["series index" if item == "series_index" else item
                  for item in mismatches]
        raise RuntimeError(
            "imported " + " and ".join(labels) + " do not match the request"
        )


def _calibredb_set_catalog(book_id: int, *, series: str | None,
                           series_index: float | None) -> None:
    fields = []
    if series is not None:
        fields.extend(["--field", f"series:{series}"])
    if series_index is not None:
        fields.extend(["--field", f"series_index:{format(series_index, 'g')}"])
    if not fields:
        return
    command = [
        CALIBREDB, "set_metadata", str(book_id),
        "--library-path", str(LIBRARY), *fields,
    ]
    last_error = ""
    for attempt in range(3):
        result = subprocess.run(
            command, text=True, capture_output=True, env=_calibre_env(),
        )
        if result.returncode == 0:
            return
        last_error = (result.stderr or result.stdout or "").strip()
        if "database is locked" not in last_error.casefold() or attempt == 2:
            break
        time.sleep(0.5)
    raise RuntimeError(f"calibredb metadata correction failed: {last_error}")


def _correct_catalog_identity(request: dict, book: dict, opf_meta: dict) -> dict:
    """Correct only authoritative series/index after immutable identity passes.

    The adapter holds its exchange lock for the whole invocation. CWA owns the
    library ingestion lock; calibredb is used for the supported metadata update,
    followed by a fresh read and full validation.
    """
    _validate_immutable_identity(request, book, opf_meta)
    mismatches = _catalog_mismatches(request, book)
    if not mismatches:
        return book
    metadata = request.get("metadata") or {}
    expected_series = str(metadata.get("series") or "")
    expected_index = _float_or_none(metadata.get("series_index"))
    if "series" in mismatches and not expected_series:
        raise RuntimeError("refusing to clear an enriched series without authoritative series")
    if "series_index" in mismatches and expected_index is None:
        raise RuntimeError("refusing to clear an enriched series index without authoritative index")

    print(
        "PanelForge adapter: correcting authoritative catalog fields "
        f"for book {book.get('id')}: {', '.join(mismatches)}",
        file=sys.stderr,
    )
    _calibredb_set_catalog(
        int(book.get("id") or 0),
        series=expected_series if "series" in mismatches else None,
        series_index=expected_index if "series_index" in mismatches else None,
    )
    books = _calibredb_books()
    _, matches, _ = _matches(request, books)
    if len(matches) != 1:
        raise RuntimeError("catalog correction did not leave exactly one logical record")
    corrected = matches[0]
    _validate_imported_identity(request, corrected, opf_meta)
    return corrected


def _validate_or_correct_imported(request: dict, book: dict, opf_meta: dict) -> dict:
    _validate_immutable_identity(request, book, opf_meta)
    if _catalog_mismatches(request, book):
        return _correct_catalog_identity(request, book, opf_meta)
    return book


def _calibredb_books() -> list[dict]:
    command = [
        CALIBREDB, "list", "--library-path", str(LIBRARY),
        "--for-machine", "--fields",
        "title,authors,series,series_index,identifiers,formats,cover",
    ]
    result = subprocess.run(command, text=True, capture_output=True, check=True, env=_calibre_env())
    text = result.stdout.strip()
    if not text:
        return []
    # Calibre may print upgrade/warning text around the JSON. Decode from the
    # first JSON array and ignore any trailing status lines.
    start = text.find("[")
    if start < 0:
        raise RuntimeError("calibredb list returned no JSON array")
    try:
        data, _end = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"calibredb list returned invalid JSON: {exc}") from exc
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _identifiers(book: dict) -> dict[str, str]:
    raw = book.get("identifiers") or {}
    if isinstance(raw, dict):
        return {str(k).casefold(): str(v) for k, v in raw.items() if v is not None}
    return {}


def _format_paths(book: dict) -> list[Path]:
    raw = book.get("formats") or []
    values = raw if isinstance(raw, list) else [raw]
    result = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("path") or value.get("name")
        if value:
            result.append(Path(str(value)))
    return result


def _kfx_sha(book: dict) -> str | None:
    for path in _format_paths(book):
        if path.suffix.casefold() == ".kfx" and path.is_file():
            return _sha(path)
    return None


def _matches(request: dict, books: list[dict]) -> tuple[str, list[dict], list[dict]]:
    logical = str(request.get("logical_id") or "").casefold()
    id_matches = []
    for book in books:
        ids = _identifiers(book)
        if logical and ids.get("panelforge-logical", "").casefold() == logical:
            id_matches.append(book)
    title = str((request.get("metadata") or {}).get("title") or "").casefold()
    authors = {
        str(a).casefold()
        for a in ((request.get("metadata") or {}).get("authors") or [])
        if str(a).strip()
    }
    title_matches = []
    for book in books:
        book_title = str(book.get("title") or "").casefold()
        raw_authors = book.get("authors") or []
        if isinstance(raw_authors, str):
            raw_authors = [raw_authors]
        book_authors = {
            str(a).casefold() for a in raw_authors
            if str(a).strip()
        }
        if title and book_title == title and (not authors or authors & book_authors):
            title_matches.append(book)
    return logical, id_matches, title_matches


def _request_state(request_id: str) -> dict | None:
    path = EXCHANGE / ".panelforge" / "attempts" / f"{request_id}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _attempt(request_id: str, state: dict) -> None:
    _write_json(EXCHANGE / ".panelforge" / "attempts" / f"{request_id}.json", state)


def _confirm(request_id: str, request: dict, book: dict) -> None:
    _write_json(EXCHANGE / ".panelforge" / "confirmations" / f"{request_id}.json", {
        "schema": CONFIRM_SCHEMA,
        "version": 1,
        "request_id": request_id,
        "logical_id": request.get("logical_id"),
        "kfx_sha256": request.get("kfx_sha256"),
        "cwa_book_id": int(book.get("id") or 0),
        "title": book.get("title"),
        "identifiers": _identifiers(book),
        "confirmed_at": _now(),
    })


def _error(request_id: str, request: dict | None, message: str, *, uncertain: bool = False) -> None:
    _write_json(EXCHANGE / ".panelforge" / "errors" / f"{request_id}.json", {
        "schema": ERROR_SCHEMA,
        "version": 1,
        "request_id": request_id,
        "logical_id": (request or {}).get("logical_id"),
        "kfx_sha256": (request or {}).get("kfx_sha256"),
        "uncertain": bool(uncertain),
        "message": message,
        "created_at": _now(),
    })


def _handle_exchange(filepath: Path) -> int:
    request_path, request = _request_for(filepath)
    if request is None or request_path is None:
        # Files under the PanelForge exchange are managed imports. Never let a
        # missing/racing request fall through to filename-only ingestion.
        print("PanelForge adapter: exchange file has no request; retrying later", file=sys.stderr)
        return 2
    request_id = filepath.stem
    state = _request_state(request_id) or {}
    attempts = int(state.get("attempts") or 0) + 1
    try:
        _kfx, _opf, _cover, opf_meta = _valid_request(filepath, request)
    except Exception as exc:
        _error(request_id, request, str(exc), uncertain=False)
        return 1
    plugin_ok, plugin_error = _plugin_ready()
    if not plugin_ok:
        _error(request_id, request, plugin_error, uncertain=False)
        return 1
    books = _calibredb_books()
    _, id_matches, title_matches = _matches(request, books)
    if len(id_matches) > 1:
        _error(request_id, request, "multiple Calibre records carry the PANELFORGE identifier", uncertain=True)
        return 1
    if id_matches:
        book = id_matches[0]
        try:
            book = _validate_or_correct_imported(request, book, opf_meta)
        except RuntimeError as exc:
            _error(request_id, request, str(exc), uncertain=True)
            _attempt(request_id, {"state": "conflict", "attempts": attempts, "updated_at": _now()})
            return 1
        _confirm(request_id, request, book)
        _attempt(request_id, {"state": "confirmed", "attempts": attempts, "updated_at": _now()})
        return 0
    if title_matches:
        _error(
            request_id, request,
            "an existing record matches title/author without the PANELFORGE identifier; "
            "automatic import stopped to avoid a duplicate",
            uncertain=True,
        )
        _attempt(request_id, {"state": "uncertain", "attempts": attempts, "updated_at": _now()})
        return 1
    if state.get("state") in {"uncertain", "conflict"}:
        return 1
    _attempt(request_id, {
        "state": "delegating", "attempts": attempts, "started_at": _now(),
        "kfx_sha256": request.get("kfx_sha256"),
    })
    code = _delegate(str(filepath))
    if code != 0:
        _attempt(request_id, {
            "state": "delegated" if code not in {2, 124} else "retry",
            "attempts": attempts, "exit_code": code, "updated_at": _now(),
        })
        return code
    books = _calibredb_books()
    _, id_matches, _ = _matches(request, books)
    if len(id_matches) > 1:
        _error(request_id, request, "multiple records after import", uncertain=True)
        return 1
    if not id_matches:
        _error(request_id, request, "import completed without the PANELFORGE identifier", uncertain=True)
        _attempt(request_id, {"state": "uncertain", "attempts": attempts, "updated_at": _now()})
        return 1
    book = id_matches[0]
    try:
        book = _validate_or_correct_imported(request, book, opf_meta)
    except RuntimeError as exc:
        _error(request_id, request, str(exc), uncertain=True)
        _attempt(request_id, {"state": "uncertain", "attempts": attempts, "updated_at": _now()})
        return 1
    _confirm(request_id, request, book)
    _attempt(request_id, {
        "state": "confirmed", "attempts": attempts, "updated_at": _now(),
        "cwa_book_id": int(book.get("id") or 0),
    })
    return 0


def _plugin_ready() -> tuple[bool, str]:
    try:
        result = subprocess.run(
            [str(Path(CALIBREDB).with_name("calibre-customize")), "-l"],
            text=True, capture_output=True, check=True, env=_calibre_env(),
        )
    except Exception as exc:
        return False, f"plugin check failed: {exc}"
    if "PanelForge Metadata Reader" not in result.stdout:
        return False, "PanelForge Metadata Reader plugin is not installed"
    match = re.search(r"PanelForge Metadata Reader\s+\(([^)]+)\)", result.stdout)
    if match and "1, 0, 0" not in match.group(1):
        return False, f"PanelForge Metadata Reader version mismatch: {match.group(1)}"
    return True, match.group(1) if match else ""


def _self_check() -> int:
    problems = []
    if not EXCHANGE.is_dir():
        problems.append(f"exchange missing: {EXCHANGE}")
    if not LIBRARY.is_dir():
        problems.append(f"library missing: {LIBRARY}")
    if not Path(CALIBREDB).is_file():
        problems.append(f"calibredb missing: {CALIBREDB}")
    if not Path(ORIGINAL).is_file():
        problems.append(f"original processor missing: {ORIGINAL}")
    plugins = ""
    plugin_version = ""
    try:
        result = subprocess.run(
            [str(Path(CALIBREDB).with_name("calibre-customize")), "-l"],
            text=True, capture_output=True, check=True, env=_calibre_env(),
        )
        plugins = result.stdout
        if "PanelForge Metadata Reader" not in plugins:
            problems.append("PanelForge Metadata Reader plugin is not installed")
        else:
            match = re.search(r"PanelForge Metadata Reader\s+\(([^)]+)\)", plugins)
            raw_version = match.group(1) if match else ""
            plugin_version = ".".join(part.strip() for part in raw_version.split(",")) if raw_version else ""
            if plugin_version and plugin_version != "1.0.0":
                problems.append(f"PanelForge Metadata Reader version mismatch: {raw_version}")
    except Exception as exc:
        problems.append(f"plugin check failed: {exc}")
    if problems:
        _write_json(READY, {
            "schema": "panelforge.cwa-adapter-ready", "version": VERSION,
            "ready": False, "problems": problems, "checked_at": _now(),
        })
        print("\n".join(problems), file=sys.stderr)
        return 1
    _write_json(READY, {
        "schema": "panelforge.cwa-adapter-ready", "version": VERSION,
        "ready": True, "exchange": str(EXCHANGE), "library": str(LIBRARY),
        "plugin_version": plugin_version, "checked_at": _now(),
    })
    print("PanelForge CWA adapter ready")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: panelforge_cwa_adapter.py FILE | --self-check", file=sys.stderr)
        return 2
    if argv[1] == "--self-check":
        return _self_check()
    filepath = Path(argv[1])
    if not filepath.is_file():
        return 2
    if os.environ.get("PANELFORGE_CWA_DEBUG"):
        print(f"PanelForge adapter debug: exchange={EXCHANGE.resolve()} file={filepath.resolve()} under={EXCHANGE.resolve() in filepath.resolve().parents} request={filepath.stem} exists={(EXCHANGE / '.panelforge' / 'requests' / (filepath.stem + '.json')).is_file()}", file=sys.stderr)
    try:
        EXCHANGE.mkdir(parents=True, exist_ok=True)
        (EXCHANGE / ".panelforge").mkdir(exist_ok=True)
        with LOCK.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                if EXCHANGE.resolve() not in filepath.resolve().parents:
                    return _delegate(str(filepath))
                return _handle_exchange(filepath)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    except Exception as exc:
        print(f"PanelForge adapter failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
