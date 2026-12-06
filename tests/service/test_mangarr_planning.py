from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from panelforge.metadata.cache import MetadataCache
from panelforge.organization.identity import canonical_volume
from panelforge.organization.mangarr import load_series_details
from panelforge.organization.planner import build_plan
from panelforge.service.credentials import CredentialStore
from panelforge.service.settings import ServiceSettings


class _Handler(BaseHTTPRequestHandler):
    series: ClassVar[list[dict]] = []
    detail: ClassVar[dict | None] = None
    detail_status: ClassVar[int] = 200
    auth_status: ClassVar[int] = 200
    keys: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        type(self).keys.append(self.headers.get("X-Api-Key", ""))
        if self.path == "/api/v1/series":
            if self.auth_status != 200:
                self.send_response(self.auth_status)
                self.end_headers()
                return
            body = json.dumps(self.series).encode()
        elif self.path.startswith("/api/v1/series/"):
            if self.detail_status != 200:
                self.send_response(self.detail_status)
                self.end_headers()
                return
            body = json.dumps(self.detail or {}).encode()
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def mangarr_api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Handler.keys = []
    _Handler.detail_status = 200
    _Handler.auth_status = 200
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _settings(env, url: str, *, key: str = "secret") -> ServiceSettings:
    env.settings.metadata.enabled = True
    env.settings.metadata.mangarr_url = url
    env.settings.save()
    CredentialStore(env.settings.config_dir).set_mangarr_api_key(key)
    return ServiceSettings.load(env.settings.config_dir)


def _add_chapter(env, number: int) -> None:
    relative = f"Hunter x Hunter - Ch. {number:04d}.cbz"
    env.db.upsert_book({
        "library_id": env.settings.libraries[0].id,
        "relative_path": relative,
        "source_size": 100,
        "source_mtime_ns": 1,
        "source_sha256": hashlib.sha256(relative.encode()).hexdigest(),
        "series": "Hunter x Hunter",
        "volume": "",
        "chapter": f"{number:04d}",
        "title": relative,
        "direction": "rtl",
        "page_count": 20,
    })


def test_credentials_flow_into_live_mangarr_and_hxh_volume_38(env, mangarr_api):
    _Handler.series = [{
        "id": 2,
        "title": "Hunter x Hunter",
        "folder_name": "Hunter x Hunter",
    }]
    _Handler.detail = {
        "id": 2,
        "title": "Hunter x Hunter",
        "total_volumes": 39,
        "status": "hiatus",
        "chapters": [
            {"number": float(number), "volume": 38, "title": ""}
            for number in range(391, 401)
        ],
    }
    for number in range(391, 401):
        _add_chapter(env, number)

    settings = _settings(env, mangarr_api)
    assert settings.metadata.mangarr_api_key == "secret"
    data = load_series_details(settings, env.db, {"Hunter x Hunter"})
    assert data.state == "ok"
    detail, state = data.for_series("Hunter x Hunter")
    assert state == "matched" and detail is not None
    assert _Handler.keys[-1] == "secret"

    plan = build_plan(settings, env.db, mangarr_series=data)
    volume = next(item for item in plan.items
                  if item.kind == "virtual_volume"
                  and canonical_volume(item.identity.volume) == "38")
    assert volume.membership_status == "complete"
    assert volume.ready is True


def test_mangarr_distinguishes_unmatched_auth_and_membership(env, mangarr_api):
    _Handler.series = [{"id": 1, "title": "Something Else",
                        "folder_name": "Something Else"}]
    settings = _settings(env, mangarr_api)
    data = load_series_details(settings, env.db, {"Hunter x Hunter"})
    assert data.state == "ok"
    assert data.for_series("Hunter x Hunter")[1] == "series_unmatched"

    _Handler.series = [{"id": 2, "title": "Hunter x Hunter",
                        "folder_name": "Hunter x Hunter"}]
    MetadataCache(settings.metadata_cache_path).delete("mangarr", "series-list")
    _Handler.detail = {"id": 2, "title": "Hunter x Hunter", "chapters": []}
    data = load_series_details(settings, env.db, {"Hunter x Hunter"})
    assert data.for_series("Hunter x Hunter")[1] == "membership_unavailable"

    CredentialStore(settings.config_dir).set_mangarr_api_key("")
    no_key = ServiceSettings.load(settings.config_dir)
    data = load_series_details(no_key, env.db, {"Hunter x Hunter"})
    assert data.state == "auth_failed"

    CredentialStore(settings.config_dir).set_mangarr_api_key("bad")
    MetadataCache(settings.metadata_cache_path).delete("mangarr", "series-list")
    _Handler.auth_status = 401
    bad = ServiceSettings.load(settings.config_dir)
    data = load_series_details(bad, env.db, {"Hunter x Hunter"})
    assert data.state == "auth_failed"


def test_mangarr_verified_provider_id_beats_title(env, mangarr_api):
    _Handler.series = [{
        "id": 42,
        "title": "Unrelated Provider Title",
        "folder_name": "Unrelated Provider Title",
    }]
    _Handler.detail = {
        "id": 42,
        "title": "Unrelated Provider Title",
        "total_volumes": 1,
        "chapters": [{"number": 1.0, "volume": 1, "title": ""}],
    }
    settings = _settings(env, mangarr_api)
    data = load_series_details(
        settings, env.db, {"Local Series Name"},
        provider_ids={"Local Series Name": {"42"}},
    )
    detail, state = data.for_series("Local Series Name")
    assert state == "matched"
    assert detail is not None and detail["id"] == 42


def test_mangarr_matches_punctuation_variant(env, mangarr_api):
    _Handler.series = [{
        "id": 7,
        "title": "Demon Slayer: Kimetsu no Yaiba",
        "folder_name": "Demon Slayer Kimetsu no Yaiba",
    }]
    _Handler.detail = {
        "id": 7,
        "title": "Demon Slayer: Kimetsu no Yaiba",
        "total_volumes": 23,
        "chapters": [{"number": 1.0, "volume": 1, "title": ""}],
    }
    settings = _settings(env, mangarr_api)
    data = load_series_details(
        settings, env.db, {"Demon Slayer Kimetsu no Yaiba"}
    )
    detail, state = data.for_series("Demon Slayer Kimetsu no Yaiba")
    assert state == "matched"
    assert detail is not None


def test_mangarr_provider_unavailable(env):
    settings = _settings(env, "http://127.0.0.1:9")
    data = load_series_details(settings, env.db, {"Hunter x Hunter"})
    assert data.state in {"provider_unavailable", "auth_failed"}


def test_mangarr_membership_cache_refresh_bypasses_fresh_cache(env, mangarr_api):
    _Handler.series = [{
        "id": 2, "title": "Hunter x Hunter", "folder_name": "Hunter x Hunter",
    }]
    _Handler.detail = {"id": 2, "title": "Hunter x Hunter", "chapters": []}
    settings = _settings(env, mangarr_api)
    first = load_series_details(settings, env.db, {"Hunter x Hunter"})
    assert first.for_series("Hunter x Hunter")[1] == "membership_unavailable"

    _Handler.detail = {
        "id": 2, "title": "Hunter x Hunter",
        "chapters": [{"number": 1.0, "volume": 1, "title": ""}],
    }
    cached = load_series_details(settings, env.db, {"Hunter x Hunter"})
    assert cached.for_series("Hunter x Hunter")[1] == "membership_unavailable"
    refreshed = load_series_details(
        settings, env.db, {"Hunter x Hunter"}, refresh=True
    )
    detail, state = refreshed.for_series("Hunter x Hunter")
    assert state == "matched"
    assert detail is not None and detail["chapters"]
