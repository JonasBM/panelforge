"""Public MangaUpdates v1 metadata provider."""

from __future__ import annotations

from typing import Any

from ..cache import MetadataCache
from ..filenames import normalize_series_key
from ..http import HttpClient, MetadataHttpError
from ..model import BookMetadata, ExternalIds

API_URL = "https://api.mangaupdates.com/v1"


class MangaUpdatesClient:
    def __init__(self) -> None:
        self.http = HttpClient("mangaupdates", requests_per_second=1.0)

    def get(self, series_id: str, cache: MetadataCache, *,
            ttl_seconds: float = 168 * 3600) -> BookMetadata | None:
        key = f"series:{series_id}"
        hit = cache.get("mangaupdates", key, allow_stale=True)
        if hit and not hit[1]:
            return self._to_metadata(hit[0])
        try:
            record = self.http.request("GET", f"{API_URL}/series/{series_id}")
        except MetadataHttpError:
            if hit:
                return self._to_metadata(hit[0])
            raise
        if not isinstance(record, dict):
            return None
        cache.set("mangaupdates", key, record, ttl_seconds=ttl_seconds)
        return self._to_metadata(record)

    def search_exact(self, title: str, cache: MetadataCache) -> BookMetadata | None:
        key = "search:" + normalize_series_key(title)
        hit = cache.get("mangaupdates", key, allow_stale=True)
        if hit and not hit[1]:
            return self._to_metadata(hit[0])
        try:
            data = self.http.request(
                "POST", f"{API_URL}/series/search",
                json={"search": title},
            )
        except MetadataHttpError:
            if hit:
                return self._to_metadata(hit[0])
            raise
        wanted = normalize_series_key(title)
        for result in (data or {}).get("results") or []:
            record = result.get("record") or {}
            names = {normalize_series_key(str(record.get("title") or ""))}
            names.update(
                normalize_series_key(str(item.get("title") or ""))
                for item in record.get("associated") or []
            )
            if wanted and wanted in names:
                cache.set("mangaupdates", key, record, ttl_seconds=168 * 3600)
                return self._to_metadata(record)
        return None

    @staticmethod
    def _to_metadata(record: dict[str, Any]) -> BookMetadata:
        title = str(record.get("title") or "")
        associated = [str(x.get("title")) for x in record.get("associated") or []
                      if x.get("title")]
        authors = []
        for item in record.get("authors") or []:
            name = str(item.get("name") or "").strip()
            if name and name not in authors:
                authors.append(name)
        genres = [str(x.get("genre")) for x in record.get("genres") or []
                  if x.get("genre")]
        import re
        description = re.sub(
            r"\[([^\]]*)\]\([^)]*\)", r"\1", str(record.get("description") or "")
        )
        year = str(record.get("year") or "")
        series_id = str(record.get("series_id") or "")
        return BookMetadata(
            title=title,
            display_title=title,
            series=title,
            authors=authors,
            description=description,
            year=int(year[:4]) if year[:4].isdigit() else None,
            genres=genres,
            tags=associated,
            external_ids=ExternalIds(mangaupdates=series_id or None),
            identifiers={"mangaupdates": series_id} if series_id else {},
            metadata_source="mangaupdates",
            provenance={
                "title": "provider", "series": "provider",
                "authors": "provider" if authors else "empty",
                "description": "provider" if description else "empty",
                "year": "provider" if year else "empty",
                "genres": "provider" if genres else "empty",
            },
        )
