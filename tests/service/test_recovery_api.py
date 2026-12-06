from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from panelforge.service.api import create_app
from panelforge.service.db import Database
from panelforge.service.overrides import write_default_overrides
from panelforge.service.publication import reconcile_publications
from panelforge.service.worker import process_next
from tests.service.auth_utils import login


def _process(env, action="convert"):
    book = env.book()
    env.db.enqueue(book["id"], action=action)
    return process_next(env.settings, env.db, "test")


def test_queue_recovery_after_interruption(env):
    book = env.book()
    job_id, _ = env.db.enqueue(book["id"])
    claimed = env.db.claim_next("test")
    assert claimed and claimed["state"] == "detecting"
    assert env.db.recover_interrupted() == [job_id]
    assert env.db.get_job(job_id)["state"] == "queued"
    assert process_next(env.settings, env.db, "test")["state"] in {
        "completed", "completed_with_warnings"
    }


def test_cancel_queued(env):
    book = env.book()
    job_id, _ = env.db.enqueue(book["id"])
    assert env.db.cancel_job(job_id) == "cancelled"
    assert env.db.get_job(job_id)["state"] == "cancelled"
    assert env.db.get_book(book["id"])["job_state"] == "cancelled"


def test_retry_failed_job(env):
    book = env.book()
    job_id, _ = env.db.enqueue(book["id"])
    env.db.claim_next("test")
    assert env.db.fail_job(job_id, "boom", retryable=False) == "failed"
    assert env.db.retry_job(job_id) == job_id
    assert env.db.get_job(job_id)["state"] == "queued"


def test_manual_override_survives_reexport(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    write_default_overrides(
        meta / "overrides.json", book["source_sha256"],
        [{"index": 0, "mode": "full-page"}],
    )
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    panels = json.loads((meta / "panels.json").read_text())
    assert panels["pages"][0]["panels"] == []
    assert (meta / "overrides.json").is_file()


def test_reuse_without_detection(env, monkeypatch):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    from panelforge.service import worker

    def fail(*_args, **_kwargs):
        raise AssertionError("detection should not run")

    monkeypatch.setattr(worker.KumikoDetector, "detect", fail)
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}


def test_settings_and_book_pages_render_framing_status(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.book()
    client = _client(env, "secret")
    headers = _basic("secret")
    settings_page = client.get("/settings", headers=headers)
    assert settings_page.status_code == 200
    assert "Guided View framing" in settings_page.text
    assert "CWA integration" in settings_page.text
    book_page = client.get(f"/books/{book['id']}?tab=metadata", headers=headers)
    assert book_page.status_code == 200
    assert "Guided View framing" in book_page.text
    assert "adaptive" in book_page.text


def test_bulk_reexport_requires_confirmation_and_uses_cached_detection(
    env, monkeypatch
):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.book()
    client = _client(env, "secret")
    headers = _basic("secret")
    assert client.post("/api/books/reexport", headers=headers).status_code == 400

    env.settings.framing = "legacy"
    env.settings.save()
    status = client.get(f"/api/books/{book['id']}", headers=headers).json()
    assert status["framing"]["policy"] == "adaptive"
    assert status["framing"]["outdated"] is True

    response = client.post(
        "/api/books/reexport", headers=headers, json={"confirm": True}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["candidates"] == 1
    assert payload["queued"] == 1
    assert payload["forced_redetection"] is False

    from panelforge.service import worker

    def fail(*_args, **_kwargs):
        raise AssertionError("bulk re-export must reuse cached detection")

    monkeypatch.setattr(worker, "_detect", fail)
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    refreshed = client.get(f"/api/books/{book['id']}", headers=headers).json()
    assert refreshed["framing"]["policy"] == "legacy"
    assert refreshed["framing"]["outdated"] is False


def test_framing_change_reuses_cached_detection(env, monkeypatch):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]

    env.settings.framing = "legacy"
    env.settings.save()
    from panelforge.service import worker

    def fail(*_args, **_kwargs):
        raise AssertionError("framing change must not rerun detection")

    monkeypatch.setattr(worker, "_detect", fail)
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}

    panels = json.loads((meta / "panels.json").read_text())
    report = json.loads((meta / "report.json").read_text())
    first = next(
        panel
        for page in panels["pages"]
        for panel in page["panels"]
        if not panel.get("manual_override")
    )
    assert report["framing"]["policy"] == "legacy"
    assert report["framing"]["window_margin"] == pytest.approx(0.03)
    assert first["viewport"] is not None
    assert first["window"]["w"] <= 0.94 + 1e-6
    assert first["window"]["w"] < 1.0


def test_publication_reconcile_finalizes_staging(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    staging = meta / ".staging-test-1"
    shutil.copytree(meta, staging)
    manifest = json.loads((staging / "manifest.json").read_text())
    manifest["status"] = "staging"
    (staging / "manifest.json").write_text(json.dumps(manifest))
    messages = reconcile_publications(env.settings, env.db)
    assert any("finalized" in m for m in messages)
    assert not staging.exists()
    assert json.loads((meta / "manifest.json").read_text())["status"] == "complete"


def test_missing_output_is_flagged(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    (env.settings.output_dir / book["output_relpath"]).unlink()
    reconcile_publications(env.settings, env.db)
    book = env.db.get_book(book["id"])
    assert book["job_state"] == "needs_review"
    assert "output file missing" in book["review_reasons"]


def test_backup_and_reopen(env, tmp_path):
    env.db.enqueue(env.book()["id"])
    destination = tmp_path / "backup.db"
    env.db.backup(destination)
    conn = Database(destination)
    assert conn.migrate() == 6
    assert conn.overview_counts()["books"] == 1


def _client(env, authenticated=""):
    app = create_app(env.settings, start_services=False)
    client = TestClient(app)
    if authenticated:
        login(client, env.settings)
    return client


def _basic(_token=""):
    return {}


def test_api_reads_and_write_auth(env):
    with _client(env) as c:
        assert c.get("/health").status_code == 200
        assert c.get("/").status_code == 200
        # No administrator and no legacy token: API reads are unauthenticated
        # and writes require first-run setup.
        assert c.get("/api/books").status_code == 401
        assert c.post(f"/api/books/{env.book()['id']}/convert").status_code == 403
    with _client(env, "secret") as c:
        assert c.get("/api/books").status_code == 200
        assert c.get("/api/books", headers=_basic("secret")).status_code == 200
        r = c.post(f"/api/books/{env.book()['id']}/convert", headers=_basic("secret"))
        # A standalone chapter without a ready publication is rejected by the
        # single conversion authority rather than queued directly.
        assert r.status_code == 400
        assert "not ready" in r.json()["detail"]


def test_api_download_and_path_safety(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    with _client(env, "secret") as c:
        r = c.get(f"/api/books/{book['id']}/download", headers=_basic("secret"))
        assert r.status_code == 200 and len(r.content) > 1000
        assert r.headers["x-content-sha256"] == book["output_sha256"]
        assert c.get(f"/api/books/{book['id']}/previews/1",
                     headers=_basic("secret")).status_code == 200
        assert c.get(f"/api/books/{book['id']}/previews/9999",
                     headers=_basic("secret")).status_code == 404
        # Query path traversal is impossible: page is an integer and files are
        # resolved from the DB metadata dir.
        r = c.get(f"/api/books/{book['id']}/previews/..%2F..%2Fetc%2Fpasswd",
                  headers=_basic("secret"))
        assert r.status_code in {404, 422}


def test_api_zip_download(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    with _client(env, "secret") as c:
        r = c.get(f"/api/download/zip?ids={book['id']}", headers=_basic("secret"))
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/zip"
        assert len(r.content) > 1000


def test_api_settings_auto_confirmation(env):
    with _client(env, "secret") as c:
        payload = {
            "automation_enabled": True,
            "libraries": [
                {**lib.to_dict(), "automation": "auto"}
                for lib in env.settings.libraries
            ],
        }
        r = c.put("/api/settings", headers=_basic("secret"), json=payload)
        assert r.status_code == 400
        payload["confirm_full_library"] = True
        r = c.put("/api/settings", headers=_basic("secret"), json=payload)
        assert r.status_code == 200
        assert r.json()["settings"]["automation_enabled"] is True


def test_reindex_restores_output_after_database_loss(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    output_rel = env.db.get_book(env.book()["id"])["output_relpath"]
    env.db.path.unlink()
    # WAL/SHM companions are irrelevant after the main database is replaced.
    for suffix in ("-wal", "-shm"):
        Path(str(env.db.path) + suffix).unlink(missing_ok=True)
    db = Database(env.db.path)
    db.migrate()
    from panelforge.service.reindex import reindex

    result = reindex(env.settings, db)
    assert result["recovered"] == 1
    books = db.list_books()
    assert len(books) == 1
    assert books[0]["output_relpath"] == output_rel
    assert books[0]["job_state"] in {"completed", "completed_with_warnings"}
