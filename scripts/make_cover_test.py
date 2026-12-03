#!/usr/bin/env python3
"""Make controlled EBOK/PDOC cover-thumbnail test KFX files.

Uses cached panel metadata and the source archive; it does not run detection.
Both files keep the same pages, panels, RTL order and cover image. They differ
only in cdeType/identity and the thumbnail resource added to the cover.

Usage:
    python scripts/make_cover_test.py INPUT.cbz PANELS.json OUT_DIR
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import tempfile
from pathlib import Path

from PIL import Image

from panelforge.cbz import open_archive
from panelforge.exporters.kdf import build_kpf
from panelforge.exporters.kfx import _install_calibre_stub
from panelforge.imaging import load_pages
from panelforge.models import PanelSet


def _add_cover_thumbnail(book) -> dict:
    from panelforge._vendor.kfxlib.ion import IS, IonBLOB
    from panelforge._vendor.kfxlib.yj_container import YJFragment

    cover_id = book.get_metadata_value("cover_image")
    cover = book.fragments.get(ftype="$164", fid=cover_id)
    if cover is None:
        raise RuntimeError("cover resource missing")
    _fmt, data = book.get_cover_image_data()
    image = Image.open(io.BytesIO(data)).convert("RGB")
    cover_dimensions = [image.width, image.height]
    image.thumbnail((512, 512), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=95, optimize=False)
    thumb_data = out.getvalue()

    thumb_id = book.create_local_symbol("eT1")
    location = "resource/rsrcT1"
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
    # kfxlib updates the existing $214 thumbnail from the cover bytes.
    book.set_cover_image_data(book.get_cover_image_data())
    book.set_yj_metadata_to_book(book.get_yj_metadata_from_book())
    return {
        "cover_resource": str(cover_id),
        "cover_dimensions": cover_dimensions,
        "thumbnail_resource": str(thumb_id),
        "thumbnail_location": location,
        "thumbnail_dimensions": [image.width, image.height],
        "thumbnail_bytes": len(thumb_data),
        "thumbnail_ref_present": "$214" in cover.value,
    }


def _read_metadata(path: Path, panel_count: int) -> dict:
    from panelforge.validation.kfx import _load

    book = _load(path, [])
    titles = {}
    fragment = book.fragments.get("$490")
    for category in (fragment.value.get("$491", []) if fragment else []):
        if str(category.get("$495", "")) == "kindle_title_metadata":
            for row in category.get("$258", []):
                titles[str(row.get("$492", ""))] = row.get("$307")
    flat = book.fragments.get("$258")
    cover_id = book.get_metadata_value("cover_image")
    cover = book.fragments.get(ftype="$164", fid=cover_id)
    thumbnail = None
    if cover is not None and "$214" in cover.value:
        thumb = book.fragments.get(ftype="$164", fid=cover.value["$214"])
        if thumb is not None:
            media = book.fragments.get(ftype="$417", fid=thumb.value.get("$165"))
            thumbnail = {
                "resource": str(thumb.fid),
                "dimensions": [thumb.value.get("$422"), thumb.value.get("$423")],
                "bytes": len(media.value.tobytes()) if media is not None else 0,
            }
    return {
        "file": path.name,
        "size": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "cde_content_type": book.cde_type,
        "flat_metadata": {str(k): str(v) for k, v in (flat.value.items() if flat else [])},
        "title_metadata": {str(k): str(v) for k, v in titles.items()},
        "cover_resource": str(cover_id),
        "cover_value": {str(k): str(v) for k, v in (cover.value.items() if cover else [])},
        "thumbnail": thumbnail,
        "panels": panel_count,
    }


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("panels", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    _install_calibre_stub()
    from panelforge._vendor.kfxlib import YJ_Book, YJ_Metadata
    from panelforge._vendor.kfxlib.kfx_container import KfxContainer

    pages = load_pages(open_archive(args.input))
    panel_set = PanelSet.load(args.panels)
    args.output.mkdir(parents=True, exist_ok=True)
    cases = [
        ("EBOK", "Hunter x Hunter 0391 - EBOK Test", "cover-test-hxh0391-ebok", "B0PF0391EB"),
        ("PDOC", "Hunter x Hunter 0391 - PDOC Test", "cover-test-hxh0391-pdoc", "PF0391PDOCTEST00000000000000001"),
    ]
    report = []
    with tempfile.TemporaryDirectory(prefix="panelforge_cover_") as tmp:
        for cde, title, document_id, asin in cases:
            kpf = Path(tmp) / f"{title}.kpf"
            kfx = args.output / f"{title}.kfx"
            build_kpf(
                pages, panel_set, kpf, title=title, direction="rtl",
                cover_page=0, document_id=document_id,
            )
            metadata = YJ_Metadata(replace_existing_authors_with_sort=True)
            metadata.asin = asin
            metadata.cde_content_type = cde
            book = YJ_Book(str(kpf))
            book.decode_book(set_metadata=metadata, set_approximate_pages=-1)
            thumb = _add_cover_thumbnail(book)
            book.check_fragment_usage(rebuild=True, ignore_extra=False)
            book.check_symbol_table(rebuild=True)
            kfx.write_bytes(KfxContainer(book.symtab, fragments=book.fragments).serialize())
            item = _read_metadata(kfx, panel_set.panel_count())
            item["requested_content_type"] = cde
            item["requested_asin"] = asin
            item["thumbnail_added"] = thumb
            report.append(item)
    (args.output / "metadata-differences.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
