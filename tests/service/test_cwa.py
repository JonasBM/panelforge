from __future__ import annotations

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
    from tests.service.auth_utils import login

    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        status = client.get("/api/cwa/status")
        assert status.status_code == 200
        assert status.json()["enabled"] is False
        assert client.post("/api/cwa/submit-completed", json={}).status_code == 400


def test_cwa_stale_readiness_is_advisory_but_version_checked(env):
    from datetime import UTC, datetime, timedelta

    cfg = _enable_cwa(env)
    ready = cfg.exchange_dir / ".panelforge" / "adapter-ready.json"
    data = json.loads(ready.read_text())
    data["checked_at"] = (datetime.now(UTC) - timedelta(hours=48)).isoformat(timespec="seconds")
    ready.write_text(json.dumps(data))
    readiness = cwa.readiness(env.settings)
    assert readiness["adapter_ready"] is True
    assert readiness["adapter_stale"] is True
    assert readiness["readiness_age_hours"] >= 47

    data["version"] = "0.0.0"
    ready.write_text(json.dumps(data))
    assert cwa.readiness(env.settings)["adapter_ready"] is False


def test_cwa_future_or_malformed_readiness_is_rejected(env):
    from datetime import UTC, datetime, timedelta

    cfg = _enable_cwa(env)
    ready = cfg.exchange_dir / ".panelforge" / "adapter-ready.json"
    data = json.loads(ready.read_text())
    data["checked_at"] = (datetime.now(UTC) + timedelta(hours=1)).isoformat(timespec="seconds")
    ready.write_text(json.dumps(data))
    assert cwa.readiness(env.settings)["adapter_ready"] is False
    data["checked_at"] = "not-a-date"
    ready.write_text(json.dumps(data))
    assert cwa.readiness(env.settings)["adapter_ready"] is False


def _submit_fixture(env):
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
    return cfg, book, metadata, logical_id, opf, kfx, digest, result


def _write_confirmation(cfg, request_id: str, *, kfx_sha256: str,
                        logical_id: str, cwa_book_id: int) -> None:
    path = cfg.exchange_dir / ".panelforge" / "confirmations" / f"{request_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "schema": cwa.CONFIRM_SCHEMA, "version": 1,
        "request_id": request_id, "logical_id": logical_id,
        "kfx_sha256": kfx_sha256, "cwa_book_id": cwa_book_id,
    }), encoding="utf-8")


def test_cwa_request_id_is_content_addressed_and_resubmit_is_idempotent(env):
    cfg, book, metadata, logical_id, opf, kfx, digest, result = _submit_fixture(env)
    expected = f"{logical_id}-{digest}"
    assert result["request_id"] == expected
    requests = list((cfg.exchange_dir / ".panelforge" / "requests").glob("*.json"))
    assert [path.stem for path in requests] == [expected]

    again = cwa.submit_book(
        env.settings, env.db, book=book, kfx=kfx, opf_bytes=opf,
        cover_bytes=b"cover-bytes", cover_extension="jpg", metadata=metadata,
    )
    assert again["status"] == "submitted"
    assert again["request_id"] == expected
    assert len(list((cfg.exchange_dir / ".panelforge" / "requests").glob("*.json"))) == 1
    assert env.db.get_cwa_handoff(book["id"])["attempts"] == 1


def test_reconcile_recovers_confirmation_from_earlier_request_id(env):
    cfg, book, _metadata_value, logical_id, _opf_value, _kfx, digest, _result = _submit_fixture(env)
    with env.db.transaction() as conn:
        conn.execute(
            "UPDATE cwa_handoff SET ingest_name=? WHERE book_id=?",
            ("newer-attempt.kfx", book["id"]),
        )
    _write_confirmation(cfg, "earlier-attempt", kfx_sha256=digest,
                        logical_id=logical_id, cwa_book_id=77)
    cwa.reconcile(env.settings, env.db)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "confirmed"
    assert state["cwa_book_id"] == 77
    assert state["ingest_name"] == "earlier-attempt.kfx"


def test_stale_confirmation_for_another_revision_marks_uncertain(env):
    cfg, book, _metadata_value, logical_id, _opf_value, _kfx, _digest, _result = _submit_fixture(env)
    with env.db.transaction() as conn:
        conn.execute(
            "UPDATE cwa_handoff SET kfx_sha256=?, ingest_name=? WHERE book_id=?",
            ("new-revision", "revision-test.kfx", book["id"]),
        )
    _write_confirmation(cfg, "revision-test", kfx_sha256="old-revision",
                        logical_id=logical_id, cwa_book_id=12)
    cwa.reconcile(env.settings, env.db)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "uncertain"
    assert "does not match" in state["last_error"]


def test_stale_error_for_another_revision_is_ignored(env):
    cfg, book, _metadata_value, _logical_id, _opf_value, _kfx, _digest, _result = _submit_fixture(env)
    with env.db.transaction() as conn:
        conn.execute(
            "UPDATE cwa_handoff SET kfx_sha256=?, ingest_name=?, submitted_at=? "
            "WHERE book_id=?",
            ("new-revision", "revision-test.kfx", "2026-12-06T10:00:00+00:00", book["id"]),
        )
    error = cfg.exchange_dir / ".panelforge" / "errors" / "revision-test.json"
    error.parent.mkdir(parents=True, exist_ok=True)
    error.write_text(json.dumps({
        "schema": cwa.ERROR_SCHEMA, "version": 1,
        "request_id": "revision-test", "kfx_sha256": "old-revision",
        "uncertain": False, "message": "old failure",
    }), encoding="utf-8")
    cwa.reconcile(env.settings, env.db)
    assert env.db.get_cwa_handoff(book["id"])["status"] == "submitted"


def test_confirmation_logical_mismatch_is_uncertain(env):
    cfg, book, _metadata_value, _logical_id, _opf_value, _kfx, digest, result = _submit_fixture(env)
    _write_confirmation(cfg, result["request_id"], kfx_sha256=digest,
                        logical_id="different-logical-id", cwa_book_id=99)
    cwa.reconcile(env.settings, env.db)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "uncertain"
    assert "logical" in state["last_error"].casefold()


def test_multiple_conflicting_confirmations_are_uncertain(env):
    cfg, book, _metadata_value, logical_id, _opf_value, _kfx, digest, _result = _submit_fixture(env)
    _write_confirmation(cfg, "confirm-a", kfx_sha256=digest,
                        logical_id=logical_id, cwa_book_id=1)
    _write_confirmation(cfg, "confirm-b", kfx_sha256=digest,
                        logical_id=logical_id, cwa_book_id=2)
    cwa.reconcile(env.settings, env.db)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "uncertain"
    assert "conflicting" in state["last_error"]


def test_retry_reuses_request_id_without_orphaning_confirmation(env):
    cfg, book, metadata, _logical_id, opf, _kfx, digest, result = _submit_fixture(env)
    book = env.db.get_book(book["id"])
    with env.db.transaction() as conn:
        conn.execute(
            "UPDATE books SET output_relpath=? WHERE id=?",
            ("Test Series - Vol. 01.kfx", book["id"]),
        )
        conn.execute(
            "UPDATE cwa_handoff SET submitted_at=? WHERE book_id=?",
            ("2020-01-01T00:00:00+00:00", book["id"]),
        )
    env.db.upsert_book_metadata(book["id"], metadata.to_dict())
    (env.settings.output_dir / "Test Series - Vol. 01.opf").write_bytes(opf)
    (env.settings.output_dir / "Test Series - Vol. 01.cover.jpg").write_bytes(b"cover-bytes")
    messages = cwa.reconcile(env.settings, env.db)
    assert any("retried" in message for message in messages)
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "submitted"
    assert state["attempts"] == 2
    assert state["ingest_name"] == f"{result['request_id']}.kfx"
    requests = list((cfg.exchange_dir / ".panelforge" / "requests").glob("*.json"))
    assert [path.stem for path in requests] == [result["request_id"]]

    _write_confirmation(cfg, result["request_id"], kfx_sha256=digest,
                        logical_id=_logical_id, cwa_book_id=88)
    cwa.reconcile(env.settings, env.db)
    assert env.db.get_cwa_handoff(book["id"])["status"] == "confirmed"


def test_cwa_reconcile_cli_runs_supported_operator_pass(env, capsys):
    _enable_cwa(env)
    from panelforge.cli import main

    code = main([
        "cwa-reconcile", "--config-dir", str(env.settings.config_dir), "--json",
    ])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["enabled"] is True
    assert payload["adapter_ready"] is True
    assert payload["messages"] == []


def test_explicit_uncertain_recovery_uses_fresh_request_and_archives_error(env):
    cfg, book, metadata, logical_id, opf, _kfx, digest, result = _submit_fixture(env)
    with env.db.transaction() as conn:
        conn.execute(
            "UPDATE books SET output_relpath=? WHERE id=?",
            ("Test Series - Vol. 01.kfx", book["id"]),
        )
        conn.execute(
            "UPDATE cwa_handoff SET status='uncertain', last_error=? WHERE book_id=?",
            ("import completed without identifier", book["id"]),
        )
    env.db.upsert_book_metadata(book["id"], metadata.to_dict())
    (env.settings.output_dir / "Test Series - Vol. 01.opf").write_bytes(opf)
    (env.settings.output_dir / "Test Series - Vol. 01.cover.jpg").write_bytes(b"cover-bytes")
    old_error = cfg.exchange_dir / ".panelforge" / "errors" / "old-error.json"
    old_error.parent.mkdir(parents=True, exist_ok=True)
    old_error.write_text(json.dumps({
        "schema": cwa.ERROR_SCHEMA, "version": 1, "request_id": "old-error",
        "kfx_sha256": digest, "logical_id": logical_id,
        "uncertain": True, "message": "old uncertainty",
    }), encoding="utf-8")

    recovered = cwa.recover_uncertain(env.settings, env.db, book["id"])
    assert recovered["status"] == "submitted"
    assert recovered["request_id"] != result["request_id"]
    assert "-recover-" in recovered["request_id"]
    assert not old_error.exists()
    assert list((cfg.exchange_dir / ".panelforge" / "resolved").rglob("old-error.json"))
    state = env.db.get_cwa_handoff(book["id"])
    assert state["status"] == "submitted"
    assert state["ingest_name"] == f"{recovered['request_id']}.kfx"

    _write_confirmation(cfg, recovered["request_id"], kfx_sha256=digest,
                        logical_id=logical_id, cwa_book_id=91)
    cwa.reconcile(env.settings, env.db)
    assert env.db.get_cwa_handoff(book["id"])["status"] == "confirmed"


def test_confirmation_for_identical_kfx_but_other_logical_is_ignored(env):
    cfg, book, metadata, _logical_id, opf, kfx, digest, _result = _submit_fixture(env)
    _write_confirmation(cfg, "other-publication", kfx_sha256=digest,
                        logical_id="some-other-logical-id", cwa_book_id=55)
    again = cwa.submit_book(
        env.settings, env.db, book=book, kfx=kfx, opf_bytes=opf,
        cover_bytes=b"cover-bytes", cover_extension="jpg", metadata=metadata,
    )
    assert again["status"] == "submitted"
    cwa.reconcile(env.settings, env.db)
    assert env.db.get_cwa_handoff(book["id"])["status"] == "submitted"
