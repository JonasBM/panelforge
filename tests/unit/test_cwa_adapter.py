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


def test_adapter_corrects_only_authoritative_catalog_fields(tmp_path, monkeypatch):
    adapter = _adapter()
    request, opf_meta, book = _identity_fixture(tmp_path)
    wrong = dict(book)
    wrong["series"] = "Wrong Series"
    wrong["series_index"] = 3.0
    corrected = dict(book)
    calls = {}

    def fake_set(book_id, *, series, series_index):
        calls.update({"book_id": book_id, "series": series, "series_index": series_index})

    monkeypatch.setattr(adapter, "_calibredb_set_catalog", fake_set)
    monkeypatch.setattr(adapter, "_calibredb_books", lambda: [corrected])
    result = adapter._correct_catalog_identity(request, wrong, opf_meta)
    assert result == corrected
    assert calls == {"book_id": 5, "series": "Series", "series_index": 2.0}


def test_adapter_does_not_clear_unowned_enriched_series_or_index(tmp_path):
    adapter = _adapter()
    request, opf_meta, book = _identity_fixture(tmp_path)
    request["metadata"]["series"] = ""
    request["metadata"]["series_index"] = None
    book["series"] = "Enriched Series"
    book["series_index"] = 3.0
    try:
        adapter._correct_catalog_identity(request, book, opf_meta)
    except RuntimeError as exc:
        assert "refusing to clear" in str(exc)
    else:
        raise AssertionError("missing authoritative series must not be cleared")


def test_adapter_blocks_correction_when_immutable_identity_fails(tmp_path):
    adapter = _adapter()
    request, opf_meta, book = _identity_fixture(tmp_path)
    book["series"] = "Wrong Series"
    del book["identifiers"]["panelforge-sha256"]
    try:
        adapter._correct_catalog_identity(request, book, opf_meta)
    except RuntimeError as exc:
        assert "identifier" in str(exc)
    else:
        raise AssertionError("missing immutable identifier must block correction")
