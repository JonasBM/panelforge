"""Optional checksum-addressed exchange with CWA's normal ingest processor.

PanelForge writes a request, sidecars and KFX into the shared /exchange mount.
The administrator-owned CWA adapter validates the request and delegates the KFX
to CWA's original ingest processor. CWA remains the library writer; PanelForge
only reads durable confirmations/errors from the exchange.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as SafeET

from ..metadata.model import BookMetadata
from ..organization.identity import LogicalIdentity
from .db import Database
from .settings import ServiceSettings

REQUEST_SCHEMA = "panelforge.cwa-request"
CONFIRM_SCHEMA = "panelforge.cwa-confirmation"
ERROR_SCHEMA = "panelforge.cwa-error"
READY_SCHEMA = "panelforge.cwa-adapter-ready"
ADAPTER_VERSION = "1.0.0"
PLUGIN_VERSION = "1.0.0"
log = logging.getLogger("panelforge.cwa")


class CwaError(RuntimeError):
    pass


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_atomic(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def _exchange(settings: ServiceSettings) -> Path:
    return settings.cwa.exchange_dir


def _panelforge_dir(settings: ServiceSettings) -> Path:
    return _exchange(settings) / ".panelforge"


def _ready(settings: ServiceSettings) -> dict[str, Any] | None:
    path = _panelforge_dir(settings) / "adapter-ready.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("schema") != READY_SCHEMA or not data.get("ready"):
        return None
    if str(data.get("version") or "") != ADAPTER_VERSION:
        return None
    plugin_version = str(data.get("plugin_version") or "")
    if plugin_version and PLUGIN_VERSION not in plugin_version:
        return None
    try:
        checked_at = datetime.fromisoformat(str(data.get("checked_at") or ""))
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=UTC)
        age_hours = (datetime.now(UTC) - checked_at).total_seconds() / 3600
    except (TypeError, ValueError):
        return None
    if age_hours < 0:
        # A future timestamp is not a valid readiness record.
        return None
    data["_checked_age_hours"] = age_hours
    data["_stale"] = age_hours > settings.cwa.readiness_max_age_hours
    return data


def readiness(settings: ServiceSettings) -> dict[str, Any]:
    ready = _ready(settings)
    return {
        "exchange_dir": str(_exchange(settings)),
        "exchange_exists": _exchange(settings).is_dir(),
        "adapter_ready": ready is not None,
        "adapter_stale": bool(ready and ready.get("_stale")),
        "readiness_age_hours": (
            round(float(ready.get("_checked_age_hours") or 0), 1) if ready else None
        ),
        "readiness_max_age_hours": settings.cwa.readiness_max_age_hours,
        "adapter": ready or {},
        "plugin_asset_version": PLUGIN_VERSION,
        "adapter_asset_version": ADAPTER_VERSION,
    }


def _opf_unique(opf_bytes: bytes) -> str:
    root = SafeET.fromstring(opf_bytes)
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "identifier" and element.attrib.get("id") == "panelforge-id":
            return (element.text or "").strip()
    return ""


def _safe_name(value: str, fallback: str = "book") -> str:
    text = re.sub(r"[\x00-\x1f/\\]+", " ", value or "").strip()
    return text[:100] or fallback


def _logical_id(book: dict[str, Any], metadata: BookMetadata,
                db: Database) -> str:
    logical = db.get_logical_book(int(book["id"])) if book.get("id") else None
    if logical and logical.get("logical_id"):
        return str(logical["logical_id"])
    identity = LogicalIdentity(
        series=metadata.series or str(book.get("series") or ""),
        language=metadata.language,
        publication_type="manga",
        volume=metadata.volume or str(book.get("volume") or ""),
        chapter=metadata.chapter or str(book.get("chapter") or ""),
        chapter_kind=metadata.chapter_kind,
    )
    if book.get("id"):
        db.upsert_logical_book(
            int(book["id"]), logical_id=identity.logical_id, source_kind="archive",
            language=metadata.language, publication_type=identity.publication_type,
        )
    return identity.logical_id


def _metadata_payload(metadata: BookMetadata, opf_bytes: bytes) -> dict[str, Any]:
    identifiers = {str(k): str(v) for k, v in metadata.identifiers.items()}
    for key, value in metadata.external_ids.to_dict().items():
        identifiers.setdefault(key, str(value))
    unique = _opf_unique(opf_bytes)
    if unique:
        identifiers["panelforge"] = unique
    return {
        "title": metadata.display_title or metadata.title,
        "authors": list(metadata.authors),
        "series": metadata.series,
        "series_index": metadata.volume_sort if metadata.volume_sort is not None else metadata.chapter_sort,
        "identifiers": identifiers,
    }


def _confirmation_path(settings: ServiceSettings, request_id: str) -> Path:
    return _panelforge_dir(settings) / "confirmations" / f"{request_id}.json"


def _error_path(settings: ServiceSettings, request_id: str) -> Path:
    return _panelforge_dir(settings) / "errors" / f"{request_id}.json"


def _request_path(settings: ServiceSettings, request_id: str) -> Path:
    return _panelforge_dir(settings) / "requests" / f"{request_id}.json"


def _request_id(logical_id: str, digest: str) -> str:
    """Content-addressed request identity: stable across retries."""
    return f"{logical_id}-{digest}"


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _request_id_for_record(record: dict[str, Any]) -> str:
    return Path(str(record.get("ingest_name") or "")).stem


def _same_logical(left: Any, right: Any) -> bool:
    return str(left or "").casefold() == str(right or "").casefold()


def _record_logical_id(settings: ServiceSettings, db: Database,
                       record: dict[str, Any]) -> str:
    logical = db.get_logical_book(int(record["book_id"]))
    if logical and logical.get("logical_id"):
        return str(logical["logical_id"])
    request = _read_json(_request_path(settings, _request_id_for_record(record)))
    if request and request.get("schema") == REQUEST_SCHEMA:
        return str(request.get("logical_id") or "")
    return ""


def _confirmation_matches(data: dict[str, Any] | None, kfx_sha256: str,
                          logical_id: str) -> bool:
    if not data or data.get("schema") != CONFIRM_SCHEMA:
        return False
    if str(data.get("kfx_sha256") or "") != kfx_sha256:
        return False
    confirmation_logical = str(data.get("logical_id") or "")
    return not (
        logical_id and confirmation_logical
        and not _same_logical(confirmation_logical, logical_id)
    )


def _confirmation_conflicts(data: dict[str, Any] | None, kfx_sha256: str,
                            logical_id: str) -> bool:
    if not data or data.get("schema") != CONFIRM_SCHEMA:
        return False
    if str(data.get("kfx_sha256") or "") != kfx_sha256:
        return False
    confirmation_logical = str(data.get("logical_id") or "")
    return bool(logical_id and confirmation_logical
                and not _same_logical(confirmation_logical, logical_id))


def _error_matches(data: dict[str, Any] | None, kfx_sha256: str,
                   logical_id: str, *, allow_missing_kfx: bool = False) -> bool:
    if not data or data.get("schema") != ERROR_SCHEMA:
        return False
    error_kfx = str(data.get("kfx_sha256") or "")
    if error_kfx != kfx_sha256 and not (allow_missing_kfx and not error_kfx):
        return False
    error_logical = str(data.get("logical_id") or "")
    return not (
        logical_id and error_logical
        and not _same_logical(error_logical, logical_id)
    )


def _confirmation_index(settings: ServiceSettings) -> list[tuple[str, dict[str, Any]]]:
    directory = _panelforge_dir(settings) / "confirmations"
    if not directory.is_dir():
        return []
    result: list[tuple[str, dict[str, Any]]] = []
    for path in sorted(directory.glob("*.json")):
        data = _read_json(path)
        if data and data.get("schema") == CONFIRM_SCHEMA:
            result.append((path.stem, data))
    return result


def _error_index(settings: ServiceSettings) -> list[tuple[str, dict[str, Any]]]:
    directory = _panelforge_dir(settings) / "errors"
    if not directory.is_dir():
        return []
    result: list[tuple[str, dict[str, Any]]] = []
    for path in sorted(directory.glob("*.json")):
        data = _read_json(path)
        if data and data.get("schema") == ERROR_SCHEMA:
            result.append((path.stem, data))
    return result


def _matching_confirmations(
    settings: ServiceSettings, kfx_sha256: str, logical_id: str,
    *, request_id: str = "", index: list[tuple[str, dict[str, Any]]] | None = None,
) -> tuple[list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]]]:
    matches: list[tuple[str, dict[str, Any]]] = []
    conflicts: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    if request_id:
        current = _read_json(_confirmation_path(settings, request_id))
        if _confirmation_matches(current, kfx_sha256, logical_id):
            matches.append((request_id, current or {}))
            seen.add(request_id)
        elif _confirmation_conflicts(current, kfx_sha256, logical_id):
            conflicts.append((request_id, current or {}))
            seen.add(request_id)
    for candidate_id, data in (index if index is not None
                               else _confirmation_index(settings)):
        if candidate_id in seen:
            continue
        if _confirmation_matches(data, kfx_sha256, logical_id):
            matches.append((candidate_id, data))
        # A confirmation for the same byte-identical KFX but a different
        # logical publication is unrelated. Only a conflict at the current
        # request path is unsafe.
    return matches, conflicts


def _archive_errors_for_revision(
    settings: ServiceSettings, kfx_sha256: str, logical_id: str
) -> None:
    """Archive matching old errors before an explicit uncertain recovery."""
    destination = (_panelforge_dir(settings) / "resolved" /
                   datetime.now(UTC).strftime("%Y%m%dT%H%M%S"))
    for request_id, data in _error_index(settings):
        if _error_matches(data, kfx_sha256, logical_id, allow_missing_kfx=False):
            source = _error_path(settings, request_id)
            try:
                destination.mkdir(parents=True, exist_ok=True)
                os.replace(source, destination / source.name)
            except OSError:
                pass


def _matching_errors(
    settings: ServiceSettings, kfx_sha256: str, logical_id: str,
    *, request_id: str = "", index: list[tuple[str, dict[str, Any]]] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    matches: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    if request_id:
        current = _read_json(_error_path(settings, request_id))
        if _error_matches(current, kfx_sha256, logical_id, allow_missing_kfx=True):
            matches.append((request_id, current or {}))
            seen.add(request_id)
    for candidate_id, data in (index if index is not None else _error_index(settings)):
        if candidate_id in seen:
            continue
        if _error_matches(data, kfx_sha256, logical_id, allow_missing_kfx=False):
            matches.append((candidate_id, data))
    return matches


def _confirm_from_feedback(
    settings: ServiceSettings, db: Database, *, book_id: int,
    kfx_sha256: str, logical_id: str, request_id: str,
    index: list[tuple[str, dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    matches, conflicts = _matching_confirmations(
        settings, kfx_sha256, logical_id, request_id=request_id, index=index,
    )
    if matches:
        cwa_ids = {int(data.get("cwa_book_id") or 0) for _request, data in matches}
        if 0 in cwa_ids or len(cwa_ids) > 1:
            message = (
                "multiple conflicting CWA confirmations for the same KFX revision"
                if len(cwa_ids) > 1 else "CWA confirmation has no library record id"
            )
            db.mark_cwa_uncertain(book_id, message)
            raise CwaError(message)
        confirmed_id, _data = matches[0]
        db.mark_cwa_confirmed(
            book_id, cwa_book_id=next(iter(cwa_ids)),
            ingest_name=f"{confirmed_id}.kfx",
        )
        return {"status": "confirmed", "request_id": confirmed_id,
                "cwa_book_id": next(iter(cwa_ids))}
    if conflicts:
        message = "CWA confirmation logical identifier does not match this publication"
        db.mark_cwa_uncertain(book_id, message)
        raise CwaError(message)
    return None


def _raise_recorded_error(db: Database, book_id: int,
                          matches: list[tuple[str, dict[str, Any]]]) -> None:
    if not matches:
        return
    uncertain = [data for _request, data in matches if data.get("uncertain")]
    chosen = (uncertain or [data for _request, data in matches])[-1]
    message = str(chosen.get("message") or "CWA adapter error")
    if uncertain:
        db.mark_cwa_uncertain(book_id, message)
    else:
        db.mark_cwa_failed(book_id, message)
    raise CwaError(message)


def _copy_kfx_atomic(source: Path, destination: Path) -> str:
    incoming = destination.parent
    incoming.mkdir(parents=True, exist_ok=True)
    tmp = incoming / f".{destination.name}.{uuid.uuid4().hex}.part"
    try:
        with source.open("rb") as src, tmp.open("wb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        os.chmod(tmp, 0o644)
        digest = _sha(tmp)
        os.replace(tmp, destination)
        return digest
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def submit_book(
    settings: ServiceSettings,
    db: Database,
    *,
    book: dict[str, Any],
    kfx: Path,
    opf_bytes: bytes,
    cover_bytes: bytes,
    cover_extension: str,
    metadata: BookMetadata,
    force_redeliver: bool = False,
    force_uncertain: bool = False,
) -> dict[str, Any] | None:
    if not settings.cwa.enabled:
        return None
    if not _exchange(settings).is_dir():
        raise CwaError(f"CWA exchange directory is not mounted: {_exchange(settings)}")
    ready = _ready(settings)
    if ready is None:
        raise CwaError("CWA adapter readiness check has not passed")
    if not kfx.is_file():
        raise CwaError(f"KFX output is missing: {kfx}")
    digest = _sha(kfx)
    logical_id = _logical_id(book, metadata, db)
    book_id = int(book["id"])
    existing = db.get_cwa_handoff(book_id)
    same_revision = bool(existing and existing.get("kfx_sha256") == digest)
    existing_request_id = _request_id_for_record(existing) if same_revision and existing else ""
    request_id = existing_request_id or _request_id(logical_id, digest)
    if (existing and existing.get("status") == "uncertain"
            and not (same_revision and force_uncertain)):
        # An explicit recovery may only re-evaluate the same KFX revision.
        confirmed = _confirm_from_feedback(
            settings, db, book_id=book_id, kfx_sha256=digest,
            logical_id=logical_id, request_id=request_id,
        )
        if confirmed is not None:
            return confirmed
        raise CwaError("CWA handoff is uncertain and must be reconciled before resubmission")

    uncertain_recovery = bool(
        same_revision and force_uncertain and existing
        and existing.get("status") == "uncertain"
    )
    if uncertain_recovery:
        confirmed = _confirm_from_feedback(
            settings, db, book_id=book_id, kfx_sha256=digest,
            logical_id=logical_id, request_id=request_id,
        )
        if confirmed is not None:
            return confirmed
        # The adapter refuses a request whose attempt state is uncertain.
        # A one-off reconciliation identity gets a clean attempt while the
        # confirmation remains matched by logical ID and KFX SHA-256.
        request_id = (
            f"{logical_id}-{digest}-recover-{uuid.uuid4().hex[:12]}"
        )
        _archive_errors_for_revision(settings, digest, logical_id)

    if same_revision and existing and not uncertain_recovery:
        status = str(existing.get("status") or "")
        if status == "confirmed":
            return {
                "status": "confirmed", "request_id": request_id,
                "cwa_book_id": existing.get("cwa_book_id"),
            }
        confirmed = _confirm_from_feedback(
            settings, db, book_id=book_id, kfx_sha256=digest,
            logical_id=logical_id, request_id=request_id,
        )
        if confirmed is not None:
            return confirmed
        errors = _matching_errors(
            settings, digest, logical_id, request_id=request_id,
        )
        _raise_recorded_error(db, book_id, errors)
        if status == "submitted" and not force_redeliver:
            stored_request = _request_path(settings, request_id)
            incoming = _exchange(settings) / "incoming" / f"{request_id}.kfx"
            if stored_request.is_file() and incoming.is_file():
                return {"status": "submitted", "request_id": request_id,
                        "kfx_sha256": digest}

    suffix = cover_extension if cover_extension in {"jpg", "jpeg", "png", "gif", "webp"} else "jpg"
    opf_rel = f".panelforge/sidecars/{digest}.opf"
    cover_rel = f".panelforge/sidecars/{digest}.cover.{suffix}"
    opf_path = _exchange(settings) / opf_rel
    cover_path = _exchange(settings) / cover_rel
    if not opf_path.is_file() or _sha(opf_path) != hashlib.sha256(opf_bytes).hexdigest():
        _write_atomic(opf_path, opf_bytes)
    if not cover_path.is_file() or _sha(cover_path) != hashlib.sha256(cover_bytes).hexdigest():
        _write_atomic(cover_path, cover_bytes)
    metadata_payload = _metadata_payload(metadata, opf_bytes)
    _write_atomic(
        _panelforge_dir(settings) / "sidecars" / f"{digest}.json",
        _json_bytes({
            "schema": "panelforge.cwa-sidecar",
            "version": 1,
            "kfx_sha256": digest,
            "logical_id": logical_id,
            "opf": opf_rel,
            "opf_sha256": hashlib.sha256(opf_bytes).hexdigest(),
            "cover": cover_rel,
            "cover_sha256": hashlib.sha256(cover_bytes).hexdigest(),
            "cover_extension": suffix,
            "metadata": metadata_payload,
        }),
    )
    request = {
        "schema": REQUEST_SCHEMA,
        "version": 1,
        "request_id": request_id,
        "logical_id": logical_id,
        "source_revision": digest,
        "kfx": f"incoming/{request_id}.kfx",
        "kfx_sha256": digest,
        "kfx_size": kfx.stat().st_size,
        "opf": opf_rel,
        "opf_sha256": hashlib.sha256(opf_bytes).hexdigest(),
        "cover": cover_rel,
        "cover_sha256": hashlib.sha256(cover_bytes).hexdigest(),
        "cover_extension": suffix,
        "metadata": metadata_payload,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    request_path = _request_path(settings, request_id)
    _write_atomic(request_path, _json_bytes(request))
    destination = _exchange(settings) / "incoming" / f"{request_id}.kfx"
    copied = _copy_kfx_atomic(kfx, destination)
    if copied != digest:
        raise CwaError("copied KFX checksum mismatch")
    db.upsert_cwa_handoff(
        book_id, kfx_sha256=digest,
        ingest_name=f"{request_id}.kfx",
        sidecar_name=str(request_path.relative_to(_exchange(settings))),
    )
    confirmed = _confirm_from_feedback(
        settings, db, book_id=book_id, kfx_sha256=digest,
        logical_id=logical_id, request_id=request_id,
    )
    if confirmed is not None:
        return confirmed
    db.mark_cwa_submitted(book_id, ingest_name=f"{request_id}.kfx")
    return {"status": "submitted", "request_id": request_id, "kfx_sha256": digest}


def record_failure(settings: ServiceSettings, db: Database, *,
                   book: dict[str, Any], kfx: Path, error: str) -> None:
    if not settings.cwa.enabled or not kfx.is_file():
        return
    digest = _sha(kfx)
    request_id = f"{int(book['id'])}-{digest[:16]}"
    db.upsert_cwa_handoff(
        int(book["id"]), kfx_sha256=digest,
        ingest_name=f"{request_id}.kfx", sidecar_name=f".panelforge/requests/{request_id}.json",
    )
    db.mark_cwa_failed(int(book["id"]), error)


def reconcile(settings: ServiceSettings, db: Database) -> list[str]:
    if not settings.cwa.enabled:
        return []
    messages: list[str] = []
    records = db.list_cwa_handoffs(limit=10000)
    unresolved = [record for record in records if record["status"] != "confirmed"]
    if not unresolved:
        return messages
    confirmations = _confirmation_index(settings)
    errors = _error_index(settings)
    for record in unresolved:
        book_id = int(record["book_id"])
        kfx_sha256 = str(record.get("kfx_sha256") or "")
        logical_id = _record_logical_id(settings, db, record)
        request_id = _request_id_for_record(record)

        current_confirmation = _read_json(_confirmation_path(settings, request_id))
        if current_confirmation is not None and current_confirmation.get("schema") == CONFIRM_SCHEMA:
            if str(current_confirmation.get("kfx_sha256") or "") != kfx_sha256:
                message = "CWA confirmation does not match the current KFX revision"
                db.mark_cwa_uncertain(book_id, message)
                messages.append(f"CWA confirmation mismatch for book {book_id}")
                continue
            if (logical_id and current_confirmation.get("logical_id")
                    and not _same_logical(current_confirmation.get("logical_id"), logical_id)):
                message = "CWA confirmation logical identifier does not match this publication"
                db.mark_cwa_uncertain(book_id, message)
                messages.append(f"CWA confirmation logical mismatch for book {book_id}")
                continue

        matches, conflicts = _matching_confirmations(
            settings, kfx_sha256, logical_id,
            request_id=request_id, index=confirmations,
        )
        if matches:
            cwa_ids = {int(data.get("cwa_book_id") or 0) for _rid, data in matches}
            if 0 in cwa_ids or len(cwa_ids) > 1:
                message = (
                    "multiple conflicting CWA confirmations for the same KFX revision"
                    if len(cwa_ids) > 1 else "CWA confirmation has no library record id"
                )
                db.mark_cwa_uncertain(book_id, message)
                messages.append(f"CWA confirmation conflict for book {book_id}: {message}")
                continue
            confirmed_id, _data = matches[0]
            db.mark_cwa_confirmed(
                book_id, cwa_book_id=next(iter(cwa_ids)),
                ingest_name=f"{confirmed_id}.kfx",
            )
            messages.append(f"CWA confirmed book {book_id}")
            continue
        if conflicts:
            message = "CWA confirmation logical identifier does not match this publication"
            db.mark_cwa_uncertain(book_id, message)
            messages.append(f"CWA confirmation logical mismatch for book {book_id}")
            continue

        error_matches = _matching_errors(
            settings, kfx_sha256, logical_id,
            request_id=request_id, index=errors,
        )
        if error_matches:
            uncertain = [data for _rid, data in error_matches if data.get("uncertain")]
            chosen = (uncertain or [data for _rid, data in error_matches])[-1]
            message = str(chosen.get("message") or "CWA adapter error")
            if uncertain:
                db.mark_cwa_uncertain(book_id, message)
            else:
                db.mark_cwa_failed(book_id, message)
            messages.append(f"CWA error for book {book_id}: {message}")
            continue

        if record.get("status") in {"uncertain", "failed"}:
            continue
        submitted_at = record.get("submitted_at") or record.get("updated_at")
        if not submitted_at:
            continue
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(submitted_at)).total_seconds() / 60
        except ValueError:
            continue
        if age < settings.cwa.retry_minutes:
            continue
        if int(record.get("attempts") or 0) >= settings.cwa.max_attempts:
            db.mark_cwa_failed(
                book_id,
                "no CWA confirmation after retries; verify adapter and metadata reader readiness",
            )
            messages.append(f"CWA handoff failed for book {book_id}: no confirmation")
            continue
        try:
            if _retry_submitted(settings, db, record):
                messages.append(f"retried CWA handoff for book {book_id}")
        except CwaError as exc:
            current = db.get_cwa_handoff(book_id) or {}
            if current.get("status") not in {"uncertain", "failed", "confirmed"}:
                db.mark_cwa_uncertain(book_id, str(exc))
            messages.append(f"CWA retry stopped for book {book_id}: {exc}")
    return messages


def _retry_submitted(settings: ServiceSettings, db: Database,
                     record: dict[str, Any]) -> bool:
    book = db.get_book(int(record["book_id"]))
    if book is None:
        return False
    rel = str(book.get("output_relpath") or "")
    if not rel:
        return False
    kfx = settings.output_dir / rel
    opf = kfx.with_suffix(".opf")
    cover = None
    extension = ""
    for ext in ("jpg", "png", "gif", "webp"):
        candidate = kfx.with_name(kfx.stem + f".cover.{ext}")
        if candidate.is_file():
            cover = candidate
            extension = ext
            break
    metadata_data = db.get_book_metadata(int(book["id"]))
    if not kfx.is_file() or not opf.is_file() or cover is None or not metadata_data:
        db.mark_cwa_failed(int(book["id"]), "published output sidecars are incomplete for retry")
        return False
    try:
        metadata = BookMetadata.from_dict(metadata_data)
        submit_book(
            settings, db, book=book, kfx=kfx, opf_bytes=opf.read_bytes(),
            cover_bytes=cover.read_bytes(), cover_extension=extension, metadata=metadata,
            force_redeliver=True,
        )
        return True
    except CwaError:
        raise
    except Exception as exc:
        db.mark_cwa_failed(int(book["id"]), str(exc))
        return False


def recover_uncertain(settings: ServiceSettings, db: Database,
                      book_id: int) -> dict[str, Any]:
    """Explicitly re-evaluate one uncertain publication through the adapter.

    This is an operator action, never automatic. The CWA adapter still decides
    whether the existing record matches or a new import is required.
    """
    if not settings.cwa.enabled:
        raise CwaError("CWA integration is disabled")
    if _ready(settings) is None:
        raise CwaError("CWA adapter readiness check has not passed")
    record = db.get_cwa_handoff(book_id)
    if not record or record.get("status") != "uncertain":
        raise CwaError(f"book {book_id} does not have an uncertain CWA handoff")
    book = db.get_book(book_id)
    if book is None:
        raise CwaError(f"book {book_id} does not exist")
    rel = str(book.get("output_relpath") or "")
    if not rel:
        raise CwaError("published output is missing for recovery")
    kfx = settings.output_dir / rel
    opf = kfx.with_suffix(".opf")
    cover = None
    extension = ""
    for ext in ("jpg", "png", "gif", "webp"):
        candidate = kfx.with_name(kfx.stem + f".cover.{ext}")
        if candidate.is_file():
            cover = candidate
            extension = ext
            break
    metadata_data = db.get_book_metadata(book_id)
    if not kfx.is_file() or not opf.is_file() or cover is None or not metadata_data:
        raise CwaError("published output sidecars are incomplete for recovery")
    result = submit_book(
        settings, db, book=book, kfx=kfx, opf_bytes=opf.read_bytes(),
        cover_bytes=cover.read_bytes(), cover_extension=extension,
        metadata=BookMetadata.from_dict(metadata_data),
        force_redeliver=True, force_uncertain=True,
    )
    if result is None:
        raise CwaError("CWA integration is disabled")
    return result


def submit_completed(settings: ServiceSettings, db: Database) -> dict[str, Any]:
    """Submit already-published outputs through the exchange; no detection."""
    if not settings.cwa.enabled:
        raise CwaError("CWA integration is disabled")
    if _ready(settings) is None:
        raise CwaError("CWA adapter readiness check has not passed")
    submitted = failed = skipped = 0
    for state in ("completed", "completed_with_warnings"):
        for book in db.list_books(job_state=state, limit=100000):
            rel = str(book.get("output_relpath") or "")
            if not rel:
                skipped += 1
                continue
            kfx = settings.output_dir / rel
            opf = kfx.with_suffix(".opf")
            cover = None
            extension = ""
            for ext in ("jpg", "png", "gif", "webp"):
                candidate = kfx.with_name(kfx.stem + f".cover.{ext}")
                if candidate.is_file():
                    cover = candidate
                    extension = ext
                    break
            metadata_data = db.get_book_metadata(int(book["id"]))
            if not kfx.is_file() or not opf.is_file() or cover is None or not metadata_data:
                skipped += 1
                continue
            try:
                metadata = BookMetadata.from_dict(metadata_data)
                submit_book(
                    settings, db, book=book, kfx=kfx, opf_bytes=opf.read_bytes(),
                    cover_bytes=cover.read_bytes(), cover_extension=extension,
                    metadata=metadata,
                )
                submitted += 1
            except Exception as exc:
                failed += 1
                try:
                    record_failure(settings, db, book=book, kfx=kfx, error=str(exc))
                except Exception:
                    log.exception("could not record CWA submission failure")
    return {"submitted": submitted, "failed": failed, "skipped": skipped}


def status(settings: ServiceSettings, db: Database) -> dict[str, Any]:
    return {
        "enabled": settings.cwa.enabled,
        "format": "kfx",
        "settings": settings.cwa.to_dict(),
        "readiness": readiness(settings),
        "counts": db.cwa_counts(),
        "recent": db.list_cwa_handoffs(limit=20),
    }
