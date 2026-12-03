"""KPF → KFX serialization and the public export entry point.

The serializer is the vendored calibre KFX Output ``kfxlib``. It performs the
container encoding; PanelForge owns everything that describes the book,
including the publisher-panel fragments. This is the same Linux-only path that
produced KFX files verified on the target Kindle in earlier experiments.
"""

from __future__ import annotations

import copy
import hashlib
import io
import logging
import os
import sys
import tempfile
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from ..errors import ExportError
from ..imaging import PageImage
from ..models import PanelSet
from .kdf import build_kpf

log = logging.getLogger("panelforge.kfx")

KFX_EXPORTER_VERSION = "panelforge-kfx-v2-cover"

BENIGN_KFXLIB_WARNINGS = (
    "Unknown KCB data",
    "Unknown kindle_audit_metadata",
    "Unknown symbols feature",
    "Import symbol table",
    "Adding book_navigation",
)


def _install_calibre_stub() -> None:
    """kfxlib expects a calibre installation for config_dir only.

    It is used to look for an optional symbol-catalog override; when the file
    is absent it uses its built-in catalog. A throw-away empty config directory
    is sufficient and keeps the runtime image free of calibre.
    """
    if "calibre.constants" in sys.modules:
        return
    root = tempfile.mkdtemp(prefix="panelforge_calibre_cfg_")
    os.makedirs(os.path.join(root, "plugins"), exist_ok=True)
    constants = types.ModuleType("calibre.constants")
    constants.config_dir = root
    constants.numeric_version = None
    calibre = types.ModuleType("calibre")
    calibre.constants = constants
    sys.modules["calibre"] = calibre
    sys.modules["calibre.constants"] = constants


class _LogAdapter:
    def __init__(self, collect: list[str]) -> None:
        self.collect = collect

    def _add(self, level: str, msg: object) -> None:
        text = str(msg)
        self.collect.append(f"{level}: {text}")
        if level in {"WARNING", "ERROR"}:
            log.debug("kfxlib %s: %s", level, text)

    def debug(self, msg: object) -> None:
        self._add("DEBUG", msg)

    def info(self, msg: object) -> None:
        self._add("INFO", msg)

    def warn(self, msg: object) -> None:
        self._add("WARNING", msg)

    def warning(self, msg: object) -> None:
        self._add("WARNING", msg)

    def error(self, msg: object) -> None:
        self._add("ERROR", msg)

    def exception(self, msg: object) -> None:
        self._add("ERROR", msg)


@dataclass
class KfxExportResult:
    path: Path
    size_bytes: int
    page_count: int
    panel_count: int
    direction: str = "ltr"
    warnings: list[str] = field(default_factory=list)
    kpf_path: Path | None = None
    exporter_version: str = KFX_EXPORTER_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "page_count": self.page_count,
            "panel_count": self.panel_count,
            "direction": self.direction,
            "warnings": list(self.warnings),
            "kpf_path": str(self.kpf_path) if self.kpf_path else None,
            "exporter_version": self.exporter_version,
        }


def _strip_pdoc_asin(book: Any) -> None:
    """PDOC files carry no ASIN. Keep ``$424``: it is the cover image reference,
    and removing it is what makes sideloaded KFX lose their library cover."""
    fragment = book.fragments.get("$258")
    if fragment is None:
        return
    for key in list(fragment.value.keys()):
        if str(key) == "$224":  # ASIN
            del fragment.value[key]


def _normalize_cover_image_value(book: Any) -> None:
    """The title metadata ``cover_image`` is read as a string by devices; kfxlib
    can leave it as a symbol after resolving kfx_id references."""
    fragment = book.fragments.get("$490")
    if fragment is None:
        return
    for category in fragment.value.get("$491", []):
        if str(category.get("$495", "")) != "kindle_title_metadata":
            continue
        for row in category.get("$258", []):
            if str(row.get("$492", "")) == "cover_image":
                row["$307"] = str(row.get("$307", ""))
        break


def _stable_asin(panel_set: PanelSet) -> str:
    """A deterministic PDOC ASIN/content-id derived from the source checksum.

    It is stable across re-exports, unique per source book, and unrelated to
    the temporary identifiers used by the cover test files.
    """
    source = panel_set.book.get("source") or {}
    seed = str(source.get("sha256") or panel_set.book.get("title") or "panelforge")
    digest = hashlib.sha256(("panelforge-pdoc-asin:" + seed).encode("utf-8")).digest()
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(alphabet[byte % len(alphabet)] for byte in digest[:32])


def _install_cover_thumbnail(book: Any) -> None:
    """Add the `$214` thumbnail resource required for a Kindle library cover.

    kfxlib can refresh an existing `$214` thumbnail, but the KDF authoring path
    does not create one. The thumbnail is generated from the cover page and
    references a new image resource; the original cover resource and page bytes
    are unchanged.
    """
    from .._vendor.kfxlib.ion import IS, IonBLOB
    from .._vendor.kfxlib.yj_container import YJFragment

    cover_id = book.get_metadata_value("cover_image")
    cover = book.fragments.get(ftype="$164", fid=cover_id)
    if cover is None:
        return
    fmt, data = book.get_cover_image_data()
    image = Image.open(io.BytesIO(data)).convert("RGB")
    original = (image.width, image.height)
    image.thumbnail((512, 512), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    if fmt.lower() == "png":
        image.save(output, "PNG")
    else:
        image.save(output, "JPEG", quality=95, optimize=False)
    thumb_data = output.getvalue()

    suffix = hashlib.sha256(data).hexdigest()[:5].upper()
    thumb_id = book.create_local_symbol("eT" + suffix)
    location = "resource/rsrcT" + suffix
    location_symbol = book.create_local_symbol(location)
    value = copy.deepcopy(cover.value)
    value[IS("$175")] = thumb_id
    value[IS("$165")] = location
    value[IS("$422")] = image.width
    value[IS("$423")] = image.height
    value.pop("$214", None)
    book.fragments.append(YJFragment(ftype="$164", fid=thumb_id, value=value))
    book.fragments.append(
        YJFragment(ftype="$417", fid=location_symbol, value=IonBLOB(thumb_data))
    )
    cover.value[IS("$214")] = thumb_id
    # Refresh the thumbnail through kfxlib's established path.
    book.set_cover_image_data(book.get_cover_image_data())
    log.debug("cover thumbnail %s %dx%d -> %dx%d", cover_id, *original, image.width, image.height)


def kpf_to_kfx(
    kpf_path: Path, out_kfx: Path, *, title_hint: str = "",
    content_type: str = "PDOC", asin: str | bool | None = None,
    strip_asin: bool = False, cover_thumbnail: bool = True,
) -> tuple[Path, list[str]]:
    _install_calibre_stub()
    from .._vendor.kfxlib import YJ_Book, YJ_Metadata, set_logger

    messages: list[str] = []
    set_logger(_LogAdapter(messages))
    out_kfx = out_kfx.expanduser().resolve()
    out_kfx.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_kfx.with_name(f".{out_kfx.name}.part")
    try:
        metadata = YJ_Metadata(replace_existing_authors_with_sort=True)
        metadata.asin = True if asin is None else asin
        metadata.cde_content_type = content_type
        book = YJ_Book(str(kpf_path))
        book.decode_book(set_metadata=metadata, set_approximate_pages=-1)
        if cover_thumbnail and book.get_cover_image_data() is not None:
            _install_cover_thumbnail(book)
        cover = book.get_cover_image_data()
        if cover is not None:
            fixed = book.fix_cover_image_data(cover)
            book.set_cover_image_data(fixed)
            book.set_yj_metadata_to_book(book.get_yj_metadata_from_book())
        if strip_asin and content_type == "PDOC":
            _strip_pdoc_asin(book)
        _normalize_cover_image_value(book)
        # Serialize directly: convert_to_single_kfx() would re-decode and could
        # discard the newly added thumbnail fragments.
        from .._vendor.kfxlib.kfx_container import KfxContainer

        book.check_fragment_usage(rebuild=True, ignore_extra=False)
        book.check_symbol_table(rebuild=True)
        data = KfxContainer(book.symtab, fragments=book.fragments).serialize()
        book.final_actions()
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, out_kfx)
    except Exception as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise ExportError(f"KPF → KFX conversion failed: {exc}") from exc
    finally:
        set_logger(None)
    warnings = [
        m for m in messages if not any(b in m for b in BENIGN_KFXLIB_WARNINGS)
    ]
    return out_kfx, warnings


def export_kfx(
    pages: list[PageImage],
    panel_set: PanelSet,
    output_path: Path | str,
    *,
    title: str,
    author: str = "",
    publisher: str = "",
    language: str = "en",
    description: str = "",
    direction: str = "ltr",
    margin: float = 0.03,
    keep_kpf: bool = False,
    declare_spread: bool = False,
    cover_page: int | None = 0,
) -> KfxExportResult:
    if not pages:
        raise ExportError("no pages to export")
    if len(pages) != len(panel_set.pages):
        raise ExportError("page count mismatch between archive and panel metadata")
    if direction not in {"ltr", "rtl"}:
        raise ExportError(f"invalid reading direction {direction!r}")

    output_path = Path(output_path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="panelforge_export_"))
    try:
        kpf = work / f"{output_path.stem}.kpf"
        build_kpf(
            pages,
            panel_set,
            kpf,
            title=title,
            author=author,
            publisher=publisher,
            language=language,
            description=description,
            direction=direction,
            margin=margin,
            declare_spread=declare_spread,
            cover_page=cover_page,
        )
        _, warnings = kpf_to_kfx(
            kpf, output_path, title_hint=title, asin=_stable_asin(panel_set),
            content_type="PDOC", strip_asin=False, cover_thumbnail=True,
        )
        kpf_kept: Path | None = None
        if keep_kpf:
            kpf_kept = output_path.with_suffix(".kpf")
            os.replace(kpf, kpf_kept)
        return KfxExportResult(
            path=output_path,
            size_bytes=output_path.stat().st_size,
            page_count=len(pages),
            panel_count=panel_set.panel_count(),
            direction=direction,
            warnings=warnings,
            kpf_path=kpf_kept,
        )
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)
