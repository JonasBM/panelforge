"""Deterministic Calibre-compatible OPF 2.0 metadata."""

from __future__ import annotations

import uuid
from xml.etree import ElementTree as ET

from .model import BookMetadata

_OPF_NS = "http://www.idpf.org/2007/opf"
_DC_NS = "http://purl.org/dc/elements/1.1/"


def _clean(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch >= " " or ch in "\t\n\r")


def _stable_uuid(metadata: BookMetadata, source_sha256: str) -> str:
    seed = source_sha256 or metadata.identifiers.get("source_sha256") or metadata.title
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"panelforge:book:{seed}"))


def build_opf(
    metadata: BookMetadata,
    *,
    source_sha256: str = "",
    cover_filename: str = "",
    cover_media_type: str = "",
    logical_id: str = "",
) -> bytes:
    """Build a deterministic OPF package. The KFX is attached separately."""
    ET.register_namespace("", _OPF_NS)
    ET.register_namespace("dc", _DC_NS)
    ET.register_namespace("opf", _OPF_NS)
    package = ET.Element(
        f"{{{_OPF_NS}}}package",
        {"version": "2.0", "unique-identifier": "panelforge-id"},
    )
    md = ET.SubElement(package, f"{{{_OPF_NS}}}metadata")
    book_uuid = _stable_uuid(metadata, source_sha256)
    if logical_id:
        ET.SubElement(
            md, f"{{{_DC_NS}}}identifier",
            {f"{{{_OPF_NS}}}scheme": "PANELFORGE-LOGICAL"},
        ).text = _clean(logical_id)
    ET.SubElement(
        md, f"{{{_DC_NS}}}identifier",
        {"id": "panelforge-id", f"{{{_OPF_NS}}}scheme": "PANELFORGE"},
    ).text = book_uuid
    ET.SubElement(md, f"{{{_DC_NS}}}title").text = _clean(metadata.display_title or metadata.title or metadata.series)
    for author in metadata.authors:
        ET.SubElement(md, f"{{{_DC_NS}}}creator", {f"{{{_OPF_NS}}}role": "aut"}).text = _clean(author)
    if metadata.language:
        ET.SubElement(md, f"{{{_DC_NS}}}language").text = _clean(metadata.language)
    if metadata.publisher:
        ET.SubElement(md, f"{{{_DC_NS}}}publisher").text = _clean(metadata.publisher)
    if metadata.description:
        ET.SubElement(md, f"{{{_DC_NS}}}description").text = _clean(metadata.description)
    if metadata.year:
        ET.SubElement(md, f"{{{_DC_NS}}}date").text = str(metadata.year)
    for genre in metadata.genres:
        ET.SubElement(md, f"{{{_DC_NS}}}subject").text = _clean(genre)
    if source_sha256:
        ET.SubElement(
            md, f"{{{_DC_NS}}}identifier", {f"{{{_OPF_NS}}}scheme": "PANELFORGE-SHA256"}
        ).text = source_sha256
    for key, value in sorted(metadata.identifiers.items()):
        if key == "source_sha256":
            continue
        ET.SubElement(
            md, f"{{{_DC_NS}}}identifier", {f"{{{_OPF_NS}}}scheme": key.upper()}
        ).text = _clean(str(value))
    if metadata.series:
        ET.SubElement(md, f"{{{_OPF_NS}}}meta", {"name": "calibre:series", "content": _clean(metadata.series)})
    if metadata.edition:
        ET.SubElement(
            md, f"{{{_DC_NS}}}identifier",
            {f"{{{_OPF_NS}}}scheme": "PANELFORGE-EDITION"},
        ).text = _clean(metadata.edition)
        ET.SubElement(
            md, f"{{{_OPF_NS}}}meta",
            {"name": "panelforge:edition", "content": _clean(metadata.edition)},
        )
    series_index = metadata.volume_sort
    if series_index is None and metadata.chapter_kind not in {"special", "range"}:
        series_index = metadata.chapter_sort
    if series_index is not None:
        ET.SubElement(
            md, f"{{{_OPF_NS}}}meta",
            {"name": "calibre:series_index", "content": f"{series_index:g}"},
        )
    if metadata.title:
        ET.SubElement(
            md, f"{{{_OPF_NS}}}meta",
            {"name": "calibre:title_sort", "content": _clean(metadata.title_sort)},
        )
    # Exact source tokens remain visible to Calibre as identifiers and custom
    # metadata even when series_index cannot represent them numerically.
    if metadata.chapter:
        ET.SubElement(
            md, f"{{{_DC_NS}}}identifier",
            {f"{{{_OPF_NS}}}scheme": "PANELFORGE-CHAPTER"},
        ).text = _clean(metadata.chapter)
        ET.SubElement(
            md, f"{{{_OPF_NS}}}meta",
            {"name": "panelforge:chapter", "content": _clean(metadata.chapter)},
        )
        ET.SubElement(
            md, f"{{{_OPF_NS}}}meta",
            {"name": "panelforge:chapter_kind", "content": metadata.chapter_kind},
        )
    if metadata.volume:
        ET.SubElement(
            md, f"{{{_DC_NS}}}identifier",
            {f"{{{_OPF_NS}}}scheme": "PANELFORGE-VOLUME"},
        ).text = _clean(metadata.volume)
        ET.SubElement(
            md, f"{{{_OPF_NS}}}meta",
            {"name": "panelforge:volume", "content": _clean(metadata.volume)},
        )
    manifest = ET.SubElement(package, f"{{{_OPF_NS}}}manifest")
    if cover_filename:
        ET.SubElement(
            manifest, f"{{{_OPF_NS}}}item",
            {"id": "cover-image", "href": cover_filename, "media-type": cover_media_type},
        )
        ET.SubElement(md, f"{{{_OPF_NS}}}meta", {"name": "cover", "content": "cover-image"})
    spine = ET.SubElement(package, f"{{{_OPF_NS}}}spine")
    if cover_filename:
        guide = ET.SubElement(package, f"{{{_OPF_NS}}}guide")
        ET.SubElement(
            guide, f"{{{_OPF_NS}}}reference",
            {"type": "cover", "title": "Cover", "href": cover_filename},
        )
    del spine
    from defusedxml import ElementTree as SafeET
    data = ET.tostring(package, encoding="utf-8", xml_declaration=True)
    SafeET.fromstring(data)  # reject malformed/deceptive XML before publication
    return data
