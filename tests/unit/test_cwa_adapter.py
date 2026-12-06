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
