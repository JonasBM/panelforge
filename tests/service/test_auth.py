from __future__ import annotations

import base64
import re

from fastapi.testclient import TestClient

from panelforge.service.api import create_app
from panelforge.service.auth import AuthManager


def _app(env):
    env.settings.auth_token = ""
    env.settings.save()
    return TestClient(create_app(env.settings, start_services=False))


def _csrf(html: str) -> str:
    match = re.search(r'name="_csrf" value="([^"]+)"', html)
    if not match:
        match = re.search(r"_csrf=([A-Za-z0-9_-]+)", html)
    assert match, "CSRF token not found"
    return match.group(1)


def test_first_run_setup_login_csrf_and_password_change(env):
    with _app(env) as client:
        token_file = env.settings.config_dir / "setup-token"
        assert token_file.is_file()
        assert (token_file.stat().st_mode & 0o777) == 0o600
        setup = client.get("/setup")
        assert setup.status_code == 200
        assert "Create administrator" in setup.text
        assert 'name="enforce_strong_passwords"' in setup.text
        assert 'name="enforce_strong_passwords" checked' in setup.text

        denied = client.post(
            "/setup",
            data={"setup_token": "wrong", "username": "admin",
                  "password": "correct horse battery", "confirm": "correct horse battery"},
        )
        assert denied.status_code == 200
        assert "Invalid setup token" in denied.text
        assert not (env.settings.config_dir / "auth.json").exists()

        token = token_file.read_text().strip()
        created = client.post(
            "/setup",
            data={"setup_token": token, "username": "admin",
                  "password": "correct horse battery", "confirm": "correct horse battery"},
            follow_redirects=False,
        )
        assert created.status_code == 303
        assert not token_file.exists()
        auth_file = env.settings.config_dir / "auth.json"
        payload = auth_file.read_text()
        assert "$argon2id$" in payload
        assert "correct horse battery" not in payload
        settings_api = client.get("/api/settings").json()
        assert "password_hash" not in settings_api
        assert settings_api["auth_token"] in {"", "***"}

        home = client.get("/")
        assert home.status_code == 200
        assert client.get("/api/books").status_code == 200
        csrf = _csrf(home.text)
        assert client.post("/api/scan").status_code == 403
        assert client.post("/api/scan", headers={"X-CSRF-Token": csrf}).status_code == 200

        account = client.get("/account/password")
        assert account.status_code == 200
        csrf = _csrf(account.text)
        changed = client.post(
            f"/account/password?_csrf={csrf}",
            data={"current": "correct horse battery", "new": "a newer long password",
                  "confirm": "a newer long password"},
        )
        assert changed.status_code == 200
        assert "Password changed" in changed.text

        csrf = _csrf(client.get("/account/password").text)
        logged_out = client.post(f"/logout?_csrf={csrf}", follow_redirects=False)
        assert logged_out.status_code == 303
        assert client.get("/api/books").status_code == 401
        assert client.get("/login").status_code == 200
        login = client.post(
            "/login",
            data={"username": "admin", "password": "a newer long password"},
            follow_redirects=False,
        )
        assert login.status_code == 303
        cookie = login.headers.get("set-cookie", "")
        assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()
        assert client.get("/api/books").status_code == 200


def test_legacy_token_remains_supported(env):
    env.settings.auth_token = "legacy-secret"
    env.settings.save()
    assert "legacy-secret" not in (env.settings.config_dir / "settings.json").read_text()
    with TestClient(create_app(env.settings, start_services=False)) as client:
        assert not (env.settings.config_dir / "setup-token").exists()
        assert client.get("/api/books").status_code == 401
        auth = {"Authorization": "Basic " + base64.b64encode(b"u:legacy-secret").decode()}
        assert client.get("/api/books", headers=auth).status_code == 200
        assert client.post("/api/scan", headers=auth).status_code == 200


def test_password_reset_updates_hash(env):
    env.settings.auth_token = ""
    env.settings.save()
    auth = AuthManager(env.settings)
    auth.ensure_files()
    auth.create_admin("admin", "initial long password")
    before = (env.settings.config_dir / "auth.json").read_text()
    auth.reset_password("reset long password")
    after = (env.settings.config_dir / "auth.json").read_text()
    assert before != after
    assert "$argon2id$" in after
    assert auth.verify_password("admin", "reset long password")
    assert not auth.verify_password("admin", "initial long password")


def test_password_policy_can_be_disabled_at_setup_and_changed_in_security(env):
    with _app(env) as client:
        token = (env.settings.config_dir / "setup-token").read_text().strip()
        created = client.post(
            "/setup",
            data={
                "setup_token": token, "username": "admin",
                "password": "short", "confirm": "short",
                "enforce_strong_passwords_present": "1",
            },
            follow_redirects=False,
        )
        assert created.status_code == 303
        auth = AuthManager(env.settings)
        assert auth.enforce_strong_passwords is False
        assert auth.verify_password("admin", "short")
        data = client.get("/api/auth/status").json()
        assert data["enforce_strong_passwords"] is False

        security = client.get("/settings/security")
        assert security.status_code == 200
        csrf = _csrf(security.text)
        saved = client.post(
            "/ui/settings/security",
            data={"enforce_strong_passwords": "on", "_csrf": csrf},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert AuthManager(env.settings).enforce_strong_passwords is True

        account = client.get("/account/password")
        csrf = _csrf(account.text)
        short = client.post(
            "/account/password",
            data={"current": "short", "new": "tiny", "confirm": "tiny", "_csrf": csrf},
        )
        assert "at least 12 characters" in short.text


def test_password_policy_applies_to_local_reset(env):
    env.settings.auth_token = ""
    env.settings.save()
    auth = AuthManager(env.settings)
    auth.ensure_files()
    auth.create_admin("admin", "short", enforce_strong_passwords=False)
    auth.reset_password("tiny")
    assert auth.verify_password("admin", "tiny")
    auth.set_password_policy(True)
    try:
        auth.reset_password("still tiny")
    except Exception as exc:
        assert "at least 12 characters" in str(exc)
    else:
        raise AssertionError("weak reset password was accepted")
    auth.reset_password("this is a long password")
    assert auth.verify_password("admin", "this is a long password")
