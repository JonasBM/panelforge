"""Optional metadata provider configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class MetadataConfig:
    enabled: bool = field(default_factory=lambda: os.environ.get("PANELFORGE_METADATA_ENRICH", "").lower() in {"1", "true", "yes", "on"})
    offline: bool = False
    mangarr_url: str = field(default_factory=lambda: os.environ.get("PANELFORGE_MANGARR_URL", ""))
    mangarr_api_key: str = field(default_factory=lambda: os.environ.get("PANELFORGE_MANGARR_API_KEY", ""))
    allow_anilist: bool = True
    allow_mangaupdates: bool = True
    auto_confirm_exact: bool = True
    cache_ttl_hours: int = 168
    series_list_ttl_minutes: int = 60
    request_timeout_seconds: float = 10.0

    def validate(self) -> None:
        if self.cache_ttl_hours < 1 or self.cache_ttl_hours > 24 * 365:
            raise ValueError("metadata cache TTL must be between 1 hour and 1 year")
        if self.series_list_ttl_minutes < 1 or self.series_list_ttl_minutes > 24 * 60:
            raise ValueError("series list TTL must be between 1 and 1440 minutes")
        if self.request_timeout_seconds <= 0 or self.request_timeout_seconds > 60:
            raise ValueError("metadata request timeout must be between 0 and 60 seconds")
        if self.mangarr_url:
            from urllib.parse import urlsplit
            parts = urlsplit(self.mangarr_url)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise ValueError("mangarr_url must be an http(s) URL")
            if parts.username or parts.password:
                raise ValueError("mangarr_url must not contain embedded credentials")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "offline": self.offline,
            "mangarr_url": self.mangarr_url,
            "allow_anilist": self.allow_anilist,
            "allow_mangaupdates": self.allow_mangaupdates,
            "auto_confirm_exact": self.auto_confirm_exact,
            "cache_ttl_hours": self.cache_ttl_hours,
            "series_list_ttl_minutes": self.series_list_ttl_minutes,
            "request_timeout_seconds": self.request_timeout_seconds,
            "api_key_configured": bool(self.mangarr_api_key),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> MetadataConfig:
        data = data or {}
        env_enabled = os.environ.get("PANELFORGE_METADATA_ENRICH", "").lower() in {"1", "true", "yes", "on"}
        return cls(
            enabled=bool(data.get("enabled", env_enabled)),
            offline=bool(data.get("offline", False)),
            mangarr_url=str(
                data.get("mangarr_url")
                or os.environ.get("PANELFORGE_MANGARR_URL", "")
                or ""
            ),
            mangarr_api_key=os.environ.get("PANELFORGE_MANGARR_API_KEY", ""),
            allow_anilist=bool(data.get("allow_anilist", True)),
            allow_mangaupdates=bool(data.get("allow_mangaupdates", True)),
            auto_confirm_exact=bool(data.get("auto_confirm_exact", True)),
            cache_ttl_hours=int(data.get("cache_ttl_hours", 168)),
            series_list_ttl_minutes=int(data.get("series_list_ttl_minutes", 60)),
            request_timeout_seconds=float(data.get("request_timeout_seconds", 10.0)),
        )

    @property
    def cache_path(self) -> Path | None:
        return None
