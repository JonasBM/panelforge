"""Optional PanelForge -> Calibre-Web-Automated handoff.

PanelForge writes an immutable KFX into CWA's normal ingest directory and keeps
the matching OPF/cover in a shared sidecar store. A Calibre metadata-reader
plugin reads the sidecar by KFX SHA-256; CWA's own ingest process then imports
and organizes the book. No external `calibredb` writer and no CWA database
access are used.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as SafeET

from ..metadata.model import BookMetadata
from .db import Database
from .settings import ServiceSettings

PLUGIN_METADATA_NAME = "PanelForge Metadata Reader"
PLUGIN_RECEIPT_NAME = "PanelForge CWA Receipt"
PLUGIN_METADATA_ZIP = "PanelForgeMetadataReader.zip"
PLUGIN_RECEIPT_ZIP = "PanelForgeCWAReceipt.zip"
SIDECAR_SCHEMA = "panelforge.cwa-sidecar"
log = logging.getLogger("panelforge.cwa")
RECEIPT_SCHEMA = "panelforge.cwa-receipt"


class CwaError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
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


def _plugin_zip(package_dir: Path, import_name_file: str) -> bytes:
    init = (package_dir / "__init__.py").read_bytes()
    import_name = (package_dir / import_name_file).read_bytes()
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("__init__.py", init)
        zf.writestr(import_name_file, import_name)
    return buf.getvalue()


def plugin_assets() -> dict[str, bytes]:
    root = Path(__file__).resolve().parent.parent / "cwa_plugin"
    return {
        PLUGIN_METADATA_ZIP: _plugin_zip(
            root / "metadata_reader",
            "plugin-import-name-panel_forge_metadata_reader.txt",
        ),
        PLUGIN_RECEIPT_ZIP: _plugin_zip(
            root / "receipt",
            "plugin-import-name-panel_forge_cwa_receipt.txt",
        ),
    }


def _merge_registry(config_dir: Path, plugin_dir_in_cwa: str) -> None:
    registry_path = config_dir / "customize.py.json"
    lock_path = config_dir / ".panelforge-plugins.lock"
    config_dir.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            if registry_path.is_file():
                try:
                    data = json.loads(registry_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise CwaError(f"cannot read Calibre plugin registry: {exc}") from exc
                if not isinstance(data, dict):
                    raise CwaError("Calibre plugin registry is not a JSON object")
            else:
                data = {}
            data.setdefault("disabled_plugins", {"__class__": "set", "__value__": []})
            data.setdefault("enabled_plugins", {"__class__": "set", "__value__": []})
            data.setdefault("filetype_mapping", {})
            data.setdefault("plugin_customization", {})
            plugins = data.setdefault("plugins", {})
            if not isinstance(plugins, dict):
                raise CwaError("Calibre plugin registry 'plugins' is not an object")
            plugins[PLUGIN_METADATA_NAME] = f"{plugin_dir_in_cwa.rstrip('/')}/{PLUGIN_METADATA_ZIP}"
            plugins[PLUGIN_RECEIPT_NAME] = f"{plugin_dir_in_cwa.rstrip('/')}/{PLUGIN_RECEIPT_ZIP}"
            disabled = data.get("disabled_plugins")
            if isinstance(disabled, dict) and isinstance(disabled.get("__value__"), list):
                disabled["__value__"] = [
                    name for name in disabled["__value__"]
                    if name not in {PLUGIN_METADATA_NAME, PLUGIN_RECEIPT_NAME}
                ]
            payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
            _write_atomic(registry_path, payload.encode("utf-8"), mode=0o644)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def install_plugins(settings: ServiceSettings) -> dict[str, Any]:
    cwa = settings.cwa
    config_dir = cwa.calibre_config_dir
    if not config_dir.is_dir():
        raise CwaError(
            f"CWA Calibre config directory is not mounted: {config_dir}"
        )
    plugin_dir = config_dir / "plugins"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, payload in plugin_assets().items():
        _write_atomic(plugin_dir / name, payload, mode=0o644)
        written.append(str(plugin_dir / name))
    _merge_registry(config_dir, cwa.plugin_dir_in_cwa)
    return {
        "ok": True,
        "plugin_dir": str(plugin_dir),
        "plugin_dir_in_cwa": cwa.plugin_dir_in_cwa,
        "written": written,
    }


def plugin_status(settings: ServiceSettings) -> dict[str, Any]:
    cwa = settings.cwa
    config_dir = cwa.calibre_config_dir
    plugin_dir = config_dir / "plugins"
    registry = config_dir / "customize.py.json"
    result: dict[str, Any] = {
        "config_dir": str(config_dir),
        "config_exists": config_dir.is_dir(),
        "registry": str(registry),
        "registry_exists": registry.is_file(),
        "plugins": {},
        "installed": False,
    }
    try:
        data = json.loads(registry.read_text(encoding="utf-8")) if registry.is_file() else {}
    except (OSError, json.JSONDecodeError):
        data = {}
    plugins = data.get("plugins") if isinstance(data, dict) else {}
    for name, filename in (
        (PLUGIN_METADATA_NAME, PLUGIN_METADATA_ZIP),
        (PLUGIN_RECEIPT_NAME, PLUGIN_RECEIPT_ZIP),
    ):
        zip_path = plugin_dir / filename
        expected = f"{cwa.plugin_dir_in_cwa.rstrip('/')}/{filename}"
        result["plugins"][name] = {
            "zip": str(zip_path),
            "zip_exists": zip_path.is_file(),
            "registered": isinstance(plugins, dict) and plugins.get(name) == expected,
        }
    result["installed"] = all(
        item["zip_exists"] and item["registered"]
        for item in result["plugins"].values()
    )
    result["ingest_dir"] = str(cwa.ingest_dir)
    result["ingest_exists"] = cwa.ingest_dir.is_dir()
    result["handoff_dir"] = str(cwa.handoff_dir)
    result["handoff_exists"] = cwa.handoff_dir.is_dir()
    return result


def _opf_unique(opf_bytes: bytes) -> str:
    root = SafeET.fromstring(opf_bytes)
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "identifier" and element.attrib.get("id") == "panelforge-id":
            return (element.text or "").strip()
    return ""


def _safe_ingest_name(book: dict[str, Any], settings: ServiceSettings, sha256: str) -> str:
    stem = Path(str(book.get("relative_path") or "book")).stem
    stem = re.sub(r"[\x00-\x1f/\\]+", " ", stem).strip() or "book"
    stem = stem[:110]
    if len(settings.libraries) > 1:
        prefix = re.sub(r"[^A-Za-z0-9._-]+", "_", str(book.get("library_id") or ""))[:20]
        if prefix:
            stem = f"{prefix} - {stem}"
    return f"{stem} [{sha256[:8]}].kfx"


def _metadata_payload(metadata: BookMetadata, opf_bytes: bytes) -> dict[str, Any]:
    identifiers = {str(k): str(v) for k, v in metadata.identifiers.items()}
    for key, value in metadata.external_ids.to_dict().items():
        identifiers.setdefault(key, str(value))
    panelforge_id = _opf_unique(opf_bytes)
    if panelforge_id:
        identifiers["panelforge"] = panelforge_id
    return {
        "panelforge_id": panelforge_id,
        "title": metadata.display_title or metadata.title,
        "authors": list(metadata.authors),
        "series": metadata.series,
        "series_index": metadata.volume_sort if metadata.volume_sort is not None else metadata.chapter_sort,
        "identifiers": identifiers,
    }


def _write_sidecar(
    settings: ServiceSettings,
    *,
    book: dict[str, Any],
    kfx: Path,
    opf_bytes: bytes,
    cover_bytes: bytes,
    cover_extension: str,
    metadata: BookMetadata,
) -> tuple[dict[str, Any], str]:
    cwa = settings.cwa
    digest = _sha256(kfx)
    sidecar_dir = cwa.handoff_dir / "sidecars"
    sidecar_dir.mkdir(parents=True, exist_ok=True)
    suffix = cover_extension if cover_extension in {"jpg", "jpeg", "png", "gif", "webp"} else "jpg"
    opf_name = f"{digest}.opf"
    cover_name = f"{digest}.cover.{suffix}"
    opf_path = sidecar_dir / opf_name
    cover_path = sidecar_dir / cover_name
    if not opf_path.is_file() or _sha256(opf_path) != hashlib.sha256(opf_bytes).hexdigest():
        _write_atomic(opf_path, opf_bytes)
    if not cover_path.is_file() or _sha256(cover_path) != hashlib.sha256(cover_bytes).hexdigest():
        _write_atomic(cover_path, cover_bytes)
    payload = {
        "schema": SIDECAR_SCHEMA,
        "version": 1,
        "kfx_sha256": digest,
        "kfx_name": kfx.name,
        "kfx_size": kfx.stat().st_size,
        **_metadata_payload(metadata, opf_bytes),
        "opf": f"sidecars/{opf_name}",
        "opf_sha256": hashlib.sha256(opf_bytes).hexdigest(),
        "cover": f"sidecars/{cover_name}",
        "cover_sha256": hashlib.sha256(cover_bytes).hexdigest(),
        "cover_extension": suffix,
        "book_id": int(book["id"]),
        "relative_path": str(book.get("relative_path") or ""),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    sidecar_name = f"{digest}.json"
    _write_atomic(
        sidecar_dir / sidecar_name,
        (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )
    return payload, sidecar_name


def _copy_to_ingest(settings: ServiceSettings, kfx: Path, ingest_name: str,
                    expected_sha: str) -> Path:
    cwa = settings.cwa
    if not cwa.ingest_dir.is_dir():
        raise CwaError(f"CWA ingest directory is not mounted: {cwa.ingest_dir}")
    destination = cwa.ingest_dir / ingest_name
    if destination.is_file():
        if _sha256(destination) == expected_sha:
            return destination
        raise CwaError(f"CWA ingest filename collision with different bytes: {destination}")
    tmp = cwa.ingest_dir / f".{ingest_name}.{uuid.uuid4().hex}.part"
    try:
        with kfx.open("rb") as src, tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        os.chmod(tmp, 0o644)
        if _sha256(tmp) != expected_sha:
            raise CwaError("copied KFX checksum mismatch")
        os.replace(tmp, destination)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return destination


def _receipt(settings: ServiceSettings, digest: str) -> dict[str, Any] | None:
    path = settings.cwa.handoff_dir / "receipts" / f"{digest}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("schema") != RECEIPT_SCHEMA:
        return None
    if str(data.get("kfx_sha256", "")).lower() != digest:
        return None
    return data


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
    if not kfx.is_file():
        raise CwaError(f"KFX output is missing: {kfx}")
    digest = _sha256(kfx)
    payload, sidecar_name = _write_sidecar(
        settings, book=book, kfx=kfx, opf_bytes=opf_bytes,
        cover_bytes=cover_bytes, cover_extension=cover_extension, metadata=metadata,
    )
    receipt = _receipt(settings, digest)
    existing = db.get_cwa_handoff(int(book["id"]))
    if existing and existing.get("kfx_sha256") == digest and existing.get("status") == "confirmed":
        return dict(payload, status="confirmed", cwa_book_id=existing.get("cwa_book_id"))
    if existing and existing.get("kfx_sha256") == digest and receipt:
        db.mark_cwa_confirmed(int(book["id"]), cwa_book_id=int(receipt.get("book_id") or 0))
        return dict(payload, status="confirmed", cwa_book_id=receipt.get("book_id"))
    ingest_name = _safe_ingest_name(book, settings, digest)
    db.upsert_cwa_handoff(
        int(book["id"]), kfx_sha256=digest, ingest_name=ingest_name,
        sidecar_name=sidecar_name,
    )
    destination = _copy_to_ingest(settings, kfx, ingest_name, digest)
    db.mark_cwa_submitted(int(book["id"]), ingest_name=ingest_name)
    return dict(payload, status="submitted", ingest_name=ingest_name, ingest_path=str(destination))


def record_failure(
    settings: ServiceSettings,
    db: Database,
    *,
    book: dict[str, Any],
    kfx: Path,
    error: str,
) -> None:
    if not settings.cwa.enabled or not kfx.is_file():
        return
    digest = _sha256(kfx)
    ingest_name = _safe_ingest_name(book, settings, digest)
    db.upsert_cwa_handoff(
        int(book["id"]), kfx_sha256=digest, ingest_name=ingest_name,
        sidecar_name=f"{digest}.json",
    )
    db.mark_cwa_failed(int(book["id"]), error)


def _age_minutes(value: str | None) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (datetime.now(UTC) - dt).total_seconds() / 60.0)
    except ValueError:
        return None


def reconcile(settings: ServiceSettings, db: Database) -> list[str]:
    if not settings.cwa.enabled:
        return []
    messages: list[str] = []
    records = db.list_cwa_handoffs(limit=10000)
    for record in records:
        if record["status"] == "confirmed":
            continue
        digest = str(record.get("kfx_sha256") or "")
        receipt = _receipt(settings, digest)
        if receipt is not None:
            db.mark_cwa_confirmed(int(record["book_id"]), cwa_book_id=int(receipt.get("book_id") or 0))
            messages.append(f"CWA confirmed book {record['book_id']} as record {receipt.get('book_id')}")
            continue
        if record["status"] == "failed":
            continue
        age = _age_minutes(record.get("submitted_at") or record.get("updated_at"))
        if age is None or age < settings.cwa.retry_minutes:
            continue
        if int(record.get("attempts") or 0) >= settings.cwa.max_attempts:
            db.mark_cwa_failed(
                int(record["book_id"]),
                "no CWA receipt after retries; verify the metadata plugin and CWA auto-convert/automerge settings",
            )
            messages.append(f"CWA handoff failed for book {record['book_id']}: no receipt")
            continue
        ingest = settings.cwa.ingest_dir / str(record.get("ingest_name") or "")
        if ingest.is_file():
            continue
        output_rel = str(record.get("output_relpath") or "")
        if not output_rel:
            db.mark_cwa_failed(int(record["book_id"]), "no published output path for retry")
            continue
        output = settings.output_dir / output_rel
        if not output.is_file():
            db.mark_cwa_failed(int(record["book_id"]), "published KFX is missing")
            continue
        if _sha256(output) != digest:
            db.mark_cwa_failed(int(record["book_id"]), "published KFX checksum changed")
            continue
        try:
            _copy_to_ingest(settings, output, str(record["ingest_name"]), digest)
            db.mark_cwa_submitted(int(record["book_id"]), ingest_name=str(record["ingest_name"]))
            messages.append(f"retried CWA handoff for book {record['book_id']}")
        except Exception as exc:
            db.mark_cwa_failed(int(record["book_id"]), str(exc))
            messages.append(f"CWA retry failed for book {record['book_id']}: {exc}")
    return messages


def submit_completed(settings: ServiceSettings, db: Database) -> dict[str, Any]:
    """Submit already-published outputs without rerunning detection."""
    if not settings.cwa.enabled:
        raise CwaError("CWA integration is disabled")
    submitted = 0
    failed = 0
    skipped = 0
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
        "plugin": plugin_status(settings),
        "counts": db.cwa_counts(),
        "recent": db.list_cwa_handoffs(limit=20),
    }
