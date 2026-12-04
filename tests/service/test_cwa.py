from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from panelforge.metadata.model import BookMetadata, ExternalIds
from panelforge.metadata.opf import build_opf
from panelforge.service import cwa
from panelforge.service.settings import CwaConfig


def _enable_cwa(env) -> CwaConfig:
    root = env.root / "cwa"
    config = root / "calibre"
    ingest = root / "ingest"
    handoff = root / "handoff"
    for path in (config, ingest, handoff):
        path.mkdir(parents=True, exist_ok=True)
    env.settings.cwa = CwaConfig(
        enabled=True,
        ingest_dir=ingest,
        handoff_dir=handoff,
        calibre_config_dir=config,
    )
    env.settings.save()
    return env.settings.cwa


def _metadata() -> BookMetadata:
    return BookMetadata(
        title="Test Series - Vol. 01",
        display_title="Test Series - Vol. 01",
        series="Test Series",
        volume="01",
        volume_sort=1.0,
        authors=["Test Author"],
        language="en",
        identifiers={"anilist": "123", "panelforge-volume": "01"},
        external_ids=ExternalIds(anilist="123"),
    )


def test_cwa_plugin_install_merges_registry(env):
    cwa_config = _enable_cwa(env)
    registry = cwa_config.calibre_config_dir / "customize.py.json"
    registry.write_text(json.dumps({
        "plugins": {"Existing Plugin": "/config/.config/calibre/plugins/existing.zip"},
        "disabled_plugins": {"__class__": "set", "__value__": ["Existing Plugin"]},
    }), encoding="utf-8")

    result = cwa.install_plugins(env.settings)
    assert result["ok"] is True
    data = json.loads(registry.read_text(encoding="utf-8"))
    assert data["plugins"]["Existing Plugin"].endswith("existing.zip")
    assert data["plugins"][cwa.PLUGIN_METADATA_NAME].endswith(cwa.PLUGIN_METADATA_ZIP)
    assert data["plugins"][cwa.PLUGIN_RECEIPT_NAME].endswith(cwa.PLUGIN_RECEIPT_ZIP)
    assert "Existing Plugin" in data["disabled_plugins"]["__value__"]
    for filename in (cwa.PLUGIN_METADATA_ZIP, cwa.PLUGIN_RECEIPT_ZIP):
        path = cwa_config.calibre_config_dir / "plugins" / filename
        assert path.is_file()
        with zipfile.ZipFile(path) as zf:
            assert "__init__.py" in zf.namelist()
    assert cwa.plugin_status(env.settings)["installed"] is True


def test_cwa_submit_writes_sidecar_ingest_and_reconciles(env):
    cwa_config = _enable_cwa(env)
    book = env.book()
    metadata = _metadata()
    opf = build_opf(metadata, source_sha256="a" * 64,
                    cover_filename="Test.cover.jpg", cover_media_type="image/jpeg")
    kfx = env.settings.output_dir / "Test Series - Vol. 01.kfx"
    kfx.write_bytes(b"panel-forge-kfx" * 1000)
    digest = hashlib.sha256(kfx.read_bytes()).hexdigest()

    result = cwa.submit_book(
        env.settings, env.db, book=book, kfx=kfx, opf_bytes=opf,
        cover_bytes=b"cover-bytes", cover_extension="jpg", metadata=metadata,
    )
    assert result is not None and result["status"] == "submitted"
    ingest = cwa_config.ingest_dir / result["ingest_name"]
    assert ingest.read_bytes() == kfx.read_bytes()
    sidecar = json.loads(
        (cwa_config.handoff_dir / "sidecars" / f"{digest}.json").read_text()
    )
    assert sidecar["kfx_sha256"] == digest
    assert sidecar["panelforge_id"]
    assert sidecar["series_index"] == 1.0
    state = env.db.get_cwa_handoff(book["id"])
    assert state is not None and state["status"] == "submitted"

    receipt = cwa_config.handoff_dir / "receipts" / f"{digest}.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps({
        "schema": cwa.RECEIPT_SCHEMA,
        "version": 1,
        "status": "imported",
        "book_id": 42,
        "kfx_sha256": digest,
    }), encoding="utf-8")
    messages = cwa.reconcile(env.settings, env.db)
    assert any("confirmed" in message for message in messages)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "confirmed"
    assert state["cwa_book_id"] == 42

    # Re-submitting a confirmed handoff is a no-op and preserves one outbox row.
    result = cwa.submit_book(
        env.settings, env.db, book=book, kfx=kfx, opf_bytes=opf,
        cover_bytes=b"cover-bytes", cover_extension="jpg", metadata=metadata,
    )
    assert result["status"] == "confirmed"
    assert env.db.cwa_counts()["confirmed"] == 1


def test_cwa_sidecar_requires_existing_kfx(env):
    _enable_cwa(env)
    book = env.book()
    metadata = _metadata()
    opf = build_opf(metadata, source_sha256="a" * 64,
                    cover_filename="Test.cover.jpg", cover_media_type="image/jpeg")
    try:
        cwa.submit_book(
            env.settings, env.db, book=book,
            kfx=env.settings.output_dir / "missing.kfx",
            opf_bytes=opf, cover_bytes=b"cover", cover_extension="jpg",
            metadata=metadata,
        )
    except cwa.CwaError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("missing KFX must fail")


def test_cwa_settings_are_disabled_by_default_and_require_paths(env):
    from panelforge.errors import InputError

    assert env.settings.cwa.enabled is False
    env.settings.cwa = CwaConfig(enabled=True, ingest_dir=Path("relative"))
    try:
        env.settings.validate()
    except InputError as exc:
        assert "absolute container path" in str(exc)
    else:
        raise AssertionError("enabled CWA settings with invalid paths must fail")


def test_cwa_api_status_and_install_confirmation(env):
    import base64

    from fastapi.testclient import TestClient

    from panelforge.service.api import create_app

    env.settings.auth_token = "secret"
    env.settings.save()
    headers = {"Authorization": "Basic " + base64.b64encode(b"u:secret").decode()}
    with TestClient(create_app(env.settings, start_services=False)) as client:
        status = client.get("/api/cwa/status", headers=headers)
        assert status.status_code == 200
        assert status.json()["enabled"] is False
        assert client.post("/api/cwa/install-plugin", headers=headers,
                           json={}).status_code == 400

        _enable_cwa(env)
        installed = client.post("/api/cwa/install-plugin", headers=headers,
                                json={"confirm": True})
        assert installed.status_code == 200
        assert installed.json()["ok"] is True
        assert client.get("/api/cwa/status", headers=headers).json()["plugin"]["installed"] is True


def test_worker_submits_completed_conversion_to_cwa(env):
    from panelforge.service.worker import process_next

    cwa_config = _enable_cwa(env)
    book = env.book()
    env.db.enqueue(book["id"], action="convert")
    result = process_next(env.settings, env.db, "test")
    assert result["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(book["id"])
    state = env.db.get_cwa_handoff(book["id"])
    assert state is not None and state["status"] == "submitted"
    ingest = cwa_config.ingest_dir / state["ingest_name"]
    assert ingest.is_file()
    output = env.settings.output_dir / book["output_relpath"]
    assert ingest.read_bytes() == output.read_bytes()
