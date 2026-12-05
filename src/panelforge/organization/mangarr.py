"""Optional Mangarr series-detail enrichment for the planning preview."""

from __future__ import annotations

import logging
from typing import Any

from ..metadata.cache import MetadataCache
from ..metadata.config import MetadataConfig
from ..metadata.filenames import normalize_series_key
from ..metadata.providers.mangarr import MangarrClient
from ..service.db import Database
from ..service.settings import ServiceSettings

log = logging.getLogger("panelforge.organization.mangarr")


def load_series_details(settings: ServiceSettings, db: Database,
                        series_names: set[str]) -> dict[str, Any]:
    """Return normalized series key -> Mangarr detail, best effort.

    The planner still works without this data; missing details mean volume
    completeness and chapter-to-volume mapping are unknown, not guessed.
    """
    cfg: MetadataConfig = settings.metadata
    if not cfg.enabled or not cfg.mangarr_url or not cfg.mangarr_api_key:
        return {}
    client = MangarrClient(cfg.mangarr_url, cfg.mangarr_api_key)
    cache = MetadataCache(settings.metadata_cache_path)
    try:
        series = client.list_series(cache)
    except Exception as exc:
        log.warning("Mangarr series list unavailable: %s", exc)
        return {}
    wanted = {normalize_series_key(name) for name in series_names if name}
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
        matches = names & wanted
        if len(matches) == 1:
            key = next(iter(matches))
            by_key.setdefault(key, item)
    details: dict[str, Any] = {}
    for key, item in by_key.items():
        series_id = str(item.get("id") or "")
        if not series_id:
            continue
        try:
            detail = client.series_detail(series_id, cache)
        except Exception as exc:
            log.warning("Mangarr detail unavailable for %s: %s", series_id, exc)
            continue
        if isinstance(detail, dict):
            details[key] = detail
    return details
