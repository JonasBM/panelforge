from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _adapter():
    spec = importlib.util.spec_from_file_location(
        "panelforge_cwa_adapter_test",
        ROOT / "cwa_assets" / "panelforge_cwa_adapter.py",
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _request(logical="logical-1"):
    return {
        "logical_id": logical,
        "metadata": {
            "title": "Series Vol. 01",
            "authors": ["Author"],
        },
    }


def test_adapter_matches_logical_identifier():
    adapter = _adapter()
    books = [
        {"id": 1, "title": "Series Vol. 01", "authors": "Author",
         "identifiers": {"panelforge-logical": "logical-1"}},
    ]
    _, ids, _titles = adapter._matches(_request(), books)
    assert [book["id"] for book in ids] == [1]

    books = [
        {"id": 2, "title": "Other", "authors": ["Other"],
         "identifiers": {"panelforge": "source-1"}},
    ]
    _, ids, _ = adapter._matches(_request(), books)
    assert ids == []


def test_adapter_detects_title_author_collision_with_string_authors():
    adapter = _adapter()
    books = [
        {"id": 3, "title": "Series Vol. 01", "authors": "Author",
         "identifiers": {}},
    ]
    _, ids, titles = adapter._matches(_request(), books)
    assert ids == []
    assert [book["id"] for book in titles] == [3]


def test_adapter_detects_multiple_logical_records():
    adapter = _adapter()
    books = [
        {"id": 1, "identifiers": {"panelforge-logical": "logical-1"}},
        {"id": 2, "identifiers": {"panelforge-logical": "logical-1"}},
    ]
    _, ids, _ = adapter._matches(_request(), books)
    assert [book["id"] for book in ids] == [1, 2]


def test_calibredb_json_tolerates_surrounding_status_text(monkeypatch):
    adapter = _adapter()

    class Result:
        stdout = "[]\ncalibre upgrade notice\n"
        stderr = ""

    monkeypatch.setattr(adapter.subprocess, "run", lambda *a, **k: Result())
    assert adapter._calibredb_books() == []


def _identity_fixture(tmp_path):
    kfx = tmp_path / "book.kfx"
    kfx.write_bytes(b"kfx-bytes")
    digest = __import__("hashlib").sha256(kfx.read_bytes()).hexdigest()
    request = {
        "schema": "panelforge.cwa-request",
        "request_id": "req-1",
        "logical_id": "logical-1",
        "kfx_sha256": digest,
        "metadata": {
            "title": "Requested Title",
            "authors": ["Requested Author"],
            "series": "Series",
            "series_index": 2.0,
            "identifiers": {
                "panelforge": "source-uuid",
                "mangarr": "42",
            },
        },
    }
    opf_meta = {
        "identifiers": {
            "panelforge": "source-uuid",
            "panelforge-logical": "logical-1",
            "panelforge-sha256": "a" * 64,
            "panelforge-volume": "2",
        }
    }
    book = {
        "id": 5,
        "title": "Provider Enriched Title",
        "authors": "Enriched, Author",
        "series": "Series",
        "series_index": 2.0,
        "identifiers": {
            "panelforge": "source-uuid",
            "panelforge-logical": "logical-1",
            "panelforge-sha256": "a" * 64,
            "panelforge-volume": "2",
            "mangarr": "42",
            "google": "added-by-cwa",
        },
        "formats": [str(kfx)],
    }
    return request, opf_meta, book


def test_adapter_allows_cwa_title_and_author_enrichment(tmp_path):
    adapter = _adapter()
    request, opf_meta, book = _identity_fixture(tmp_path)
    adapter._validate_imported_identity(request, book, opf_meta)


def test_adapter_rejects_identity_changes_on_existing_record(tmp_path):
    adapter = _adapter()
    request, opf_meta, book = _identity_fixture(tmp_path)
    book["series"] = "Wrong Series"
    try:
        adapter._validate_imported_identity(request, book, opf_meta)
    except RuntimeError as exc:
        assert "series" in str(exc)
    else:
        raise AssertionError("wrong series must fail shared identity validation")

    request, opf_meta, book = _identity_fixture(tmp_path)
    book["series_index"] = 9.0
    try:
        adapter._validate_imported_identity(request, book, opf_meta)
    except RuntimeError as exc:
        assert "series index" in str(exc)
    else:
        raise AssertionError("wrong series index must fail")

    request, opf_meta, book = _identity_fixture(tmp_path)
    del book["identifiers"]["panelforge-sha256"]
    try:
        adapter._validate_imported_identity(request, book, opf_meta)
    except RuntimeError as exc:
        assert "identifier" in str(exc)
    else:
        raise AssertionError("missing immutable identifier must fail")

    request, opf_meta, book = _identity_fixture(tmp_path)
    book["formats"] = []
    try:
        adapter._validate_imported_identity(request, book, opf_meta)
    except RuntimeError as exc:
        assert "checksum" in str(exc)
    else:
        raise AssertionError("KFX checksum conflict must fail")
