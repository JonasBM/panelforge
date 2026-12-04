"""Public AniList GraphQL metadata provider."""

from __future__ import annotations

import re
from typing import Any

from ..cache import MetadataCache
from ..http import HttpClient, MetadataHttpError
from ..model import BookMetadata, ExternalIds

API_URL = "https://graphql.anilist.co"
_QUERY = """
query ($id: Int) {
  Media(id: $id, type: MANGA) {
    id idMal
    title { romaji english native }
    synonyms
    description(asHtml: false)
    status
    startDate { year }
    genres
    chapters volumes
    externalLinks { url site }
  }
}
"""


class AniListClient:
    def __init__(self) -> None:
        self.http = HttpClient("anilist", requests_per_second=1.0)

    def get(self, media_id: str, cache: MetadataCache, *,
            ttl_seconds: float = 168 * 3600) -> tuple[BookMetadata | None, dict[str, str]]:
        key = f"media:{media_id}"
        hit = cache.get("anilist", key, allow_stale=True)
        if hit and not hit[1]:
            return self._to_metadata(hit[0]), {}
        try:
            data = self.http.request(
                "POST", API_URL,
                json={"query": _QUERY, "variables": {"id": int(media_id)}},
            )
        except MetadataHttpError:
            if hit:
                return self._to_metadata(hit[0]), {}
            raise
        media = ((data or {}).get("data") or {}).get("Media")
        if not isinstance(media, dict):
            return None, {}
        cache.set("anilist", key, media, ttl_seconds=ttl_seconds)
        extra: dict[str, str] = {}
        for link in media.get("externalLinks") or []:
            url = str(link.get("url") or "")
            match = re.search(r"mangaupdates\.com/series/([A-Za-z0-9]+)", url, re.IGNORECASE)
            if match:
                extra["mangaupdates"] = match.group(1)
        return self._to_metadata(media), extra

    @staticmethod
    def _to_metadata(media: dict[str, Any]) -> BookMetadata:
        titles = media.get("title") or {}
        title = titles.get("english") or titles.get("romaji") or titles.get("native") or ""
        synonyms = [str(x) for x in media.get("synonyms") or [] if str(x).strip()]
        genres = [str(x) for x in media.get("genres") or [] if str(x).strip()]
        year = (media.get("startDate") or {}).get("year")
        return BookMetadata(
            title=title,
            display_title=title,
            series=title,
            language="",
            description=str(media.get("description") or ""),
            year=int(year) if year else None,
            genres=genres,
            tags=synonyms,
            external_ids=ExternalIds(anilist=str(media.get("id")) if media.get("id") else None),
            identifiers={"anilist": str(media.get("id"))} if media.get("id") else {},
            metadata_source="anilist",
            provenance={"series": "provider", "title": "provider",
                        "description": "provider", "year": "provider",
                        "genres": "provider"},
        )
