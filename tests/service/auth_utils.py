from __future__ import annotations

import re

from panelforge.service.auth import AuthManager

TEST_ADMIN = "admin"
TEST_PASSWORD = "correct horse battery"


def login(
    client,
    settings,
    *,
    username: str = TEST_ADMIN,
    password: str = TEST_PASSWORD,
):
    """Create the administrator when needed and log a TestClient in.

    The client keeps the session cookie. A CSRF header is installed for
    subsequent writes; tests that exercise CSRF explicitly should clear it.
    """
    auth = AuthManager(settings)
    auth.ensure_files()
    if not auth.admin_exists:
        auth.create_admin(username, password)
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    status = client.get("/api/auth/status").json()
    assert status["authenticated"], status
    home = client.get("/")
    match = re.search(r'name="_csrf" value="([^"]+)"', home.text)
    if match:
        client.headers["X-CSRF-Token"] = match.group(1)
    return client
