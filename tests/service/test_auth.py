from __future__ import annotations

import base64
import json
import re
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from panelforge import cli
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
        # No setup token exists any more.
        assert not (env.settings.config_dir / "setup-token").exists()

        root = client.get("/", follow_redirects=False)
        assert root.status_code == 303
        assert root.headers["location"] == "/setup"

        setup = client.get("/setup")
        assert setup.status_code == 200
        assert "Create administrator" in setup.text
        assert 'name="setup_token"' not in setup.text
        assert 'name="username"' in setup.text
        assert 'name="password"' in setup.text
        assert 'name="confirm"' in setup.text
        assert 'name="enforce_strong_passwords" checked' in setup.text

        denied = client.post(
            "/setup",
            data={"username": "admin", "password": "correct horse battery",
                  "confirm": "different password"},
        )
        assert denied.status_code == 200
        assert "Passwords do not match" in denied.text
        assert not (env.settings.config_dir / "auth.json").exists()

        created = client.post(
            "/setup",
            data={"username": "admin", "password": "correct horse battery",
                  "confirm": "correct horse battery"},
            follow_redirects=False,
        )
        assert created.status_code == 303
        assert not (env.settings.config_dir / "setup-token").exists()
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
        assert "signed out" in changed.text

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

        # Setup is disabled after the administrator exists.
        disabled = client.get("/setup", follow_redirects=False)
        assert disabled.status_code == 303
        assert disabled.headers["location"] == "/login"
        again = client.post(
            "/setup",
            data={"username": "other", "password": "another long password",
                  "confirm": "another long password"},
            follow_redirects=False,
        )
        assert again.status_code == 303
        assert AuthManager(env.settings).username == "admin"
        assert AuthManager(env.settings).verify_password(
            "admin", "a newer long password"
        )


def test_concurrent_account_creation_has_exactly_one_winner(env):
    config = env.settings.config_dir
    AuthManager(env.settings).ensure_files()

    def attempt(index: int) -> str:
        try:
            AuthManager(env.settings).create_admin(
                f"admin{index}", "a sufficiently long password"
            )
        except Exception as exc:
            return f"error:{exc}"
        return "created"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(8)))

    assert results.count("created") == 1, results
    assert sum(result.startswith("error:administrator already exists")
               for result in results) == 7
    record = json.loads((config / "auth.json").read_text())
    assert record["username"].startswith("admin")
    assert "$argon2id$" in record["password_hash"]
    assert AuthManager(env.settings).admin_exists


def test_existing_installation_preserves_admin_and_removes_setup_token(env):
    auth = AuthManager(env.settings)
    auth.ensure_files()
    auth.create_admin("admin", "existing long password")
    # Simulate an RC8 auth.json and an obsolete setup-token file.
    record = json.loads((env.settings.config_dir / "auth.json").read_text())
    record.pop("session_epoch", None)
    (env.settings.config_dir / "auth.json").write_text(json.dumps(record, indent=2))
    token = env.settings.config_dir / "setup-token"
    token.write_text("obsolete-token\n")
    token.chmod(0o600)

    with _app(env) as client:
        assert not token.exists()
        status = client.get("/api/auth/status").json()
        assert status["admin_exists"] is True
        assert status["setup_required"] is False
        assert client.get("/setup", follow_redirects=False).status_code == 303
        login = client.post(
            "/login",
            data={"username": "admin", "password": "existing long password"},
            follow_redirects=False,
        )
        assert login.status_code == 303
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
        assert client.get("/setup", follow_redirects=False).status_code == 303


def test_cli_password_reset_invalidates_existing_sessions(env, monkeypatch):
    env.settings.auth_token = ""
    env.settings.save()
    with _app(env) as client:
        client.post(
            "/setup",
            data={"username": "admin", "password": "initial long password",
                  "confirm": "initial long password"},
        )
        assert client.get("/api/books").status_code == 200
        settings_before = (env.settings.config_dir / "settings.json").read_text()

        answers = iter(["reset long password", "reset long password"])
        monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
        result = cli.main([
            "reset-password", "--config-dir", str(env.settings.config_dir),
        ])
        assert result == 0

        # The running service reads auth.json per request, so the old signed
        # session is rejected without recreating the container.
        assert client.get("/api/books").status_code == 401
        assert client.get("/login", follow_redirects=False).status_code == 200
        login = client.post(
            "/login",
            data={"username": "admin", "password": "reset long password"},
            follow_redirects=False,
        )
        assert login.status_code == 303
        assert client.get("/api/books").status_code == 200

    assert (env.settings.config_dir / "settings.json").read_text() == settings_before
    auth = AuthManager(env.settings)
    assert auth.verify_password("admin", "reset long password")
    assert not auth.verify_password("admin", "initial long password")


def test_password_change_signs_out_other_sessions(env):
    env.settings.auth_token = ""
    env.settings.save()
    with _app(env) as first, _app(env) as second:
        created = first.post(
            "/setup",
            data={"username": "admin", "password": "correct horse battery",
                  "confirm": "correct horse battery"},
            follow_redirects=False,
        )
        assert created.status_code == 303
        login = second.post(
            "/login",
            data={"username": "admin", "password": "correct horse battery"},
            follow_redirects=False,
        )
        assert login.status_code == 303
        assert first.get("/api/books").status_code == 200
        assert second.get("/api/books").status_code == 200

        account = first.get("/account/password")
        csrf = _csrf(account.text)
        changed = first.post(
            f"/account/password?_csrf={csrf}",
            data={"current": "correct horse battery", "new": "another long password",
                  "confirm": "another long password"},
        )
        assert changed.status_code == 200
        assert first.get("/api/books").status_code == 200
        assert second.get("/api/books").status_code == 401


def test_password_policy_can_be_disabled_at_setup_and_changed_in_security(env):
    with _app(env) as client:
        created = client.post(
            "/setup",
            data={
                "username": "admin",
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
