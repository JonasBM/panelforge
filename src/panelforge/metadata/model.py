"""Versioned bibliographic metadata and provenance."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

METADATA_SCHEMA = "panelforge.book-metadata"
METADATA_VERSION = 1


@dataclass
class ExternalIds:
    mangarr: str | None = None
    anilist: str | None = None
    mangaupdates: str | None = None

    def to_dict(self) -> dict[str, str]:
        return {
            key: value for key, value in {
                "mangarr": self.mangarr,
                "anilist": self.anilist,
                "mangaupdates": self.mangaupdates,
            }.items() if value
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ExternalIds:
        data = data or {}
        return cls(
            mangarr=str(data["mangarr"]) if data.get("mangarr") else None,
            anilist=str(data["anilist"]) if data.get("anilist") else None,
            mangaupdates=str(data["mangaupdates"]) if data.get("mangaupdates") else None,
        )


@dataclass
class MatchInfo:
    method: str = "none"
    confidence: float | None = None
    confirmed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "confidence": self.confidence,
            "confirmed": self.confirmed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> MatchInfo:
        data = data or {}
        confidence = data.get("confidence")
        return cls(
            method=str(data.get("method", "none")),
            confidence=float(confidence) if confidence is not None else None,
            confirmed=bool(data.get("confirmed", False)),
        )


@dataclass
class BookMetadata:
    title: str = ""
    display_title: str = ""
    series: str = ""
    edition: str = ""
    volume: str = ""
    volume_sort: float | None = None
    chapter: str = ""
    chapter_sort: float | None = None
    chapter_kind: str = "none"
    authors: list[str] = field(default_factory=list)
    publisher: str = ""
    language: str = ""
    description: str = ""
    year: int | None = None
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    identifiers: dict[str, str] = field(default_factory=dict)
    cover_page: int | None = None
    cover_source: str = ""
    comicinfo_present: bool = False
    comicinfo_sha256: str | None = None
    external_ids: ExternalIds = field(default_factory=ExternalIds)
    match: MatchInfo = field(default_factory=MatchInfo)
    metadata_source: str = "local"
    provenance: dict[str, str] = field(default_factory=dict)

    @property
    def author(self) -> str:
        return ", ".join(self.authors)

    @property
    def title_sort(self) -> str:
        return _sort_text(self.title or self.display_title or self.series)

    @property
    def series_sort(self) -> str:
        return _sort_text(self.series)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": METADATA_SCHEMA,
            "version": METADATA_VERSION,
            "fields": {
                "title": {"value": self.title, "source": self.provenance.get("title", "empty")},
                "series": {"value": self.series, "source": self.provenance.get("series", "empty")},
                "edition": {"value": self.edition, "source": self.provenance.get("edition", "empty")},
                "volume": {"value": self.volume, "source": self.provenance.get("volume", "empty")},
                "chapter": {"value": self.chapter, "source": self.provenance.get("chapter", "empty")},
                "authors": {"value": list(self.authors), "source": self.provenance.get("authors", "empty")},
                "publisher": {"value": self.publisher, "source": self.provenance.get("publisher", "empty")},
                "language": {"value": self.language, "source": self.provenance.get("language", "empty")},
                "description": {"value": self.description, "source": self.provenance.get("description", "empty")},
                "year": {"value": self.year, "source": self.provenance.get("year", "empty")},
                "genres": {"value": list(self.genres), "source": self.provenance.get("genres", "empty")},
                "tags": {"value": list(self.tags), "source": self.provenance.get("tags", "empty")},
            },
            "display_title": self.display_title,
            "volume_sort": self.volume_sort,
            "chapter_sort": self.chapter_sort,
            "chapter_kind": self.chapter_kind,
            "identifiers": dict(self.identifiers),
            "external_ids": self.external_ids.to_dict(),
            "match": self.match.to_dict(),
            "cover": {
                "page_index": self.cover_page,
                "source": self.cover_source,
            },
            "comicinfo": {
                "present": self.comicinfo_present,
                "sha256": self.comicinfo_sha256,
            },
            "metadata_source": self.metadata_source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> BookMetadata:
        data = data or {}
        fields = data.get("fields") or {}

        def value(name: str, default):
            entry = fields.get(name) or {}
            return entry.get("value", default)

        def source(name: str) -> str:
            entry = fields.get(name) or {}
            return str(entry.get("source", "empty"))

        authors = value("authors", [])
        genres = value("genres", [])
        tags = value("tags", [])
        cover = data.get("cover") or {}
        comicinfo = data.get("comicinfo") or {}
        result = cls(
            title=str(value("title", "")),
            display_title=str(data.get("display_title") or value("title", "")),
            series=str(value("series", "")),
            edition=str(value("edition", "")),
            volume=str(value("volume", "")),
            chapter=str(value("chapter", "")),
            volume_sort=data.get("volume_sort"),
            chapter_sort=data.get("chapter_sort"),
            chapter_kind=str(data.get("chapter_kind", "none")),
            authors=[str(x) for x in authors] if isinstance(authors, list) else [],
            publisher=str(value("publisher", "")),
            language=str(value("language", "")),
            description=str(value("description", "")),
            year=int(value("year", None)) if value("year", None) is not None else None,
            genres=[str(x) for x in genres] if isinstance(genres, list) else [],
            tags=[str(x) for x in tags] if isinstance(tags, list) else [],
            identifiers={str(k): str(v) for k, v in (data.get("identifiers") or {}).items()},
            cover_page=cover.get("page_index"),
            cover_source=str(cover.get("source", "")),
            comicinfo_present=bool(comicinfo.get("present", False)),
            comicinfo_sha256=comicinfo.get("sha256"),
            external_ids=ExternalIds.from_dict(data.get("external_ids")),
            match=MatchInfo.from_dict(data.get("match")),
            metadata_source=str(data.get("metadata_source", "local")),
            provenance={
                name: source(name)
                for name in ("title", "series", "volume", "chapter", "authors",
                             "publisher", "language", "description", "year",
                             "genres", "tags")
            },
        )
        return result


def _sort_text(value: str) -> str:
    import re
    import unicodedata
    text = unicodedata.normalize("NFKC", value or "").casefold().strip()
    text = re.sub(r"^[^0-9a-zÀ-￿]+", "", text)
    text = re.sub(r"\s+", " ", text)
    return text
