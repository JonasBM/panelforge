"""Calibre KFX metadata reader backed by a PanelForge sidecar.

Calibre calls this before importing a KFX. A matching sidecar supplies the
PanelForge OPF and source cover, so CWA's normal ``calibredb add`` sees the
correct title/author/series/identifiers/cover and can apply its duplicate
policy. Non-PanelForge KFX files get an empty metadata object and therefore
keep Calibre's normal filename-derived metadata.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import ClassVar

from calibre.customize import MetadataReaderPlugin
from calibre.ebooks.metadata.book.base import Metadata
from calibre.ebooks.metadata.meta import get_metadata

PLUGIN_NAME = "PanelForge Metadata Reader"
SIDECAR_SCHEMA = "panelforge.cwa-sidecar"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _root() -> Path:
    return Path(os.environ.get("PANELFORGE_EXCHANGE_DIR", "/cwa-book-ingest/panelforge"))


def _empty() -> Metadata:
    return Metadata(None, None)


def _under(root: Path, value: str) -> Path | None:
    try:
        root_resolved = root.resolve()
        path = (root / value).resolve()
        if path != root_resolved and root_resolved not in path.parents:
            return None
        return path
    except Exception:
        return None


def _cover_format(data: dict, path: Path) -> str:
    value = str(data.get("cover_extension") or path.suffix.lstrip(".") or "jpg").lower()
    if value in {"jpg", "jpeg"}:
        return "jpeg"
    if value in {"png", "gif", "webp"}:
        return value
    return "jpeg"


class PanelForgeMetadataReader(MetadataReaderPlugin):
    name = PLUGIN_NAME
    description = "Read PanelForge OPF and source-cover sidecars for KFX imports"
    author = "PanelForge"
    version = (1, 0, 0)
    file_types: ClassVar[set[str]] = {"kfx"}
    supported_platforms: ClassVar[list[str]] = ["linux", "windows", "osx"]
    minimum_calibre_version = (9, 1, 0)

    def get_metadata(self, stream, ftype):
        name = getattr(stream, "name", None)
        if not name:
            return _empty()
        try:
            kfx = Path(str(name))
            if not kfx.is_file():
                return _empty()
            digest = _sha256(kfx)
            root = _root()
            sidecar = root / ".panelforge" / "sidecars" / f"{digest}.json"
            if not sidecar.is_file():
                return _empty()
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if data.get("schema") != SIDECAR_SCHEMA:
                return _empty()
            if str(data.get("kfx_sha256", "")).lower() != digest:
                print("PanelForge CWA: KFX checksum mismatch", file=sys.stderr)
                return _empty()
            opf = _under(root, str(data.get("opf") or ""))
            cover = _under(root, str(data.get("cover") or ""))
            if opf is None or not opf.is_file():
                print("PanelForge CWA: OPF sidecar missing", file=sys.stderr)
                return _empty()
            expected_opf = str(data.get("opf_sha256") or "")
            if expected_opf and _sha256(opf) != expected_opf:
                print("PanelForge CWA: OPF checksum mismatch", file=sys.stderr)
                return _empty()
            with opf.open("rb") as fh:
                mi = get_metadata(fh, "opf")
            if mi is None:
                return _empty()
            if cover is not None and cover.is_file():
                expected_cover = str(data.get("cover_sha256") or "")
                if expected_cover and _sha256(cover) != expected_cover:
                    print("PanelForge CWA: cover checksum mismatch", file=sys.stderr)
                    return _empty()
                mi.cover_data = (_cover_format(data, cover), cover.read_bytes())
            return mi
        except Exception as exc:
            print(f"PanelForge CWA: metadata read failed: {exc!r}", file=sys.stderr)
            return _empty()
