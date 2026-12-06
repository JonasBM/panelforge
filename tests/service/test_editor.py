from __future__ import annotations

import json

from fastapi.testclient import TestClient

from panelforge.models import PanelSet
from panelforge.service.api import create_app
from panelforge.service.worker import process_next
from panelforge.validation import validate_kfx
from tests.service.auth_utils import login


def _auth(_token: str = "") -> dict[str, str]:
    return {}


def _client(env) -> TestClient:
    env.settings.review_policy = "warn"
    env.settings.save()
    client = TestClient(create_app(env.settings, start_services=False))
    login(client, env.settings)
    return client


def _process(env):
    book = env.book()
    env.db.enqueue(book["id"], action="convert")
    return process_next(env.settings, env.db, "test")


def test_editor_load_image_and_save_override(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    client = _client(env)
    book = env.book()
    from panelforge.exporters.kfx import KFX_EXPORTER_VERSION

    stored = env.db.get_book(book["id"])
    assert stored["exporter_version"] == KFX_EXPORTER_VERSION
    public = client.get(f"/api/books/{book['id']}", headers=_auth("secret")).json()
    assert public["exporter_outdated"] is False
    resp = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["book"]["direction"] in {"ltr", "rtl"}
    assert data["page"]["index"] == 1
    assert data["candidates"][0]["id"] == "automatic"

    image = client.get(data["image_url"], headers=_auth("secret"))
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/")

    panel = {
        "source": {"x": 0.05, "y": 0.05, "w": 0.4, "h": 0.35},
        "viewport": {"x": 0.02, "y": 0.02, "w": 0.46, "h": 0.41},
    }
    save = client.post(
        f"/api/books/{book['id']}/editor/page/1",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"panels": [panel], "revision": data["overrides_revision"]},
    )
    assert save.status_code == 200
    assert save.json()["revision"] == 1

    reloaded = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    assert reloaded["page"]["panels"][0]["source"] == panel["source"]
    assert reloaded["page"]["panels"][0]["viewport"] == panel["viewport"]

    stale = client.post(
        f"/api/books/{book['id']}/editor/page/1",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"panels": [panel], "revision": data["overrides_revision"]},
    )
    assert stale.status_code == 409


def test_override_reexport_matches_kfx_and_survives_restart(env, monkeypatch):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    client = _client(env)
    book = env.book()
    data = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    panel = {
        "source": {"x": 0.10, "y": 0.10, "w": 0.30, "h": 0.30},
        "viewport": {"x": 0.08, "y": 0.08, "w": 0.34, "h": 0.34},
    }
    assert client.post(
        f"/api/books/{book['id']}/editor/page/1",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"panels": [panel], "revision": data["overrides_revision"], "approved": True},
    ).status_code == 200

    # A restart recreates the app but the correction is still there.
    client2 = TestClient(create_app(env.settings, start_services=False))
    login(client2, env.settings)
    restarted = client2.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    assert restarted["page"]["approved"] is True
    assert restarted["page"]["panels"][0]["source"] == panel["source"]

    # Re-export uses the cached detection and the saved correction; detection
    # must not run again.
    from panelforge.service import worker

    def fail(*_args, **_kwargs):
        raise AssertionError("detection must not run for a corrected cached book")

    monkeypatch.setattr(worker.KumikoDetector, "detect", fail)
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}

    book = env.db.get_book(book["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    output = env.settings.output_dir / book["output_relpath"]
    expected = PanelSet.load(meta / "panels.json")
    report = validate_kfx(output, expected)
    assert report.ok, report.errors
    assert expected.pages[0].panels[0].source.to_dict() == panel["source"]


def test_reset_page_and_approve_book(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    client = _client(env)
    book = env.book()
    data = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    panel = {"source": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2},
             "viewport": {"x": 0.08, "y": 0.08, "w": 0.24, "h": 0.24}}
    saved = client.post(
        f"/api/books/{book['id']}/editor/page/1",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"panels": [panel], "revision": data["overrides_revision"]},
    ).json()
    approved = client.post(
        f"/api/books/{book['id']}/editor/approve-book",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"revision": saved["revision"], "confirm": True},
    )
    assert approved.status_code == 200
    reset = client.post(
        f"/api/books/{book['id']}/editor/page/1/reset",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"revision": approved.json()["revision"]},
    )
    assert reset.status_code == 200
    reloaded = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    assert reloaded["page"]["approved"] is False


def test_candidate_store_and_page_switch(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    client = _client(env)
    book = env.book()
    built = client.post(
        f"/api/books/{book['id']}/editor/build-candidates", headers=_auth("secret")
    )
    assert built.status_code == 200
    names = set(built.json()["candidates"])
    assert {"kumiko", "model", "hybrid", "multipass"} <= names
    meta = env.settings.metadata_dir / env.book()["metadata_relpath"]
    cache = json.loads((meta / "candidates.json").read_text())
    assert cache["implementation_versions"]["multipass"].startswith("panelforge-multipass-v")
    assert cache["implementation_versions"]["hybrid"].startswith("panelforge-hybrid-v")
    data = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    ids = {c["id"] for c in data["candidates"]}
    assert {"automatic", "kumiko", "model", "hybrid", "multipass"} <= ids
    # Candidate selection is per page: the payload for another page is
    # independent and no other page changes.
    other = client.get(f"/api/books/{book['id']}/editor?page=2", headers=_auth("secret"))
    assert other.status_code == 200


def test_detector_version_change_invalidates_cache_but_keeps_overrides(env):
    from panelforge.service.overrides import write_default_overrides
    from panelforge.service.worker import _cached_panels

    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(env.book()["id"])
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    manifest_path = meta / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["detector_version"] = "multipass:old-implementation:old-model:onnx-cpu"
    manifest_path.write_text(json.dumps(manifest))
    write_default_overrides(
        meta / "overrides.json", book["source_sha256"],
        [{"index": 0, "mode": "full-page"}],
    )
    cached, _report, _warnings, _version = _cached_panels(
        env.settings, env.db, book, book["source_sha256"], force=False
    )
    assert cached is None, "an implementation change must invalidate cached panels"
    assert (meta / "overrides.json").is_file()


def test_editor_mutations_reject_cross_origin_and_unconfirmed_book_approval(env):
    assert _process(env)["state"] in {"completed", "completed_with_warnings"}
    client = _client(env)
    book = env.book()
    data = client.get(f"/api/books/{book['id']}/editor?page=1", headers=_auth("secret")).json()
    cross = client.post(
        f"/api/books/{book['id']}/editor/page/1",
        headers={**_auth("secret"), "Content-Type": "application/json", "Origin": "https://evil.example"},
        json={"panels": [], "revision": data["overrides_revision"]},
    )
    assert cross.status_code == 403
    unconfirmed = client.post(
        f"/api/books/{book['id']}/editor/approve-book",
        headers={**_auth("secret"), "Content-Type": "application/json"},
        json={"revision": data["overrides_revision"]},
    )
    assert unconfirmed.status_code == 400


def test_editor_errors_are_formatted_for_operators(env):
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] /
            "src/panelforge/service/static/editor.js").read_text()
    assert "async function responseError" in text
    assert "Save failed: ${await resp.text()}" not in text
    assert "Request failed (HTTP" in text
