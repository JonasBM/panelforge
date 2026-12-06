"""Optional Mangarr public API client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..cache import MetadataCache
from ..filenames import normalize_series_key
from ..http import HttpClient, MetadataHttpError


@dataclass
class SeriesMatch:
    series: dict[str, Any]
    method: str
    confidence: float


class MangarrClient:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base = base_url.rstrip("/")
        if self.base.endswith("/api/v1"):
            self.api = self.base
        else:
            self.api = f"{self.base}/api/v1"
        self.key = api_key
        self.http = HttpClient("mangarr", requests_per_second=2.0)

    def _get(self, path: str) -> Any:
        if not self.key:
            raise MetadataHttpError("mangarr", None, "Mangarr API key is not configured")
        return self.http.request(
            "GET", f"{self.api}{path}", headers={"X-Api-Key": self.key}
        )

    def test_connection(self) -> int:
        """Call the live series endpoint and return the series count.

        This bypasses the metadata cache so an administrator's Test connection
        action reflects the configured server and credential.
        """
        data = self._get("/series")
        return len(data) if isinstance(data, list) else 0

    def list_series(self, cache: MetadataCache, *, ttl_seconds: float = 3600,
                    refresh: bool = False) -> list[dict[str, Any]]:
        hit = cache.get("mangarr", "series-list", allow_stale=True)
        if hit and not hit[1] and not refresh:
            return list(hit[0])
        try:
            data = self._get("/series")
            if isinstance(data, list):
                cache.set("mangarr", "series-list", data, ttl_seconds=ttl_seconds)
                return data
        except MetadataHttpError as exc:
            if exc.status in {401, 403}:
                raise
            if hit:
                return list(hit[0])
            raise
        return []

    def series_detail(self, series_id: str, cache: MetadataCache, *,
                      ttl_seconds: float = 168 * 3600,
                      refresh: bool = False) -> dict[str, Any] | None:
        key = f"series:{series_id}"
        hit = cache.get("mangarr", key, allow_stale=True)
        if hit and not hit[1] and not refresh:
            return hit[0] if isinstance(hit[0], dict) else None
        try:
            data = self._get(f"/series/{series_id}")
            if isinstance(data, dict):
                cache.set("mangarr", key, data, ttl_seconds=ttl_seconds)
                return data
        except MetadataHttpError as exc:
            if exc.status in {401, 403}:
                raise
            if hit and isinstance(hit[0], dict):
                return hit[0]
            raise
        return None

    def match(
        self,
        *,
        folder: str,
        series_title: str,
        title: str,
        volume: str,
        chapter: str,
        cache: MetadataCache,
        auto_confirm_exact: bool = True,
        anilist_id: str | None = None,
        mangaupdates_id: str | None = None,
    ) -> SeriesMatch | None:
        series_list = self.list_series(cache)
        wanted = {
            normalize_series_key(folder),
            normalize_series_key(series_title),
            normalize_series_key(title),
        } - {""}
        if mangaupdates_id:
            by_id = [
                series for series in series_list
                if str(series.get("mangaupdates_id") or "") == str(mangaupdates_id)
            ]
            if len(by_id) == 1:
                return SeriesMatch(by_id[0], "stable-id", 1.0)
        if anilist_id:
            by_id = [
                series for series in series_list
                if str(series.get("anilist_id") or "") == str(anilist_id)
            ]
            if len(by_id) == 1:
                return SeriesMatch(by_id[0], "stable-id", 1.0)
        folder_key = normalize_series_key(folder)
        folder_matches = [
            series for series in series_list
            if folder_key
            and normalize_series_key(str(series.get("folder_name") or "")) == folder_key
        ]
        if len(folder_matches) == 1:
            return SeriesMatch(folder_matches[0], "folder-exact", 1.0)
        candidates: list[dict[str, Any]] = []
        for series in series_list:
            names = {
                normalize_series_key(str(series.get("folder_name") or "")),
                normalize_series_key(str(series.get("title") or "")),
                normalize_series_key(str(series.get("english_title") or "")),
            }
            names.update(
                normalize_series_key(line)
                for line in str(series.get("alt_titles") or "").splitlines()
                if line.strip()
            )
            if wanted & names:
                candidates.append(series)
        if not candidates:
            return None
        if len(candidates) == 1:
            return SeriesMatch(candidates[0], "title-exact", 1.0)
        # Multiple exact names can happen for a parent folder spanning volumes.
        # Resolve only when a chapter/file path is unique.
        resolved: list[SeriesMatch] = []
        for series in candidates:
            detail = self.series_detail(str(series.get("id")), cache)
            if not detail:
                continue
            chapters = detail.get("chapters") or []
            for item in chapters:
                file_path = str(item.get("file_path") or "").replace("\\", "/")
                if chapter and str(item.get("number")) == str(chapter):
                    resolved.append(SeriesMatch(series, "chapter-exact", 0.95))
                    break
                if volume and file_path and chapter and file_path.rsplit("/", 1)[-1].startswith(
                    str(series.get("folder_name") or "")
                ):
                    # A file-path/volume fallback is only a candidate; exact
                    # chapter matching above is preferred.
                    pass
        if len(resolved) == 1 and auto_confirm_exact:
            return resolved[0]
        return None
