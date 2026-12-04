"""Calibre post-add receipt writer for PanelForge CWA handoff.

It never changes metadata. It only records successful imports of a KFX that
already carries the PanelForge identifier, so PanelForge can mark its
persistent outbox row confirmed.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

from calibre.customize import FileTypePlugin

PLUGIN_NAME = "PanelForge CWA Receipt"
SIDECAR_SCHEMA = "panelforge.cwa-sidecar"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _root() -> Path:
    return Path(os.environ.get("PANELFORGE_CWA_DIR", "/config/panelforge-cwa"))


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(value, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class PanelForgeReceipt(FileTypePlugin):
    name = PLUGIN_NAME
    description = "Record successful PanelForge KFX imports for the PanelForge outbox"
    author = "PanelForge"
    version = (1, 0, 0)
    file_types: ClassVar[set[str]] = {"kfx"}
    supported_platforms: ClassVar[list[str]] = ["linux", "windows", "osx"]
    minimum_calibre_version = (9, 1, 0)
    on_postimport = True

    def run(self, path_to_ebook):
        return path_to_ebook

    def _receipt(self, book_id, kfx: Path, db) -> None:
        try:
            if not kfx.is_file():
                return
            digest = _sha256(kfx)
            sidecar = _root() / "sidecars" / f"{digest}.json"
            if not sidecar.is_file():
                return
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if data.get("schema") != SIDECAR_SCHEMA:
                return
            if str(data.get("kfx_sha256", "")).lower() != digest:
                return
            mi = db.get_metadata(book_id)
            if mi is None or str((mi.identifiers or {}).get("panelforge", "")) != str(
                data.get("panelforge_id", "")
            ):
                print("PanelForge CWA: metadata reader did not apply; no receipt", file=sys.stderr)
                return
            _write_json(_root() / "receipts" / f"{digest}.json", {
                "schema": "panelforge.cwa-receipt",
                "version": 1,
                "status": "imported",
                "book_id": int(book_id),
                "kfx_sha256": digest,
                "panelforge_id": data.get("panelforge_id", ""),
                "title": mi.title,
                "imported_at": datetime.now(UTC).isoformat(timespec="seconds"),
            })
            print(f"PanelForge CWA: receipt written for book {book_id}", file=sys.stderr)
        except Exception as exc:
            print(f"PanelForge CWA: receipt write failed: {exc!r}", file=sys.stderr)

    def postadd(self, book_id, fmt_map, db):
        path = fmt_map.get("kfx") or next(
            (value for key, value in fmt_map.items() if str(key).lower() == "kfx"), ""
        )
        if path:
            self._receipt(book_id, Path(path), db)

    def postimport(self, book_id, book_format, db):
        if str(book_format).lower() != "kfx":
            return
        try:
            path = db.format_abspath(book_id, "KFX")
        except Exception:
            return
        if path:
            self._receipt(book_id, Path(path), db)
