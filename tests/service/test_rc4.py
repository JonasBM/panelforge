from __future__ import annotations

import base64
import io
import json
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from panelforge.service.api import _book_public, create_app
from panelforge.service.db import SCHEMA_V1, SCHEMA_V2, Database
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


def test_worker_writes_opf_cover_and_comicinfo_sidecars(env):
    from defusedxml import ElementTree as SafeET

    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    output = env.settings.output_dir / book["output_relpath"]
    stem = output.stem
    assert (meta / "metadata.json").is_file()
    assert (meta / "ComicInfo.xml").is_file()
    assert (output.with_suffix(".opf")).is_file()
    cover = output.with_name(stem + ".cover.png")
    assert cover.is_file()
    root = SafeET.fromstring(output.with_suffix(".opf").read_bytes())
    assert root.tag.endswith("package")
    assert cover.read_bytes() == zipfile.ZipFile(env.library / book["relative_path"]).read("p001.png")
    assert book["output_sha256"]


def test_volume_only_source_scan_keeps_volume_and_no_author(env):
    from panelforge.service.scanner import scan_once
    image = io.BytesIO()
    Image.new("RGB", (100, 150), "white").save(image, "PNG")
    target = env.library / "Fullmetal Alchemist - Vol. 06.cbz"
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("p001.png", image.getvalue())
    scan_once(env.settings, env.db)
    book = env.db.find_book(env.settings.libraries[0].id, target.name)
    assert book is not None
    assert book["series"] == "Fullmetal Alchemist"
    assert book["volume"] == "06"
    assert book["chapter"] in {None, ""}
    metadata = env.db.get_book_metadata(book["id"])
    assert metadata is not None
    assert metadata["fields"]["authors"]["value"] == []
    assert metadata["fields"]["volume"]["value"] == "06"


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
    assert "metadata/metadata.json" in names
    assert "metadata/ComicInfo.xml" in names
    assert any(name.startswith("sidecars/") for name in names)
    assert any(name.startswith("previews/preview-") for name in names)
    assert any(name.startswith("kfx/") and name.endswith(".kfx") for name in names)
    assert not any(name.lower().endswith((".cbz", ".zip")) for name in names)


def test_metadata_api_and_provider_settings(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    client = _client(env)
    headers = _auth("secret")
    metadata = client.get(f"/api/books/{book['id']}/metadata", headers=headers)
    assert metadata.status_code == 200
    payload = metadata.json()
    assert payload["fields"]["title"]["value"]
    assert payload["artifacts"]["opf"] is True
    assert payload["artifacts"]["cover"] is True

    settings = client.get("/api/settings", headers=headers).json()
    settings["metadata"] = {
        "enabled": True,
        "mangarr_url": "http://mangarr:3000",
        "allow_anilist": True,
        "allow_mangaupdates": False,
        "auto_confirm_exact": True,
        "cache_ttl_hours": 168,
        "series_list_ttl_minutes": 60,
        "request_timeout_seconds": 10,
    }
    updated = client.put("/api/settings", headers=headers, json=settings)
    assert updated.status_code == 200
    reflected = updated.json()["settings"]["metadata"]
    assert reflected["enabled"] is True
    assert reflected["mangarr_url"] == "http://mangarr:3000"
    assert "mangarr_api_key" not in reflected


def test_reconcile_restores_missing_opf_and_cover(env):
    from panelforge.service.publication import reconcile_publications

    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    output = env.settings.output_dir / book["output_relpath"]
    opf = output.with_suffix(".opf")
    cover = output.with_name(output.stem + ".cover.png")
    opf.unlink(); cover.unlink()
    messages = reconcile_publications(env.settings, env.db)
    assert opf.is_file() and cover.is_file()
    assert not any("sidecar missing" in message for message in messages)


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


def test_rc4_v2_database_migrates_to_v5_without_losing_state(tmp_path):
    path = tmp_path / "rc4.db"
    db = Database(path)
    conn = db.connect()
    try:
        conn.executescript(SCHEMA_V1)
        conn.executescript(SCHEMA_V2)
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES(1, 'rc4'), (2, 'rc4')"
        )
        conn.execute(
            "INSERT INTO libraries(id, path, default_direction, automation, enabled, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            ("lib", str(tmp_path / "manga"), "rtl", "manual", 1, "rc4", "rc4"),
        )
        conn.execute(
            "INSERT INTO books(library_id, relative_path, source_size, source_mtime_ns, "
            "source_sha256, series, volume, chapter, title, direction, page_count, "
            "job_state, review_reasons, discovered_at, last_seen_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("lib", "Series/Series - Vol. 06.cbz", 10, 20, "a" * 64,
             "Series", "06", "", "Old title", "rtl", 1, "completed",
             '["old reason"]', "rc4", "rc4", "rc4"),
        )
        conn.execute(
            "INSERT INTO book_settings(book_id, review_policy) VALUES(1, 'warn')"
        )
        conn.execute(
            "INSERT INTO series_settings(library_id, series, review_policy, updated_at) "
            "VALUES('lib', 'Series', 'full-page', 'rc4')"
        )
    finally:
        conn.close()

    assert db.migrate() == 5
    book = db.get_book(1)
    assert book is not None
    assert book["series"] == "Series"
    assert book["volume"] == "06"
    assert book["job_state"] == "completed"
    assert json.loads(book["review_reasons"]) == ["old reason"]
    assert db.get_book_review_policy(1) == "warn"
    assert db.get_series_setting("lib", "Series")["review_policy"] == "full-page"
    assert db.get_book_metadata(1) is None
    assert db.cwa_counts()["total"] == 0
    assert db.list_logical_books() == []

    db.upsert_book_metadata(1, {
        "fields": {
            "title": {"value": "New title"},
            "series": {"value": "Series"},
            "volume": {"value": "06"},
            "chapter": {"value": ""},
            "authors": {"value": []},
            "publisher": {"value": ""},
            "language": {"value": "en"},
            "description": {"value": ""},
            "year": {"value": None},
            "genres": {"value": []},
            "tags": {"value": []},
        },
        "display_title": "New title",
        "volume_sort": 6.0,
        "chapter_sort": None,
        "chapter_kind": "none",
        "cover": {"page_index": 0, "source": "page-1"},
        "comicinfo": {"present": False, "sha256": None},
        "external_ids": {},
        "match": {"method": "none", "confidence": None, "confirmed": False},
        "metadata_source": "rc5",
    })
    assert db.get_book_metadata(1)["fields"]["title"]["value"] == "New title"


def test_rc4_v1_manifest_remains_usable_for_cached_detection(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    manifest_path = meta / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["version"] = 1
    for key in ("opf_relpath", "opf_sha256", "cover_relpath", "cover_sha256",
                "metadata_json_relpath", "metadata_json_sha256",
                "sidecar_metadata_relpaths", "metadata_source", "external_ids"):
        manifest.pop(key, None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    cached, _report, _warnings, detector = _cached_panels(
        env.settings, env.db, book, book["source_sha256"], force=False
    )
    assert cached is not None
    assert detector
    assert sum(len(page.panels) for page in cached.pages) > 0
