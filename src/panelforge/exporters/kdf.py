"""Author a Kindle KPF (``book.kdf``) with genuine publisher panels.

KPF is Kindle Create's authoring package: a SQLite database of Ion fragments
plus a ``book.kcb`` state file. PanelForge writes that database directly, then
hands it to the vendored kfxlib serializer for the KPF → KFX step.

The structure emitted per panel is the Kindle authoring model:

* a page region container with ``position: fixed``, normalized geometry,
  ``ordinal`` and an ``activate`` entry naming a ``zoom_target``;
* a ``zoom_target`` holding a window container;
* the window holding the page image scaled and offset so the source panel
  fills the viewport.

See docs/kfx-guided-view.md for the fragment-by-fragment evidence.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import string
import tempfile
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from amazon.ion import simpleion
from amazon.ion.core import IonType
from amazon.ion.simple_types import IonPyDict
from amazon.ion.symbols import SymbolTableCatalog, shared_symbol_table

from .._vendor.yj_symbols import YJ_SYMBOLS
from ..errors import ExportError
from ..imaging import PageImage
from ..models import Panel, PanelSet

# kfxlib's built-in YJ_symbols table has 816 entries. Every symbol PanelForge
# emits is inside that table; truncating here avoids an "unknown symbol"
# warning from kfxlib while keeping the SID assignments identical.
SYMBOLS = YJ_SYMBOLS[:816]
SYMBOL_TABLE = shared_symbol_table("YJ_symbols", 10, SYMBOLS)
CATALOG = SymbolTableCatalog()
CATALOG.register(SYMBOL_TABLE)
MAX_SYMBOL_ID = 9 + len(SYMBOLS)

_B32 = "0123456789ABCDEFGHJKMNPRSTUVWXYZ"
_MARGIN = 0.03
_MAX_PANELS_PER_PAGE = 500


def _b32(n: int) -> str:
    if n <= 0:
        return "0"
    out: list[str] = []
    while n:
        out.append(_B32[n % 32])
        n //= 32
    return "".join(reversed(out))


def _ion(text: str) -> Any:
    return simpleion.loads(text, catalog=CATALOG)


def _encode(value: Any) -> bytes:
    """Encode a fragment payload the way the KDF expects (no local table)."""
    data = simpleion.dumps(value, binary=True, imports=(SYMBOL_TABLE,))
    # The shared import declaration is the first 36 bytes for a payload that
    # introduces no local symbols. PanelForge only uses shared symbols, but
    # check rather than silently corrupting a fragment if that ever changes.
    if len(data) < 40 or data[:4] != b"\xe0\x01\x00\xea":
        raise ExportError("Ion encoding produced an unexpected symbol table")
    return b"\xe0\x01\x00\xea" + data[36:]


def _pct(fraction: float) -> dict[str, Any]:
    return {
        "value": Decimal(f"{fraction * 100.0:.6f}"),
        "unit": _ion("percent"),
    }


def _kfx_id(name: str) -> Any:
    return _ion(f'kfx_id::"{name}"')


@dataclass
class KdfBook:
    """A KDF under construction."""

    db_path: Path
    res_dir: Path
    conn: sqlite3.Connection
    counter: int = 0

    @classmethod
    def create(cls, root: Path) -> KdfBook:
        res = root / "resources"
        res.mkdir(parents=True, exist_ok=True)
        (res / "res").mkdir(exist_ok=True)
        db = res / "book.kdf"
        conn = sqlite3.connect(db, isolation_level=None)
        conn.executescript(
            "CREATE TABLE capabilities(key char(20), version smallint, primary key (key, version)) without rowid;"
            "CREATE TABLE fragments(id char(40), payload_type char(10), payload_value blob, primary key (id));"
            "CREATE TABLE fragment_properties(id char(40), key char(40), value char(40), "
            "primary key (id, key, value)) without rowid;"
            "CREATE TABLE gc_fragment_properties(id varchar(40), key varchar(40), value varchar(40), "
            "primary key (id, key, value)) without rowid;"
            "CREATE TABLE gc_reachable(id varchar(40), primary key (id)) without rowid;"
            "INSERT INTO capabilities VALUES('db.schema', 1);"
        )
        conn.execute("BEGIN IMMEDIATE")
        return cls(db_path=db, res_dir=res / "res", conn=conn)

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def fid(self, prefix: str) -> str:
        fid = f"{prefix}{_b32(self.counter)}"
        self.counter += 1
        return fid

    def fragment(self, fid: str, value: Any, type_name: str, *, element_type: bool = True) -> None:
        if type_name:
            value = IonPyDict.from_value(IonType.STRUCT, value, (type_name,))
        self.conn.execute("INSERT INTO fragments VALUES(?,?,?)", (fid, "blob", _encode(value)))
        if type_name and element_type:
            self.property(fid, "element_type", type_name)

    def raw(self, fid: str, data: bytes) -> None:
        self.conn.execute("INSERT INTO fragments VALUES(?,?,?)", (fid, "blob", data))

    def property(self, fid: str, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO fragment_properties VALUES(?,?,?)", (fid, key, value)
        )


def _panel_elements(panel: Panel, page_index: int, resource_fid: str) -> tuple[Any, Any, list[str]]:
    assert panel.window is not None and panel.image is not None
    base = _b32((page_index + 1) * 1000 + panel.ordinal)
    rid, tid, wid, iid = (f"{p}{base}" for p in ("q", "x", "y", "z"))
    src, win, img = panel.source, panel.window, panel.image

    region = {
        "kfx_id": _kfx_id(rid),
        "position": _ion("fixed"),
        "left": _pct(src.x),
        "top": _pct(src.y),
        "width": _pct(src.w),
        "height": _pct(src.h),
        "ordinal": int(panel.ordinal),
        "activate": [
            {
                "action": _ion("zoom_in"),
                "target": _kfx_id(tid),
                "source": _kfx_id(rid),
            }
        ],
        "type": _ion("container"),
        "content_list": [],
    }
    zoom_image = {
        "kfx_id": _kfx_id(iid),
        "position": _ion("fixed"),
        "left": _pct(img.x),
        "top": _pct(img.y),
        "width": _pct(img.w),
        "height": _pct(img.h),
        "type": _ion("image"),
        "resource_name": _kfx_id(resource_fid),
    }
    window = {
        "kfx_id": _kfx_id(wid),
        "position": _ion("fixed"),
        "left": _pct(win.x),
        "top": _pct(win.y),
        "width": _pct(win.w),
        "height": _pct(win.h),
        "type": _ion("container"),
        "content_list": [zoom_image],
    }
    target = {
        "kfx_id": _kfx_id(tid),
        "type": _ion("zoom_target"),
        "layout": _ion("vertical"),
        "content_list": [window],
    }
    return region, target, [rid, tid, wid, iid]


def _json(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _book_id(seed: str) -> str:
    # Deterministic, Kindle-shaped 23-character id. kfxlib assigns the PDOC
    # ASIN/content id separately; this one is authoring bookkeeping.
    alphabet = string.digits + string.ascii_letters
    import hashlib

    raw = hashlib.sha256(seed.encode("utf-8")).digest()
    return "".join(alphabet[b % len(alphabet)] for b in raw[:23])


def build_kpf(
    pages: list[PageImage],
    panel_set: PanelSet,
    out_kpf: Path,
    *,
    title: str,
    author: str = "",
    publisher: str = "",
    language: str = "en",
    description: str = "",
    direction: str = "ltr",
    margin: float = _MARGIN,
    declare_spread: bool = False,
    cover_page: int | None = 0,
    document_id: str | None = None,
) -> Path:
    """Write a KPF package and return its path.

    ``pages`` and ``panel_set.pages`` must describe the same images in the same
    order; the pipeline reconciles them before this call.
    """
    if len(pages) != len(panel_set.pages):
        raise ExportError(
            f"page count mismatch: {len(pages)} images, {len(panel_set.pages)} panel pages"
        )
    if cover_page is not None and not 0 <= cover_page < len(pages):
        raise ExportError(
            f"cover page index {cover_page} is outside the {len(pages)}-page book"
        )
    panel_set.validate(margin=margin)

    out_kpf = out_kpf.expanduser().resolve()
    out_kpf.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="panelforge_kpf_", dir=out_kpf.parent))
    try:
        kdf = KdfBook.create(work)
        try:
            # Symbol table: 816 shared symbols, no locals.
            kdf.fragment(
                "$ion_symbol_table",
                _ion(
                    f'{{max_id: {MAX_SYMBOL_ID}, imports: [{{name: "YJ_symbols", '
                    f'version: 10, max_id: {len(SYMBOLS)}}}], symbols: []}}'
                ),
                "$ion_symbol_table",
                element_type=False,
            )
            kdf.raw("max_id", simpleion.dumps(MAX_SYMBOL_ID, binary=True))
            kdf.property("max_id", "element_type", "max_id")

            section_ids: list[str] = []
            page_resources: list[str] = []
            pid_lengths: list[tuple[str, int]] = []
            any_panels = False
            any_spread = False

            for i, (page_img, page_info) in enumerate(zip(pages, panel_set.pages, strict=True)):
                if (page_img.width, page_img.height) != (page_info.width, page_info.height):
                    raise ExportError(
                        f"page {i + 1}: image is {page_img.width}x{page_img.height}, "
                        f"panel metadata says {page_info.width}x{page_info.height}"
                    )
                any_spread = any_spread or page_info.is_spread
                panels = sorted(page_info.panels, key=lambda p: p.ordinal)
                if len(panels) > _MAX_PANELS_PER_PAGE:
                    raise ExportError(
                        f"page {i + 1}: {len(panels)} panels exceeds the limit "
                        f"of {_MAX_PANELS_PER_PAGE}"
                    )
                if panels:
                    any_panels = True

                section_id = kdf.fid("c")
                section_struct_id = kdf.fid("i")
                story_id = kdf.fid("l")
                image_id = kdf.fid("i")
                style_id = kdf.fid("s")
                resource_id = kdf.fid("e")
                raw_id = kdf.fid("rsrc")

                section = _ion(
                    f'{{section_name: kfx_id::"{section_id}", page_templates: [structure::{{'
                    f'kfx_id: kfx_id::"{section_struct_id}", story_name: kfx_id::"{story_id}", '
                    f"fixed_width: {page_img.width}, fixed_height: {page_img.height}, "
                    f"layout: scale_fit, float: center, type: container}}]}}"
                )
                kdf.fragment(section_id, section, "section")

                content: list[Any] = [_kfx_id(image_id)]
                spm_eids: list[str] = [section_struct_id, image_id]
                for panel in panels:
                    region, target, eids = _panel_elements(panel, i, resource_id)
                    content.extend([region, target])
                    spm_eids.extend(eids)

                story = _ion(f'{{story_name: kfx_id::"{story_id}", content_list: []}}')
                story["content_list"] = content
                kdf.fragment(story_id, story, "storyline")
                kdf.property(story_id, "child", image_id)
                kdf.property(story_id, "child", story_id)

                encoded_format = (page_img.encoded_format or "JPEG").lower()
                resource_format = "png" if encoded_format == "png" else "jpg"
                (kdf.res_dir / raw_id).write_bytes(page_img.data)
                kdf.raw(raw_id, page_img.data)
                resource = _ion(
                    f'{{format: {resource_format}, location: "{raw_id}", '
                    f'resource_width: {page_img.width}, '
                    f'resource_name: kfx_id::"{resource_id}", resource_height: {page_img.height}}}'
                )
                kdf.fragment(resource_id, resource, "external_resource")
                kdf.property(resource_id, "child", raw_id)
                kdf.property(raw_id, "element_type", "bcRawMedia")

                style = _ion(
                    f'{{font_size: {{value: 1.0e0, unit: rem}}, '
                    f'line_height: {{value: 1.0e0, unit: lh}}, '
                    f'style_name: kfx_id::"{style_id}"}}'
                )
                kdf.fragment(style_id, style, "style")
                image = _ion(
                    f'{{kfx_id: kfx_id::"{image_id}", style: kfx_id::"{style_id}", '
                    f'type: image, resource_name: kfx_id::"{resource_id}"}}'
                )
                kdf.fragment(image_id, image, "structure")
                kdf.property(image_id, "child", resource_id)

                aux_id = f"{section_id}-ad"
                kdf.fragment(
                    aux_id,
                    _ion(
                        f'{{kfx_id: kfx_id::"{aux_id}", '
                        f'metadata: [{{key: "IS_TARGET_SECTION", value: true}}]}}'
                    ),
                    "auxiliary_data",
                )
                kdf.property(section_id, "child", aux_id)

                contains = [[1, _kfx_id(section_struct_id)]]
                for position, eid in enumerate(spm_eids[1:], start=2):
                    contains.append([position, _kfx_id(eid)])
                spm = _ion(f'{{section_name: kfx_id::"{section_id}", contains: []}}')
                spm["contains"] = contains
                kdf.fragment(f"{section_id}-spm", spm, "section_position_id_map")

                section_ids.append(section_id)
                page_resources.append(resource_id)
                pid_lengths.append((section_id, len(contains)))

            sections = ", ".join(f'kfx_id::"{s}"' for s in section_ids)
            doc_direction = "rtl" if direction == "rtl" else "ltr"
            document_data = _ion(
                f'{{direction: {doc_direction}, writing_mode: horizontal_tb, '
                f"column_count: auto, selection: enabled, spacing_percent_base: width, "
                f"reading_orders: [{{reading_order_name: default, sections: [{sections}]}}]}}"
            )
            kdf.fragment("document_data", document_data, "document_data")

            cover = page_resources[cover_page] if cover_page is not None else None
            meta_parts = [
                f"reading_orders: [{{reading_order_name: default, sections: [{sections}]}}]",
                f"title: {_json(title)}",
            ]
            if author:
                meta_parts.append(f"author: {_json(author)}")
            if publisher:
                meta_parts.append(f"publisher: {_json(publisher)}")
            if language:
                meta_parts.append(f"language: {_json(language)}")
            if description:
                meta_parts.append(f"description: {_json(description)}")
            if cover is not None:
                meta_parts.append(f'cover_image: "{cover}"')
            kdf.fragment("metadata", _ion("{" + ", ".join(meta_parts) + "}"), "metadata")

            capabilities = [json.dumps({"key": "yj_fixed_layout", "value": 1})]
            if any_panels:
                capabilities.append(json.dumps({"key": "yj_publisher_panels", "value": 1}))
            if declare_spread and any_spread:
                capabilities.append(json.dumps({"key": "yj_double_page_spread", "value": 1}))
            source_sha = (panel_set.book.get("source") or {}).get("sha256", title)
            title_metadata = [
                json.dumps({"key": "book_id", "value": _book_id(document_id or source_sha)}),
                json.dumps({"key": "title", "value": title}),
            ]
            if cover is not None:
                title_metadata.append(
                    json.dumps({"key": "cover_image", "value": cover})
                )
            if author:
                title_metadata.append(json.dumps({"key": "author", "value": author}))
            if publisher:
                title_metadata.append(json.dumps({"key": "publisher", "value": publisher}))
            if language:
                title_metadata.append(json.dumps({"key": "language", "value": language}))
            if description:
                title_metadata.append(json.dumps({"key": "description", "value": description}))
            book_metadata = _ion(
                "{categorised_metadata: ["
                '{category: "kindle_ebook_metadata", metadata: ['
                '{"key": "selection", "value": "enabled"}, '
                '{"key": "nested_span", "value": "enabled"}]}, '
                '{category: "kindle_capability_metadata", metadata: ['
                + ", ".join(capabilities)
                + "]}, "
                '{category: "kindle_audit_metadata", metadata: ['
                '{"key": "file_creator", "value": "PanelForge"}, '
                '{"key": "creator_version", "value": "0.1.0"}]}, '
                '{category: "kindle_title_metadata", metadata: ['
                + ", ".join(title_metadata)
                + "]}]}"
            )
            kdf.fragment("book_metadata", book_metadata, "book_metadata")

            features = [
                json.dumps(
                    {
                        "namespace": "SDK.Marker",
                        "key": "CanonicalFormat",
                        "version_info": {"version": {"major_version": 2, "minor_version": 0}},
                    }
                ),
                json.dumps(
                    {
                        "namespace": "com.amazon.yjconversion",
                        "key": "yj_non_pdf_fixed_layout",
                        "version_info": {"version": {"major_version": 2, "minor_version": 0}},
                    }
                )
            ]
            if any_panels:
                features.append(
                    json.dumps(
                        {
                            "namespace": "com.amazon.yjconversion",
                            "key": "yj_publisher_panels",
                            "version_info": {
                                "version": {"major_version": 2, "minor_version": 0}
                            },
                        }
                    )
                )
            if declare_spread and any_spread:
                features.append(
                    json.dumps(
                        {
                            "namespace": "com.amazon.yjconversion",
                            "key": "yj_double_page_spread",
                            "version_info": {
                                "version": {"major_version": 1, "minor_version": 0}
                            },
                        }
                    )
                )
            content_features = _ion(
                "{kfx_id: content_features, features: [" + ", ".join(features) + "]}"
            )
            kdf.fragment("content_features", content_features, "content_features")

            pid_parts = ", ".join(
                f'{{section_name: kfx_id::"{sid}", length: {length}}}' for sid, length in pid_lengths
            )
            kdf.fragment(
                "yj.section_pid_count_map",
                _ion("{contains: [" + pid_parts + "]}"),
                "yj.section_pid_count_map",
            )
        finally:
            kdf.close()

        (work / "book.kcb").write_text(
            json.dumps(
                {
                    "book_state": {
                        "book_fl_type": 1,
                        "book_input_type": 4,
                        "book_reading_option": 1,
                        "book_target_type": 3,
                        "book_reading_direction": 2 if direction == "rtl" else 1,
                        "book_virtual_panelmovement": 0,
                    },
                    "content_hash": None,
                    "metadata": {
                        "book_path": "resources",
                        "format": "yj",
                        "global_styling": True,
                        "tool_name": "PanelForge",
                        "tool_version": "0.1.0",
                        "edited_tool_versions": ["0.1.0"],
                    },
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (work / "resources" / "ManifestFile").write_text(
            'AmazonYJManifest\n'
            "digital_content_manifest::{\n"
            "  version:1,\n"
            '  storage_type:"localSqlLiteDB",\n'
            '  digital_content_name:"book.kdf"\n'
            "}\n",
            encoding="utf-8",
        )

        tmp_kpf = out_kpf.with_name(f".{out_kpf.name}.part")
        with zipfile.ZipFile(tmp_kpf, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(work.rglob("*")):
                if path.is_file() and path != tmp_kpf:
                    zf.write(path, path.relative_to(work).as_posix())
        os.replace(tmp_kpf, out_kpf)
        return out_kpf
    finally:
        shutil.rmtree(work, ignore_errors=True)
