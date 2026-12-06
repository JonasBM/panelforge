"""Optional Mangarr series-detail enrichment for the planning preview."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..metadata.cache import MetadataCache
from ..metadata.config import MetadataConfig
from ..metadata.filenames import normalize_series_key
from ..metadata.http import MetadataHttpError
from ..metadata.providers.mangarr import MangarrClient
from ..service.db import Database
from ..service.settings import ServiceSettings

log = logging.getLogger("panelforge.organization.mangarr")


@dataclass
class MangarrData:
    """Provider state plus matched series details for one plan request.

    ``state`` describes the provider/list operation. ``series_states`` records
    per-source-series outcomes such as ``series_unmatched`` or
    ``membership_unavailable``.
    """

    state: str = "disabled"
    detail: str = ""
    details: dict[str, Any] = field(default_factory=dict)
    series_states: dict[str, str] = field(default_factory=dict)

    def for_series(self, series: str) -> tuple[dict[str, Any] | None, str]:
        key = normalize_series_key(series)
        if self.state != "ok":
            return None, self.state
        detail = self.details.get(key)
        if isinstance(detail, dict):
            return detail, "matched"
        return None, self.series_states.get(key, "series_unmatched")

    def for_provider_id(self, provider_id: str | None) -> dict[str, Any] | None:
        if self.state != "ok" or not provider_id:
            return None
        for detail in self.details.values():
            if str(detail.get("id") or "") == str(provider_id):
                return detail
        return None

    def for_external_ids(self, mangarr_id: str | None = None,
                         anilist_id: str | None = None,
                         mangaupdates_id: str | None = None) -> dict[str, Any] | None:
        if self.state != "ok":
            return None
        for detail in self.details.values():
            if mangarr_id and str(detail.get("id") or "") == str(mangarr_id):
                return detail
            if anilist_id and str(detail.get("anilist_id") or "") == str(anilist_id):
                return detail
            if (mangaupdates_id
                    and str(detail.get("mangaupdates_id") or "") == str(mangaupdates_id)):
                return detail
        return None


def _provider_failure(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, MetadataHttpError):
        if exc.status in {401, 403}:
            return "auth_failed", f"Mangarr authentication failed ({exc.status})"
        return "provider_unavailable", "Mangarr API is unavailable"
    return "provider_unavailable", "Mangarr API is unavailable"


def load_series_details(settings: ServiceSettings, db: Database,
                        series_names: set[str],
                        provider_ids: dict[str, set[str]] | None = None,
                        series_aliases: dict[str, str] | None = None,
                        *, cache_only: bool = False,
                        refresh: bool = False) -> MangarrData:
    """Return matched Mangarr details with explicit provider states.

    The planner still works without provider data; every unmatched or failed
    state is surfaced as membership unknown rather than guessed complete.
    """
    cfg: MetadataConfig = settings.metadata
    if not cfg.enabled:
        return MangarrData("disabled", "Mangarr metadata enrichment is disabled")
    if not cfg.mangarr_url:
        return MangarrData("disabled", "Mangarr URL is not configured")
    if not cfg.mangarr_api_key:
        return MangarrData("auth_failed", "Mangarr API key is not configured")

    client = MangarrClient(cfg.mangarr_url, cfg.mangarr_api_key)
    if cache_only and not Path(settings.metadata_cache_path).is_file():
        return MangarrData("provider_unavailable", "provider cache is not populated")
    cache = MetadataCache(settings.metadata_cache_path)
    if cache_only:
        hit = cache.get("mangarr", "series-list", allow_stale=True)
        if not hit or not isinstance(hit[0], list):
            return MangarrData("provider_unavailable", "provider cache has no series list")
        series = list(hit[0])
    else:
        try:
            series = client.list_series(cache, refresh=refresh)
        except Exception as exc:
            state, detail = _provider_failure(exc)
            log.warning("Mangarr series list unavailable: %s", detail)
            return MangarrData(state, detail)

    wanted = {normalize_series_key(name): name for name in series_names if name}
    by_key: dict[str, dict[str, Any]] = {}
    for item in series:
        if not isinstance(item, dict):
            continue
        names = {
            normalize_series_key(str(item.get("folder_name") or "")),
            normalize_series_key(str(item.get("title") or "")),
            normalize_series_key(str(item.get("english_title") or "")),
        }
        for line in str(item.get("alt_titles") or "").splitlines():
            names.add(normalize_series_key(line))
        matches = names & set(wanted)
        if len(matches) == 1:
            key = next(iter(matches))
            by_key.setdefault(key, item)

    # A verified provider identifier is stronger than a title match and also
    # resolves punctuation/alias discrepancies.
    if provider_ids:
        for source_name, ids in provider_ids.items():
            key = normalize_series_key(source_name)
            if key not in wanted or key in by_key or not ids:
                continue
            for item in series:
                if not isinstance(item, dict):
                    continue
                item_ids = {
                    str(item.get("id") or ""),
                    str(item.get("anilist_id") or ""),
                    str(item.get("mangaupdates_id") or ""),
                } - {""}
                if item_ids & {str(value) for value in ids}:
                    by_key[key] = item
                    break

    data = MangarrData("ok")
    for key in wanted:
        if key not in by_key:
            data.series_states[key] = "series_unmatched"
    for key, item in by_key.items():
        series_id = str(item.get("id") or "")
        if not series_id:
            data.series_states[key] = "membership_unavailable"
            continue
        if cache_only:
            hit = cache.get("mangarr", f"series:{series_id}", allow_stale=True)
            detail = hit[0] if hit and isinstance(hit[0], dict) else None
        else:
            try:
                detail = client.series_detail(series_id, cache, refresh=refresh)
            except Exception as exc:
                state, reason = _provider_failure(exc)
                log.warning("Mangarr detail unavailable for %s: %s", series_id, reason)
                data.series_states[key] = (
                    "auth_failed" if state == "auth_failed" else "membership_unavailable"
                )
                continue
        if isinstance(detail, dict) and detail.get("chapters"):
            data.details[key] = detail
            alias = (series_aliases or {}).get(wanted.get(key, ""))
            if alias:
                data.details[normalize_series_key(alias)] = detail
            data.series_states[key] = "matched"
        else:
            data.series_states[key] = "membership_unavailable"
    return data
