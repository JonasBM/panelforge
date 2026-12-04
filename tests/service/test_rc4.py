from __future__ import annotations

import base64
import io
import json
import zipfile

from fastapi.testclient import TestClient

from panelforge.service.api import _book_public, create_app
from panelforge.service.scanner import scan_once
from panelforge.service.worker import _cached_panels, process_next
from tests.service.conftest import make_cbz


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"u:{token}".encode()).decode()}


def _client(env) -> TestClient:
    env.settings.auth_token = "secret"
    env.settings.review_policy = "warn"
    env.settings.save()
    return TestClient(create_app(env.settings, start_services=False))


def _process(env):
    book = env.book()
    env.db.enqueue(book["id"], action="convert")
    return process_next(env.settings, env.db, "test")


def test_per_book_and_series_review_policy(env):
    book = env.book()
    assert env.db.effective_review_policy(book, "require") == "require"
    env.db.set_series_review_policy(book["library_id"], book["series"], "full-page")
    assert env.db.effective_review_policy(book, "require") == "full-page"
    env.db.set_book_review_policy(book["id"], "warn")
    assert env.db.effective_review_policy(book, "require") == "warn"
    env.db.set_book_review_policy(book["id"], None)
    assert env.db.effective_review_policy(book, "require") == "full-page"


def test_series_alias_updates_existing_books_and_resolves(env):
    book = env.book()
    alias = book["series"]
    env.db.set_series_alias(book["library_id"], alias, "Canonical Series")
    assert env.db.resolve_series_alias(book["library_id"], alias) == "Canonical Series"
    updated = env.db.get_book(book["id"])
    assert updated["series"] == "Canonical Series"
    aliases = env.db.list_series_aliases(book["library_id"])
    assert any(row["alias"] == alias and row["canonical"] == "Canonical Series"
               for row in aliases)
    env.db.set_series_alias(book["library_id"], alias, None)
    assert env.db.resolve_series_alias(book["library_id"], alias) == alias


def test_series_alias_is_used_for_new_scans(env):
    existing = env.book()
    env.db.set_series_alias(existing["library_id"], existing["series"], "Canonical Series")
    make_cbz(env.library / "Test Series - Ch. 002.cbz", marker=1)
    scan_once(env.settings, env.db)
    new = env.db.find_book(existing["library_id"], "Test Series - Ch. 002.cbz")
    assert new is not None
    assert new["series"] == "Canonical Series"


def test_review_policy_and_alias_api(env):
    book = env.book()
    client = _client(env)
    headers = _auth("secret")
    r = client.put(
        f"/api/books/{book['id']}/review-policy",
        headers=headers, json={"policy": "warn"},
    )
    assert r.status_code == 200 and r.json()["effective"] == "warn"
    r = client.put(
        "/api/series/review-policy",
        headers=headers,
        json={"library_id": book["library_id"], "series": book["series"],
              "policy": "full-page"},
    )
    assert r.status_code == 200
    r = client.put(
        "/api/series/alias",
        headers=headers,
        json={"library_id": book["library_id"], "alias": "Alias",
              "canonical": "Canonical Series"},
    )
    assert r.status_code == 200
    assert env.db.resolve_series_alias(book["library_id"], "Alias") == "Canonical Series"


def test_series_page_and_book_policy_forms_render(env):
    book = env.book()
    client = _client(env)
    headers = _auth("secret")
    series = client.get("/settings/series", headers=headers)
    assert series.status_code == 200
    assert "Series policies and aliases" in series.text
    page = client.get(f"/books/{book['id']}", headers=headers)
    assert page.status_code == 200
    assert "Review policy" in page.text


def test_old_detector_and_exporter_identities_are_outdated(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    manifest_path = meta / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["detector_version"] = "multipass:panelforge-multipass-v2:old"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    cached, _report, _warnings, _detector = _cached_panels(
        env.settings, env.db, book, book["source_sha256"], force=False
    )
    assert cached is None

    old = dict(book)
    old["exporter_version"] = "panelforge-kfx-v2-cover"
    assert _book_public(old, env.settings)["exporter_outdated"] is True


def test_audit_archive_contains_metadata_previews_and_kfx(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    client = _client(env)
    response = client.get(f"/api/books/{book['id']}/audit", headers=_auth("secret"))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = set(zf.namelist())
    assert "README.txt" in names
    assert "metadata/panels.json" in names
    assert "metadata/report.json" in names
    assert any(name.startswith("previews/preview-") for name in names)
    assert any(name.startswith("kfx/") and name.endswith(".kfx") for name in names)
    assert not any(name.lower().endswith((".cbz", ".zip")) for name in names)


def test_gallery_filters_pages_by_severity(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    client = _client(env)
    all_pages = client.get(f"/books/{book['id']}/gallery", headers=_auth("secret"))
    assert all_pages.status_code == 200
    assert "Page 1" in all_pages.text
    empty = client.get(
        f"/books/{book['id']}/gallery?severity=review&reason=not-a-real-reason",
        headers=_auth("secret"),
    )
    assert empty.status_code == 200
    assert "No pages match this filter" in empty.text
