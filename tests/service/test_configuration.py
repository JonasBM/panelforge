from __future__ import annotations

import base64
import json
from pathlib import Path

from fastapi.testclient import TestClient

from panelforge.metadata.config import MetadataConfig
from panelforge.service import settings as settings_module
from panelforge.service.api import create_app
from panelforge.service.settings import (
    CwaConfig,
    LibraryConfig,
    ServiceSettings,
)


def _auth(env) -> dict[str, str]:
    env.settings.auth_token = "secret"
    env.settings.save()
    return {"Authorization": "Basic " + base64.b64encode(b"u:secret").decode()}


def _loaded(config_dir: Path) -> ServiceSettings:
    return ServiceSettings.load(config_dir)


def test_existing_settings_win_over_legacy_environment(tmp_path, monkeypatch):
    config = tmp_path / "config"
    original = ServiceSettings(
        config_dir=config,
        output_dir=tmp_path / "books",
        metadata_dir=tmp_path / "metadata",
        work_dir=tmp_path / "work",
        detector="kumiko",
        inference_backend="ncnn-cpu",
        allow_software_vulkan=False,
        review_policy="warn",
        framing="legacy",
        session_hours=24,
        secure_cookies=True,
        log_level="DEBUG",
        metadata=MetadataConfig(enabled=False, mangarr_url="http://saved:3000"),
        cwa=CwaConfig(enabled=False, exchange_dir=tmp_path / "exchange"),
        libraries=[LibraryConfig("manga", tmp_path / "library", "rtl", "manual")],
    )
    original.save()

    monkeypatch.setenv("PANELFORGE_DETECTOR", "model")
    monkeypatch.setenv("PANELFORGE_INFERENCE_BACKEND", "ncnn-vulkan")
    monkeypatch.setenv("PANELFORGE_ALLOW_SOFTWARE_VULKAN", "true")
    monkeypatch.setenv("PANELFORGE_REVIEW_POLICY", "require")
    monkeypatch.setenv("PANELFORGE_FRAMING", "adaptive")
    monkeypatch.setenv("PANELFORGE_SESSION_HOURS", "1")
    monkeypatch.setenv("PANELFORGE_SECURE_COOKIES", "false")
    monkeypatch.setenv("PANELFORGE_OUTPUT", str(tmp_path / "legacy-output"))
    monkeypatch.setenv("PANELFORGE_METADATA_ENRICH", "true")
    monkeypatch.setenv("PANELFORGE_MANGARR_URL", "http://legacy:3000")
    monkeypatch.setenv("PANELFORGE_CWA_ENABLED", "true")
    monkeypatch.setenv("PANELFORGE_CWA_EXCHANGE_DIR", str(tmp_path / "legacy-exchange"))
    monkeypatch.setenv("PANELFORGE_AUTH_TOKEN", "runtime-token")
    monkeypatch.setenv("PANELFORGE_MANGARR_API_KEY", "runtime-key")

    loaded = _loaded(config)

    assert loaded.detector == "kumiko"
    assert loaded.inference_backend == "ncnn-cpu"
    assert loaded.allow_software_vulkan is False
    assert loaded.review_policy == "warn"
    assert loaded.framing == "legacy"
    assert loaded.session_hours == 24
    assert loaded.secure_cookies is True
    assert loaded.output_dir == tmp_path / "books"
    assert loaded.metadata.enabled is False
    assert loaded.metadata.mangarr_url == "http://saved:3000"
    assert loaded.cwa.enabled is False
    assert loaded.cwa.exchange_dir == tmp_path / "exchange"
    # Secrets remain runtime-injected and are never written to settings.json.
    assert loaded.auth_token == "runtime-token"
    assert loaded.metadata.mangarr_api_key == "runtime-key"
    data = json.loads((config / "settings.json").read_text())
    assert data["detector"] == "kumiko"
    assert data["auth_token"] == ""
    assert "mangarr_api_key" not in json.dumps(data)


def test_fresh_install_seeds_legacy_environment_then_becomes_authoritative(
    tmp_path, monkeypatch
):
    config = tmp_path / "config"
    library = tmp_path / "library"
    library.mkdir()
    monkeypatch.setenv("PANELFORGE_OUTPUT", str(tmp_path / "books"))
    monkeypatch.setenv("PANELFORGE_METADATA", str(tmp_path / "metadata"))
    monkeypatch.setenv("PANELFORGE_WORK", str(tmp_path / "work"))
    monkeypatch.setenv("PANELFORGE_INPUT_MANGA", str(library))
    monkeypatch.setenv("PANELFORGE_DETECTOR", "hybrid")
    monkeypatch.setenv("PANELFORGE_INFERENCE_BACKEND", "ncnn-vulkan")
    monkeypatch.setenv("PANELFORGE_ALLOW_SOFTWARE_VULKAN", "true")
    monkeypatch.setenv("PANELFORGE_REVIEW_POLICY", "warn")
    monkeypatch.setenv("PANELFORGE_SESSION_HOURS", "36")
    monkeypatch.setenv("PANELFORGE_SECURE_COOKIES", "true")
    monkeypatch.setenv("PANELFORGE_METADATA_ENRICH", "true")
    monkeypatch.setenv("PANELFORGE_MANGARR_URL", "http://mangarr:3000")
    monkeypatch.setenv("PANELFORGE_CWA_ENABLED", "true")
    monkeypatch.setenv("PANELFORGE_CWA_EXCHANGE_DIR", str(tmp_path / "exchange"))
    monkeypatch.setenv("PANELFORGE_MANGARR_API_KEY", "runtime-key")

    created = ServiceSettings.load(config)
    assert (config / "settings.json").is_file()
    assert created.detector == "hybrid"
    assert created.inference_backend == "ncnn-vulkan"
    assert created.allow_software_vulkan is True
    assert created.review_policy == "warn"
    assert created.session_hours == 36
    assert created.secure_cookies is True
    assert created.metadata.enabled is True
    assert created.metadata.mangarr_url == "http://mangarr:3000"
    assert created.cwa.enabled is True
    assert created.libraries[0].path == library
    assert created.metadata.mangarr_api_key == "runtime-key"
    assert "runtime-key" not in (config / "settings.json").read_text()

    # Later environment changes cannot silently override the saved values.
    monkeypatch.setenv("PANELFORGE_DETECTOR", "kumiko")
    monkeypatch.setenv("PANELFORGE_REVIEW_POLICY", "require")
    monkeypatch.setenv("PANELFORGE_CWA_ENABLED", "false")
    reloaded = ServiceSettings.load(config)
    assert reloaded.detector == "hybrid"
    assert reloaded.review_policy == "warn"
    assert reloaded.cwa.enabled is True


def test_api_and_webui_settings_persist_across_restart(env, monkeypatch):
    monkeypatch.setenv("PANELFORGE_AUTH_TOKEN", "secret")
    headers = _auth(env)
    with TestClient(create_app(env.settings, start_services=False)) as client:
        response = client.put("/api/settings", headers=headers, json={
            "detector": "hybrid",
            "inference_backend": "ncnn-vulkan",
            "allow_software_vulkan": True,
            "inference_fallback_cpu": False,
            "review_policy": "warn",
            "framing": "legacy",
            "session_hours": 36,
            "secure_cookies": True,
            "metadata": {
                "enabled": True,
                "mangarr_url": "http://mangarr:3000",
                "allow_anilist": False,
                "allow_mangaupdates": True,
                "auto_confirm_exact": True,
            },
            "libraries": [{
                "id": "manga",
                "path": str(env.library),
                "default_direction": "ltr",
                "automation": "new",
                "enabled": True,
            }],
        })
        assert response.status_code == 200, response.text

        form = {
            "_csrf": "",
            "detector": "multipass",
            "inference_backend": "onnx-cpu",
            "allow_software_vulkan": "on",
            "inference_fallback_cpu": "on",
            "review_policy": "require",
            "framing": "adaptive",
            "metadata_enabled": "on",
            "mangarr_url": "http://mangarr:3100",
            "allow_anilist": "on",
            "allow_mangaupdates": "on",
            "auto_confirm_exact": "on",
            "scan_interval_seconds": "120",
            "direction_manga": "rtl",
            "automation_manga": "manual",
        }
        response = client.post("/ui/settings", headers=headers, data=form,
                               follow_redirects=False)
        assert response.status_code == 303

    persisted = ServiceSettings.load(env.settings.config_dir)
    assert persisted.detector == "multipass"
    assert persisted.inference_backend == "onnx-cpu"
    assert persisted.allow_software_vulkan is True
    assert persisted.review_policy == "require"
    assert persisted.framing == "adaptive"
    assert persisted.scan_interval_seconds == 120
    assert persisted.metadata.enabled is True
    assert persisted.metadata.mangarr_url == "http://mangarr:3100"
    assert persisted.libraries[0].default_direction == "rtl"
    assert persisted.libraries[0].automation == "manual"

    # Recreate the application from disk: this models container recreation.
    with TestClient(create_app(persisted, start_services=False)) as client:
        response = client.get("/api/settings", headers=headers)
        assert response.status_code == 200, response.text
        current = response.json()
        assert current["detector"] == "multipass"
        assert current["inference_backend"] == "onnx-cpu"
        assert current["libraries"][0]["default_direction"] == "rtl"


def test_security_page_persists_session_policy(env):
    from panelforge.service.auth import AuthManager

    headers = _auth(env)
    AuthManager(env.settings).create_admin("admin", "a-very-long-password")
    with TestClient(create_app(env.settings, start_services=False)) as client:
        response = client.post(
            "/ui/settings/security",
            headers=headers,
            data={
                "enforce_strong_passwords": "on",
                "session_hours": "48",
                "secure_cookies": "on",
            },
            follow_redirects=False,
        )
        assert response.status_code == 303, response.text
        login = client.post(
            "/login",
            data={"username": "admin", "password": "a-very-long-password"},
            follow_redirects=False,
        )
        assert login.status_code == 303
        cookie = login.headers["set-cookie"]
        assert "; secure" in cookie.lower()
        assert f"Max-Age={48 * 3600}" in cookie
    persisted = ServiceSettings.load(env.settings.config_dir)
    assert persisted.session_hours == 48
    assert persisted.secure_cookies is True


def test_environment_seed_helper_is_not_used_for_saved_files(tmp_path, monkeypatch):
    config = tmp_path / "config"
    initial = ServiceSettings(
        config_dir=config,
        output_dir=tmp_path / "books",
        metadata_dir=tmp_path / "metadata",
        work_dir=tmp_path / "work",
        detector="multipass",
        libraries=[LibraryConfig("manga", tmp_path / "library")],
    )
    initial.save()
    calls = []
    monkeypatch.setattr(settings_module, "_apply_environment_seed", lambda s: calls.append(s))
    loaded = ServiceSettings.load(config)
    assert loaded.detector == "multipass"
    assert calls == []
