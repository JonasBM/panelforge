"""Extract the actual source cover for a sidecar, never a provider image."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import PurePosixPath

from ..cbz import BookArchive

_JPEG = {".jpg", ".jpeg"}
_PNG = {".png"}
_GIF = {".gif"}


@dataclass(frozen=True)
class CoverSidecar:
    data: bytes
    extension: str
    media_type: str
    source_member: str
    source_index: int
    source_sha256: str
    sidecar_sha256: str
    transcoded: bool = False


def extract_cover(archive: BookArchive, index: int | None = None) -> CoverSidecar:
    index = archive.cover_index() if index is None else index
    if index < 0 or index >= len(archive.images):
        raise ValueError(f"cover page {index + 1} is outside the archive")
    info = archive.images[index]
    data = archive.read(info)
    suffix = PurePosixPath(info.filename).suffix.casefold()
    if suffix in _JPEG:
        ext, media = "jpg", "image/jpeg"
    elif suffix in _PNG:
        ext, media = "png", "image/png"
    elif suffix in _GIF:
        ext, media = "gif", "image/gif"
    else:
        from PIL import Image
        image = Image.open(io.BytesIO(data)).convert("RGB")
        out = io.BytesIO()
        image.save(out, "PNG", optimize=True)
        data = out.getvalue()
        ext, media, transcoded = "png", "image/png", True
        return CoverSidecar(
            data=data, extension=ext, media_type=media,
            source_member=info.filename, source_index=index,
            source_sha256=hashlib.sha256(archive.read(info)).hexdigest(),
            sidecar_sha256=hashlib.sha256(data).hexdigest(), transcoded=transcoded,
        )
    return CoverSidecar(
        data=data, extension=ext, media_type=media,
        source_member=info.filename, source_index=index,
        source_sha256=hashlib.sha256(data).hexdigest(),
        sidecar_sha256=hashlib.sha256(data).hexdigest(),
    )
