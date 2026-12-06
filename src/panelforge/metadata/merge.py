"""Field-by-field metadata merge with explicit provenance."""

from __future__ import annotations

from typing import Any

from ..cbz import ComicInfo
from .filenames import FilenameInfo, parse_chapter, parse_volume
from .model import BookMetadata, ExternalIds, MatchInfo


def _clean_people(value: str) -> list[str]:
    parts = [p.strip() for p in (value or "").split(",")]
    return [p for p in parts if p]


def comicinfo_metadata(ci: ComicInfo, *, cover_page: int | None = None,
                       cover_source: str = "", present: bool = True) -> BookMetadata:
    """Local ComicInfo values, preserving exact series/volume/chapter strings."""
    chapter_sort, chapter_kind = parse_chapter(ci.number)
    genres = [x.strip() for x in (ci.genre or "").split(",") if x.strip()]
    tags = [x.strip() for x in (ci.tags or "").split(",") if x.strip()]
    authors = _clean_people(ci.writer)
    identifiers = _identifiers_from_text(ci.web, ci.notes)
    return BookMetadata(
        title=ci.title,
        display_title=ci.display_title,
        series=ci.series,
        volume=ci.volume,
        volume_sort=parse_volume(ci.volume),
        chapter=ci.number,
        chapter_sort=chapter_sort,
        chapter_kind=chapter_kind,
        authors=authors,
        publisher=ci.publisher,
        language=ci.language,
        description=ci.summary,
        year=int(ci.year[:4]) if ci.year[:4].isdigit() else None,
        genres=genres,
        tags=tags,
        identifiers=identifiers,
        cover_page=cover_page,
        cover_source=cover_source,
        comicinfo_present=present,
        metadata_source="comicinfo" if present else "local",
        provenance={
            "title": "comicinfo" if ci.title else "empty",
            "series": "comicinfo" if ci.series else "empty",
            "volume": "comicinfo" if ci.volume else "empty",
            "chapter": "comicinfo" if ci.number else "empty",
            "authors": "comicinfo" if authors else "empty",
            "publisher": "comicinfo" if ci.publisher else "empty",
            "language": "comicinfo" if ci.language else "empty",
            "description": "comicinfo" if ci.summary else "empty",
            "year": "comicinfo" if ci.year else "empty",
            "genres": "comicinfo" if genres else "empty",
            "tags": "comicinfo" if tags else "empty",
        },
    )


def _identifiers_from_text(web: str, notes: str) -> dict[str, str]:
    import re
    text = f"{web}\n{notes}"
    result: dict[str, str] = {}
    anilist = re.search(r"anilist\.co/manga/(\d+)", text, re.IGNORECASE)
    if anilist:
        result["anilist"] = anilist.group(1)
    mangaupdates = re.search(r"mangaupdates\.com/series/([A-Za-z0-9]+)", text, re.IGNORECASE)
    if mangaupdates:
        result["mangaupdates"] = mangaupdates.group(1)
    explicit = re.search(
        r"\b(anilist|mangaupdates|mangarr)\s*[:=]\s*([A-Za-z0-9_-]+)",
        text, re.IGNORECASE,
    )
    if explicit:
        result[explicit.group(1).lower()] = explicit.group(2)
    return result


def merge_metadata(
    *,
    comicinfo: ComicInfo | None = None,
    filename: FilenameInfo | None = None,
    defaults: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    provider: BookMetadata | None = None,
    default_language: str = "",
    cover_page: int | None = None,
    cover_source: str = "",
) -> BookMetadata:
    """Merge local, provider and explicit metadata without overwriting. Author
    is deliberately absent from filename-derived values."""
    defaults = dict(defaults or {})
    overrides = dict(overrides or {})
    local = comicinfo_metadata(
        comicinfo or ComicInfo(), cover_page=cover_page, cover_source=cover_source,
        present=comicinfo is not None,
    )
    file_info = filename or FilenameInfo()
    result = BookMetadata(cover_page=cover_page, cover_source=cover_source)
    result.comicinfo_present = local.comicinfo_present
    result.comicinfo_sha256 = defaults.get("comicinfo_sha256")

    def assign(field: str, *candidates: tuple[Any, str]) -> None:
        for value, source in candidates:
            if isinstance(value, str):
                value = value.strip()
            if value not in (None, "", [], {}):
                setattr(result, field, value)
                result.provenance[field] = source
                return
        result.provenance[field] = "empty"

    # Precedence: override > ComicInfo > confirmed provider > filename > default.
    assign("title", (overrides.get("title"), "override"),
           (local.title, "comicinfo"), (file_info.title, "filename"),
           (provider.title if provider else "", "provider"), (defaults.get("title"), "default"))
    assign("display_title", (result.title, result.provenance.get("title", "empty")))
    assign("series", (overrides.get("series"), "override"),
           (local.series, "comicinfo"), (file_info.series, "filename"),
           (provider.series if provider else "", "provider"), (defaults.get("series"), "default"))
    assign("edition", (overrides.get("edition"), "override"),
           (provider.edition if provider else "", "provider"))
    assign("volume", (overrides.get("volume"), "override"),
           (local.volume, "comicinfo"), (file_info.volume, "filename"),
           (provider.volume if provider else "", "provider"))
    result.volume_sort = (overrides.get("volume_sort")
                          if overrides.get("volume_sort") is not None
                          else local.volume_sort if local.volume_sort is not None
                          else provider.volume_sort if provider and provider.volume_sort is not None
                          else file_info.volume_sort)
    assign("chapter", (overrides.get("chapter"), "override"),
           (local.chapter, "comicinfo"), (file_info.chapter, "filename"),
           (provider.chapter if provider else "", "provider"))
    result.chapter_sort = (overrides.get("chapter_sort")
                           if overrides.get("chapter_sort") is not None
                           else local.chapter_sort if local.chapter_sort is not None
                           else provider.chapter_sort if provider and provider.chapter_sort is not None
                           else file_info.chapter_sort)
    result.chapter_kind = (
        overrides.get("chapter_kind") or
        (local.chapter_kind if local.chapter else
         provider.chapter_kind if provider and provider.chapter else
         file_info.chapter_kind)
    )
    authors = overrides.get("authors") or local.authors or (
        provider.authors if provider else []
    )
    result.authors = [str(x).strip() for x in authors if str(x).strip()]
    result.provenance["authors"] = (
        "override" if overrides.get("authors") else "comicinfo" if local.authors
        else "provider" if provider and provider.authors else "empty"
    )
    assign("publisher", (overrides.get("publisher"), "override"),
           (local.publisher, "comicinfo"), (provider.publisher if provider else "", "provider"),
           (defaults.get("publisher"), "default"))
    assign("language", (overrides.get("language"), "override"),
           (local.language, "comicinfo"), (provider.language if provider else "", "provider"),
           (default_language, "library_default"), ("en", "fallback"))
    assign("description", (overrides.get("description"), "override"),
           (local.description, "comicinfo"), (provider.description if provider else "", "provider"),
           (defaults.get("description"), "default"))
    year = overrides.get("year") or local.year or (provider.year if provider else None)
    result.year = int(year) if year is not None else None
    result.provenance["year"] = (
        "override" if overrides.get("year") else "comicinfo" if local.year
        else "provider" if provider and provider.year else "empty"
    )
    genres = overrides.get("genres") or local.genres or (
        provider.genres if provider else []
    )
    result.genres = [str(x).strip() for x in genres if str(x).strip()]
    result.provenance["genres"] = (
        "override" if overrides.get("genres") else "comicinfo" if local.genres
        else "provider" if provider and provider.genres else "empty"
    )
    tags = overrides.get("tags") or local.tags or (
        provider.tags if provider else []
    )
    result.tags = [str(x).strip() for x in tags if str(x).strip()]
    result.provenance["tags"] = (
        "override" if overrides.get("tags") else "comicinfo" if local.tags
        else "provider" if provider and provider.tags else "empty"
    )
    identifiers = dict(local.identifiers)
    if provider:
        for key, value in provider.identifiers.items():
            identifiers.setdefault(key, value)
        for key, value in provider.external_ids.to_dict().items():
            identifiers.setdefault(key, value)
    identifiers.update({str(k): str(v) for k, v in (overrides.get("identifiers") or {}).items()})
    result.identifiers = identifiers
    result.external_ids = ExternalIds.from_dict(identifiers)
    result.match = provider.match if provider else MatchInfo()
    result.cover_page = overrides.get("cover_page", cover_page)
    result.cover_source = cover_source
    result.metadata_source = (
        "override" if overrides else "comicinfo" if local.comicinfo_present
        else "provider" if provider else "filename"
    )
    result.display_title = result.title or result.series
    return result
