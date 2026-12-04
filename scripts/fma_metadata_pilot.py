#!/usr/bin/env python3
"""One-book FMA metadata pilot using cached RC4 panel detections.

This script never runs detection and never performs a bulk conversion. It
verifies filename parsing, metadata enrichment, source-cover copying and OPF
generation; optionally it writes one KFX from the cached panel set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from panelforge.cbz import open_archive
from panelforge.exporters.kfx import export_kfx
from panelforge.imaging import load_pages
from panelforge.metadata.cache import MetadataCache
from panelforge.metadata.config import MetadataConfig
from panelforge.metadata.cover import extract_cover
from panelforge.metadata.enrich import resolve_metadata
from panelforge.metadata.filenames import parse_filename
from panelforge.metadata.opf import build_opf
from panelforge.models import PanelSet
from panelforge.validation import validate_kfx


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--panels", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--enrich", action="store_true",
                        help="allow the public AniList/MangaUpdates APIs")
    parser.add_argument("--export-kfx", action="store_true",
                        help="write one pilot KFX from the cached panels")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.output.exists() and not args.force:
        raise SystemExit(f"output exists; pass --force: {args.output}")
    args.output.mkdir(parents=True, exist_ok=True)

    before = _sha(args.source)
    archive = open_archive(args.source)
    panel_set = PanelSet.load(args.panels)
    cached_source = (panel_set.book.get("source") or {}).get("sha256")
    if cached_source and cached_source != archive.sha256:
        raise SystemExit("cached panel source checksum does not match the CBZ")
    parsed = parse_filename(args.source.stem, args.source.parent.name)
    config = MetadataConfig(
        enabled=args.enrich,
        allow_anilist=True,
        allow_mangaupdates=True,
        auto_confirm_exact=True,
    )
    cache = MetadataCache(args.output / "metadata-cache.db")
    resolution = resolve_metadata(
        archive, parsed,
        parent=args.source.parent.name,
        parent_parent=args.source.parent.parent.name,
        overrides={"identifiers": {"anilist": "30025", "mangaupdates": "19001585632"}},
        config=config,
        cache=cache,
    )
    metadata = resolution.metadata
    metadata.series = metadata.series or args.source.parent.name
    cover = extract_cover(archive, 0)
    stem = args.source.stem
    opf_name = stem + ".cover." + cover.extension
    opf_bytes = build_opf(
        metadata, source_sha256=archive.sha256,
        cover_filename=opf_name, cover_media_type=cover.media_type,
    )
    _write(args.output / (stem + ".opf"), opf_bytes)
    _write(args.output / opf_name, cover.data)
    _write(
        args.output / (stem + ".metadata.json"),
        (json.dumps(metadata.to_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
    )
    if archive.comicinfo_xml is not None:
        _write(args.output / "ComicInfo.xml", archive.comicinfo_xml)

    if args.export_kfx:
        pages = load_pages(archive)
        panel_set.book.update({
            "title": metadata.display_title or metadata.title,
            "author": metadata.author,
            "publisher": metadata.publisher,
            "language": metadata.language or "en",
            "description": metadata.description,
            "series": metadata.series,
            "volume": metadata.volume,
            "chapter": metadata.chapter,
            "metadata": metadata.to_dict(),
        })
        out = args.output / (stem + ".kfx")
        export_kfx(
            pages, panel_set, out,
            title=metadata.display_title or metadata.title,
            author=metadata.author,
            publisher=metadata.publisher,
            language=metadata.language or "en",
            description=metadata.description,
            direction=panel_set.reading_direction,
            cover_page=0,
        )
        report = validate_kfx(out, panel_set)
        if not report.ok:
            raise SystemExit("pilot KFX validation failed: " + "; ".join(report.errors))
        print(f"KFX valid: {out} ({report.pages} pages, {report.panels} panels)")
    if _sha(args.source) != before:
        raise SystemExit("source archive changed during pilot")
    print(json.dumps({
        "source_sha256": archive.sha256,
        "series": metadata.series,
        "volume": metadata.volume,
        "chapter": metadata.chapter,
        "authors": metadata.authors,
        "warnings": resolution.warnings,
        "cover_source": cover.source_member,
        "cover_sha256": cover.source_sha256,
        "opf": str(args.output / (stem + ".opf")),
        "cover": str(args.output / opf_name),
        "metadata": str(args.output / (stem + ".metadata.json")),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
