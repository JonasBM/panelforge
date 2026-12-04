"""Small, bounded HTTP adapter for optional metadata providers."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

USER_AGENT = "PanelForge/0.1 (+https://github.com/JonasBM/panelforge)"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class MetadataHttpError(RuntimeError):
    def __init__(self, provider: str, status: int | None, message: str,
                 *, retryable: bool = False) -> None:
        super().__init__(message)
        self.provider = provider
        self.status = status
        self.retryable = retryable


@dataclass
class RateLimiter:
    rate: float = 1.0
    last: float = field(default=0.0, init=False)

    def wait(self) -> None:
        interval = 1.0 / max(self.rate, 0.001)
        delay = self.last + interval - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self.last = time.monotonic()


def redact_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        netloc = parts.netloc
        if parts.username or parts.password:
            host = parts.hostname or ""
            netloc = f"{host}:{parts.port}" if parts.port else host
        query = "&".join(
            item.split("=", 1)[0] + "=<redacted>"
            if "=" in item and any(
                word in item.split("=", 1)[0].lower()
                for word in ("key", "token", "secret", "auth", "password")
            ) else item
            for item in parts.query.split("&") if item
        )
        return urlunsplit((parts.scheme, netloc, parts.path, query, ""))
    except Exception:
        return "<invalid-url>"


class HttpClient:
    def __init__(self, provider: str, *, requests_per_second: float = 1.0,
                 timeout: tuple[float, float] = (3.05, 10.0),
                 max_attempts: int = 3) -> None:
        self.provider = provider
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT,
                                     "Accept": "application/json"})
        self.limiter = RateLimiter(requests_per_second)
        self.timeout = timeout
        self.max_attempts = max_attempts

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}) or {})
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            self.limiter.wait()
            try:
                response = self.session.request(
                    method, url, headers=headers, timeout=self.timeout,
                    stream=True, **kwargs,
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt + 1 >= self.max_attempts:
                    raise MetadataHttpError(
                        self.provider, None, f"{type(exc).__name__}: request failed",
                        retryable=True,
                    ) from exc
                time.sleep(min(4.0, 0.4 * (2 ** attempt)) + random.random() * 0.2)
                continue
            if response.status_code == 200:
                content = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        response.close()
                        raise MetadataHttpError(
                            self.provider, 200, "response body exceeds 8 MiB",
                            retryable=False,
                        )
                response.close()
                try:
                    import json as _json
                    return _json.loads(bytes(content).decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise MetadataHttpError(
                        self.provider, 200, "response is not JSON", retryable=False
                    ) from exc
            status = response.status_code
            retryable = status in {429, 500, 502, 503, 504}
            response_headers = dict(response.headers)
            response.close()
            if not retryable or attempt + 1 >= self.max_attempts:
                raise MetadataHttpError(
                    self.provider, status,
                    f"HTTP {status} from {redact_url(url)}",
                    retryable=retryable,
                )
            retry_after = response_headers.get("Retry-After")
            delay = 1.0
            if retry_after:
                try:
                    delay = min(30.0, float(retry_after))
                except ValueError:
                    pass
            time.sleep(delay + random.random() * 0.2)
        raise MetadataHttpError(
            self.provider, None, f"{type(last_error).__name__}: request failed",
            retryable=True,
        )
