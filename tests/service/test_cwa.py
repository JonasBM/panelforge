from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from panelforge.metadata.filenames import parse_filename
from panelforge.metadata.merge import merge_metadata
from panelforge.metadata.opf import build_opf
from panelforge.service import cwa
from panelforge.service.settings import CwaConfig


def _enable_cwa(env) -> CwaConfig:
    exchange = env.root / "exchange"
    exchange.mkdir(parents=True, exist_ok=True)
    (exchange / ".panelforge").mkdir(exist_ok=True)
    from datetime import UTC, datetime
    (exchange / ".panelforge" / "adapter-ready.json").write_text(json.dumps({
        "schema": cwa.READY_SCHEMA,
        "version": "1.0.0",
        "plugin_version": "1.0.0",
        "ready": True,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }), encoding="utf-8")
    env.settings.cwa = CwaConfig(enabled=True, exchange_dir=exchange)
    env.settings.save()
    return env.settings.cwa


def _metadata():
    return merge_metadata(
        comicinfo=None,
        filename=parse_filename("Test Series - Vol. 01", "Test Series"),
        default_language="en",
        cover_page=0,
        cover_source="page-1",
    )


def _opf(metadata, logical_id: str) -> bytes:
    return build_opf(
        metadata, source_sha256="a" * 64,
        cover_filename="cover.jpg", cover_media_type="image/jpeg",
        logical_id=logical_id,
    )


def test_cwa_submit_writes_exchange_and_reconciles(env):
    cfg = _enable_cwa(env)
    book = env.book()
    metadata = _metadata()
    logical_id = cwa._logical_id(book, metadata, env.db)
    opf = _opf(metadata, logical_id)
    kfx = env.settings.output_dir / "Test Series - Vol. 01.kfx"
    kfx.write_bytes(b"panel-forge-kfx" * 1000)
    digest = hashlib.sha256(kfx.read_bytes()).hexdigest()

    result = cwa.submit_book(
        env.settings, env.db, book=book, kfx=kfx, opf_bytes=opf,
        cover_bytes=b"cover-bytes", cover_extension="jpg", metadata=metadata,
    )
    assert result is not None and result["status"] == "submitted"
    request_path = cfg.exchange_dir / ".panelforge" / "requests" / f"{result['request_id']}.json"
    request = json.loads(request_path.read_text())
    assert request["logical_id"] == logical_id
    assert request["kfx_sha256"] == digest
    assert (cfg.exchange_dir / request["kfx"]).read_bytes() == kfx.read_bytes()
    assert (cfg.exchange_dir / request["kfx"]).stat().st_ino != kfx.stat().st_ino
    assert (cfg.exchange_dir / request["kfx"]).stat().st_nlink == 1
    assert (cfg.exchange_dir / request["opf"]).read_bytes() == opf
    assert env.db.get_cwa_handoff(book["id"])["status"] == "submitted"

    confirmation = cfg.exchange_dir / ".panelforge" / "confirmations" / f"{result['request_id']}.json"
    confirmation.parent.mkdir(parents=True, exist_ok=True)
    confirmation.write_text(json.dumps({
        "schema": cwa.CONFIRM_SCHEMA,
        "version": 1,
        "request_id": result["request_id"],
        "logical_id": logical_id,
        "kfx_sha256": digest,
        "cwa_book_id": 42,
    }), encoding="utf-8")
    messages = cwa.reconcile(env.settings, env.db)
    assert any("confirmed" in message for message in messages)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "confirmed"
    assert state["cwa_book_id"] == 42

    result = cwa.submit_book(
        env.settings, env.db, book=book, kfx=kfx, opf_bytes=opf,
        cover_bytes=b"cover-bytes", cover_extension="jpg", metadata=metadata,
    )
    assert result["status"] == "confirmed"
    assert env.db.cwa_counts()["confirmed"] == 1


def test_cwa_requires_adapter_readiness(env):
    exchange = env.root / "exchange"
    exchange.mkdir()
    env.settings.cwa = CwaConfig(enabled=True, exchange_dir=exchange)
    metadata = _metadata()
    kfx = env.settings.output_dir / "book.kfx"
    kfx.write_bytes(b"kfx")
    try:
        cwa.submit_book(
            env.settings, env.db, book=env.book(), kfx=kfx,
            opf_bytes=_opf(metadata, "logical"), cover_bytes=b"cover",
            cover_extension="jpg", metadata=metadata,
        )
    except cwa.CwaError as exc:
        assert "readiness" in str(exc)
    else:
        raise AssertionError("missing adapter readiness must fail")


def test_cwa_uncertain_error_is_persisted(env):
    cfg = _enable_cwa(env)
    book = env.book()
    request_id = book["id"] and f"{book['id']}-abc"
    error = cfg.exchange_dir / ".panelforge" / "errors" / f"{request_id}.json"
    error.parent.mkdir(parents=True, exist_ok=True)
    error.write_text(json.dumps({
        "schema": cwa.ERROR_SCHEMA,
        "version": 1,
        "request_id": request_id,
        "uncertain": True,
        "message": "metadata reader unavailable",
    }))
    env.db.upsert_cwa_handoff(book["id"], kfx_sha256="abc", ingest_name=f"{request_id}.kfx",
                              sidecar_name="request.json")
    env.db.mark_cwa_submitted(book["id"], ingest_name=f"{request_id}.kfx")
    cwa.reconcile(env.settings, env.db)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "uncertain"
    assert "metadata reader" in state["last_error"]
    kfx = env.settings.output_dir / "uncertain.kfx"
    kfx.write_bytes(b"kfx")
    try:
        cwa.submit_book(
            env.settings, env.db, book=book, kfx=kfx,
            opf_bytes=_opf(_metadata(), "logical"), cover_bytes=b"cover",
            cover_extension="jpg", metadata=_metadata(),
        )
    except cwa.CwaError as exc:
        assert "uncertain" in str(exc)
    else:
        raise AssertionError("uncertain handoff must not be resubmitted")


def test_cwa_status_reports_readiness(env):
    _enable_cwa(env)
    status = cwa.status(env.settings, env.db)
    assert status["enabled"] is True
    assert status["readiness"]["adapter_ready"] is True


def test_worker_submits_completed_conversion_to_exchange(env):
    from panelforge.service.worker import process_next

    cfg = _enable_cwa(env)
    book = env.book()
    env.db.enqueue(book["id"], action="convert")
    result = process_next(env.settings, env.db, "test")
    assert result["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(book["id"])
    state = env.db.get_cwa_handoff(book["id"])
    assert state is not None and state["status"] == "submitted"
    request_id = Path(state["ingest_name"]).stem
    assert (cfg.exchange_dir / "incoming" / f"{request_id}.kfx").is_file()


def test_cwa_api_status_and_submit_confirmation(env):
    from fastapi.testclient import TestClient

    from panelforge.service.api import create_app

    env.settings.auth_token = "secret"
    env.settings.save()
    headers = {"Authorization": "Basic " + base64.b64encode(b"u:secret").decode()}
    with TestClient(create_app(env.settings, start_services=False)) as client:
        status = client.get("/api/cwa/status", headers=headers)
        assert status.status_code == 200
        assert status.json()["enabled"] is False
        assert client.post("/api/cwa/submit-completed", headers=headers,
                           json={}).status_code == 400


def test_cwa_stale_readiness_is_not_accepted(env):
    from datetime import UTC, datetime, timedelta

    cfg = _enable_cwa(env)
    ready = cfg.exchange_dir / ".panelforge" / "adapter-ready.json"
    data = json.loads(ready.read_text())
    data["checked_at"] = (datetime.now(UTC) - timedelta(hours=48)).isoformat(timespec="seconds")
    ready.write_text(json.dumps(data))
    assert cwa.readiness(env.settings)["adapter_ready"] is False
