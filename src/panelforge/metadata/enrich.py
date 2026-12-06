"""Resolve local and optional external bibliographic metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..cbz import BookArchive
from .cache import MetadataCache
from .config import MetadataConfig
from .filenames import FilenameInfo
from .http import MetadataHttpError
from .merge import merge_metadata
from .model import BookMetadata, ExternalIds, MatchInfo
from .providers.anilist import AniListClient
from .providers.mangarr import MangarrClient
from .providers.mangaupdates import MangaUpdatesClient


@dataclass
class MetadataResolution:
    metadata: BookMetadata
    warnings: list[str]


def _provider_from_mangarr(detail: dict[str, Any], match: MatchInfo) -> BookMetadata:
    series = str(detail.get("title") or detail.get("english_title") or "")
    genres = [x.strip() for x in str(detail.get("genres") or "").split(",") if x.strip()]
    return BookMetadata(
        title=series,
        display_title=series,
        series=series,
        description=str(detail.get("description") or ""),
        year=int(detail["year"]) if detail.get("year") else None,
        genres=genres,
        external_ids=ExternalIds(
            mangarr=str(detail.get("id")) if detail.get("id") is not None else None,
            anilist=str(detail.get("anilist_id")) if detail.get("anilist_id") else None,
            mangaupdates=str(detail.get("mangaupdates_id")) if detail.get("mangaupdates_id") else None,
        ),
        identifiers={
            key: value for key, value in {
                "mangarr": str(detail.get("id")) if detail.get("id") is not None else None,
                "anilist": str(detail.get("anilist_id")) if detail.get("anilist_id") else None,
                "mangaupdates": str(detail.get("mangaupdates_id")) if detail.get("mangaupdates_id") else None,
            }.items() if value
        },
        match=match,
        metadata_source="mangarr",
        provenance={
            "series": "provider" if series else "empty",
            "description": "provider" if detail.get("description") else "empty",
            "genres": "provider" if genres else "empty",
            "year": "provider" if detail.get("year") else "empty",
        },
    )


def _merge_provider(base: BookMetadata, extra: BookMetadata) -> BookMetadata:
    """Fill only missing provider fields; never override local values."""
    result = BookMetadata.from_dict(base.to_dict())
    for field in ("title", "series", "edition", "publisher", "language", "description"):
        if not getattr(result, field) and getattr(extra, field):
            setattr(result, field, getattr(extra, field))
    if not result.authors and extra.authors:
        result.authors = list(extra.authors)
    if result.year is None and extra.year is not None:
        result.year = extra.year
    if not result.genres and extra.genres:
        result.genres = list(extra.genres)
    if not result.tags and extra.tags:
        result.tags = list(extra.tags)
    for key, value in extra.identifiers.items():
        result.identifiers.setdefault(key, value)
    result.external_ids = ExternalIds.from_dict(result.identifiers)
    if extra.match.confirmed:
        result.match = extra.match
    return result


def resolve_metadata(
    archive: BookArchive,
    filename: FilenameInfo,
    *,
    parent: str = "",
    parent_parent: str = "",
    overrides: dict[str, Any] | None = None,
    config: MetadataConfig | None = None,
    cache: MetadataCache | None = None,
    allow_network: bool | None = None,
) -> MetadataResolution:
    """Resolve local metadata and, if enabled, best-effort provider metadata."""
    config = config or MetadataConfig()
    overrides = dict(overrides or {})
    warnings: list[str] = []
    cover_index = overrides.get("cover_page")
    if cover_index is None:
        cover_index = archive.cover_index()
    if not isinstance(cover_index, int) or cover_index < 0 or cover_index >= archive.page_count:
        cover_index = archive.cover_index()
    cover_source = (
        "override" if "cover_page" in overrides
        else "comicinfo-front-cover" if archive.comicinfo.front_cover is not None
        else "page-1"
    )
    base = merge_metadata(
        comicinfo=archive.comicinfo,
        filename=filename,
        defaults={
            "comicinfo_sha256": archive.comicinfo_sha256,
        },
        overrides=overrides,
        default_language="",
        cover_page=cover_index,
        cover_source=cover_source,
    )
    base.comicinfo_sha256 = archive.comicinfo_sha256
    base.comicinfo_present = archive.comicinfo_xml is not None
    if not base.language:
        base.language = "en"
        base.provenance["language"] = "fallback"

    online = config.enabled and not config.offline
    if allow_network is not None:
        online = online and allow_network
    if not online or cache is None:
        return MetadataResolution(base, warnings)

    provider: BookMetadata | None = None
    mangarr_id = base.external_ids.mangarr
    if config.mangarr_url and config.mangarr_api_key:
        try:
            client = MangarrClient(config.mangarr_url, config.mangarr_api_key)
            if mangarr_id:
                detail = client.series_detail(mangarr_id, cache, ttl_seconds=config.cache_ttl_hours * 3600)
                match = MatchInfo("stable-id", 1.0, True)
            else:
                matched = client.match(
                    folder=parent, series_title=base.series, title=base.title,
                    volume=base.volume, chapter=base.chapter, cache=cache,
                    auto_confirm_exact=config.auto_confirm_exact,
                    anilist_id=base.identifiers.get("anilist"),
                    mangaupdates_id=base.identifiers.get("mangaupdates"),
                )
                detail = (
                    client.series_detail(str(matched.series.get("id")), cache,
                                         ttl_seconds=config.cache_ttl_hours * 3600)
                    if matched else None
                )
                match = MatchInfo(matched.method, matched.confidence, True) if matched else MatchInfo()
            if detail:
                provider = _provider_from_mangarr(detail, match)
        except MetadataHttpError as exc:
            warnings.append(f"Mangarr metadata unavailable: {exc}")

    anilist_id = (provider.identifiers.get("anilist") if provider else None) or base.identifiers.get("anilist")
    mu_id = (provider.identifiers.get("mangaupdates") if provider else None) or base.identifiers.get("mangaupdates")

    if config.allow_mangaupdates:
        try:
            mu_client = MangaUpdatesClient()
            mu_meta = (
                mu_client.get(str(mu_id), cache)
                if mu_id else (
                    mu_client.search_exact(base.series or base.title, cache)
                    if config.auto_confirm_exact and (base.series or base.title) else None
                )
            )
            if mu_meta:
                mu_meta.match = MatchInfo("mangaupdates-exact", 1.0, True)
                provider = _merge_provider(provider, mu_meta) if provider else mu_meta
        except MetadataHttpError as exc:
            warnings.append(f"MangaUpdates metadata unavailable: {exc}")

    if config.allow_anilist and anilist_id:
        try:
            ani_meta, extra_ids = AniListClient().get(str(anilist_id), cache)
            if ani_meta:
                for key, value in extra_ids.items():
                    ani_meta.identifiers.setdefault(key, value)
                    ani_meta.external_ids = ExternalIds.from_dict(ani_meta.identifiers)
                provider = _merge_provider(provider, ani_meta) if provider else ani_meta
        except MetadataHttpError as exc:
            warnings.append(f"AniList metadata unavailable: {exc}")

    if provider is None:
        return MetadataResolution(base, warnings)
    merged = merge_metadata(
        comicinfo=archive.comicinfo,
        filename=filename,
        defaults={"comicinfo_sha256": archive.comicinfo_sha256},
        overrides=overrides,
        provider=provider,
        default_language="en",
        cover_page=cover_index,
        cover_source=cover_source,
    )
    merged.comicinfo_sha256 = archive.comicinfo_sha256
    merged.comicinfo_present = archive.comicinfo_xml is not None
    return MetadataResolution(merged, warnings)
