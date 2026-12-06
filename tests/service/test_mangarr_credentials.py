from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from panelforge.service.api import create_app
from panelforge.service.credentials import CredentialStore
from tests.service.auth_utils import login


def _post_settings(client, **values):
    data = {
        "mangarr_url": "",
        "metadata_enabled": "on",
        "allow_anilist": "on",
        "allow_mangaupdates": "on",
        "auto_confirm_exact": "on",
        "direction_manga": "rtl",
        "automation_manga": "manual",
        "scan_interval_seconds": "900",
    }
    data.update(values)
    return client.post("/ui/settings", data=data, follow_redirects=False)


def _credential(env) -> CredentialStore:
    return CredentialStore(env.settings.config_dir)


def test_mangarr_credential_save_replace_clear_and_no_leak(env):
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        response = _post_settings(
            client, mangarr_url="http://mangarr:3000", mangarr_api_key="first-key"
        )
        assert response.status_code == 303
        store = _credential(env)
        assert store.mangarr_api_key == "first-key"
        assert (store.path.stat().st_mode & 0o777) == 0o600
        assert "first-key" not in (env.settings.config_dir / "settings.json").read_text()

        page = client.get("/settings")
        assert page.status_code == 200
        assert "first-key" not in page.text
        assert "API key configured" in page.text
        settings_api = client.get("/api/settings").json()
        assert settings_api["metadata"]["api_key_configured"] is True
        assert "first-key" not in json.dumps(settings_api)

        # An unrelated settings save keeps the credential.
        assert _post_settings(
            client, mangarr_url="http://mangarr:3000",
            mangarr_api_key="",
        ).status_code == 303
        assert store.mangarr_api_key == "first-key"

        # Replacement.
        assert _post_settings(
            client, mangarr_url="http://mangarr:3000", mangarr_api_key="second-key"
        ).status_code == 303
        assert store.mangarr_api_key == "second-key"

        # Explicit clear.
        assert _post_settings(
            client, mangarr_url="http://mangarr:3000",
            clear_mangarr_api_key="on",
        ).status_code == 303
        assert store.mangarr_api_key == ""
        assert not store.path.exists()
        assert client.get("/api/settings").json()["metadata"]["api_key_configured"] is False


def test_mangarr_url_change_clears_stored_key_unless_confirmed(env):
    store = _credential(env)
    store.set_mangarr_api_key("existing-key")
    env.settings.metadata.mangarr_url = "http://old:3000"
    env.settings.metadata.mangarr_api_key = "existing-key"
    env.settings.save()

    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        assert _post_settings(
            client, mangarr_url="http://new:3000", mangarr_api_key=""
        ).status_code == 303
        assert store.mangarr_api_key == ""

    # A second change with explicit confirmation keeps the stored key.
    store.set_mangarr_api_key("existing-key")
    env.settings.metadata.mangarr_url = "http://new:3000"
    env.settings.metadata.mangarr_api_key = "existing-key"
    env.settings.save()
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        assert _post_settings(
            client, mangarr_url="http://third:3000", mangarr_api_key="",
            confirm_keep_mangarr_key="on",
        ).status_code == 303
        assert store.mangarr_api_key == "existing-key"


class _MangarrHandler(BaseHTTPRequestHandler):
    received_keys: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        if self.path != "/api/v1/series":
            self.send_response(404)
            self.end_headers()
            return
        type(self).received_keys.append(self.headers.get("X-Api-Key", ""))
        payload = json.dumps([{"id": 1, "title": "A"}, {"id": 2, "title": "B"}]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def mangarr_server():
    _MangarrHandler.received_keys = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MangarrHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_mangarr_test_connection_uses_live_api_and_explicit_confirmation(
    env, mangarr_server
):
    stored = _credential(env)
    stored.set_mangarr_api_key("stored-key")
    env.settings.metadata.mangarr_url = "http://old:9"
    env.settings.metadata.mangarr_api_key = "stored-key"
    env.settings.save()

    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)

        response = client.post(
            "/ui/settings/mangarr/test",
            data={"mangarr_url": mangarr_server, "mangarr_api_key": "typed-key"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "mangarr+connection+ok+2+series" in response.headers["location"]
        assert _MangarrHandler.received_keys[-1] == "typed-key"

        # A stored key must not be sent to a changed server without consent.
        response = client.post(
            "/ui/settings/mangarr/test",
            data={"mangarr_url": mangarr_server, "mangarr_api_key": ""},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "explicit+credential+confirmation" in response.headers["location"]
        assert _MangarrHandler.received_keys[-1] == "typed-key"

        response = client.post(
            "/ui/settings/mangarr/test",
            data={
                "mangarr_url": mangarr_server,
                "mangarr_api_key": "",
                "confirm_keep_mangarr_key": "on",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "mangarr+connection+ok+2+series" in response.headers["location"]
        assert _MangarrHandler.received_keys[-1] == "stored-key"


def test_mangarr_url_change_invalidates_provider_cache_and_links(env):
    from panelforge.metadata.cache import MetadataCache

    env.settings.metadata.mangarr_url = "http://old:3000"
    env.settings.save()
    cache = MetadataCache(env.settings.metadata_cache_path)
    cache.set("mangarr", "series-list", [{"id": 1}], ttl_seconds=3600)
    env.db.set_series_link("manga", "Series", "mangarr", "1",
                           method="exact", confirmed=True)

    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        assert _post_settings(
            client, mangarr_url="http://new:3000", mangarr_api_key=""
        ).status_code == 303

    assert cache.get("mangarr", "series-list", allow_stale=True) is None
    assert env.db.get_series_link("manga", "Series", "mangarr") is None
