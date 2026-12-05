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
    if age_hours < 0 or age_hours > settings.cwa.readiness_max_age_hours:
        return None
    return data


def readiness(settings: ServiceSettings) -> dict[str, Any]:
    ready = _ready(settings)
    return {
        "exchange_dir": str(_exchange(settings)),
        "exchange_exists": _exchange(settings).is_dir(),
        "adapter_ready": ready is not None,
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
        "panelforge_id": identifiers.get("panelforge", ""),
    }


def _confirmation_path(settings: ServiceSettings, request_id: str) -> Path:
    return _panelforge_dir(settings) / "confirmations" / f"{request_id}.json"


def _error_path(settings: ServiceSettings, request_id: str) -> Path:
    return _panelforge_dir(settings) / "errors" / f"{request_id}.json"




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
    existing = db.get_cwa_handoff(int(book["id"]))
    if existing and existing.get("kfx_sha256") == digest and existing.get("status") == "confirmed":
        return {"status": "confirmed", "request_id": Path(str(existing.get("ingest_name") or "")).stem,
                "cwa_book_id": existing.get("cwa_book_id")}
    if existing and existing.get("status") == "uncertain":
        raise CwaError("CWA handoff is uncertain and must be reconciled before resubmission")
    request_id = f"{logical_id}-{digest[:16]}-{uuid.uuid4().hex[:8]}"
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
            "panelforge_id": metadata_payload.get("identifiers", {}).get("panelforge", ""),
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
    request_path = _panelforge_dir(settings) / "requests" / f"{request_id}.json"
    _write_atomic(request_path, _json_bytes(request))
    incoming = _exchange(settings) / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    destination = incoming / f"{request_id}.kfx"
    if destination.is_file():
        if _sha(destination) != digest:
            raise CwaError("exchange collision with a different KFX revision")
    else:
        # Always copy to a complete temporary file, verify the checksum and
        # rename atomically. No hardlink couples the exchange to the published
        # output.
        tmp = incoming / f".{request_id}.kfx.{uuid.uuid4().hex}.part"
        try:
            with kfx.open("rb") as src, tmp.open("wb") as dst:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    dst.write(chunk)
                dst.flush()
                os.fsync(dst.fileno())
            os.chmod(tmp, 0o644)
            if _sha(tmp) != digest:
                raise CwaError("copied KFX checksum mismatch")
            os.replace(tmp, destination)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
    db.upsert_cwa_handoff(
        int(book["id"]), kfx_sha256=digest,
        ingest_name=f"{request_id}.kfx", sidecar_name=str(request_path.relative_to(_exchange(settings))),
    )
    confirmation = _confirmation_path(settings, request_id)
    if confirmation.is_file():
        try:
            data = json.loads(confirmation.read_text(encoding="utf-8"))
            db.mark_cwa_confirmed(int(book["id"]), cwa_book_id=int(data.get("cwa_book_id") or 0))
            return {"status": "confirmed", "request_id": request_id, "cwa_book_id": data.get("cwa_book_id")}
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    db.mark_cwa_submitted(int(book["id"]), ingest_name=f"{request_id}.kfx")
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


def reconcile(settings: ServiceSettings, db: Database) -> list[str]:
    if not settings.cwa.enabled:
        return []
    messages: list[str] = []
    for record in db.list_cwa_handoffs(limit=10000):
        if record["status"] == "confirmed":
            continue
        request_id = _request_id_for_record(record)
        if not request_id:
            continue
        confirmation = _read_json(_confirmation_path(settings, request_id))
        if (confirmation is not None
                and confirmation.get("schema") == CONFIRM_SCHEMA
                and str(confirmation.get("kfx_sha256") or "")
                == str(record.get("kfx_sha256") or "")):
            db.mark_cwa_confirmed(
                int(record["book_id"]),
                cwa_book_id=int(confirmation.get("cwa_book_id") or 0),
            )
            messages.append(f"CWA confirmed book {record['book_id']}")
            continue
        error = _read_json(_error_path(settings, request_id))
        if error is not None and error.get("schema") == ERROR_SCHEMA:
            message = str(error.get("message") or "CWA adapter error")
            if error.get("uncertain"):
                db.mark_cwa_uncertain(int(record["book_id"]), message)
            else:
                db.mark_cwa_failed(int(record["book_id"]), message)
            messages.append(f"CWA error for book {record['book_id']}: {message}")
            continue
        if record.get("status") == "uncertain":
            continue
        submitted_at = record.get("submitted_at")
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
                int(record["book_id"]),
                "no CWA confirmation after retries; verify adapter and metadata reader readiness",
            )
            messages.append(f"CWA handoff failed for book {record['book_id']}: no confirmation")
            continue
        try:
            if _retry_submitted(settings, db, record):
                messages.append(f"retried CWA handoff for book {record['book_id']}")
        except CwaError as exc:
            db.mark_cwa_uncertain(int(record["book_id"]), str(exc))
            messages.append(f"CWA retry stopped for book {record['book_id']}: {exc}")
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
        )
        return True
    except CwaError:
        raise
    except Exception as exc:
        db.mark_cwa_failed(int(book["id"]), str(exc))
        return False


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
