from __future__ import annotations

from panelforge.organization.planner import build_plan, commit_plan
from panelforge.service.scanner import scan_once
from panelforge.service.worker import process_next
from tests.conftest import make_archive


def test_planner_uses_bulk_book_query(env, monkeypatch):
    library = env.settings.libraries[0].id
    env.db.upsert_book({
        "library_id": library, "relative_path": "Bulk/Bulk - Vol. 01.cbz",
        "source_size": 10, "source_mtime_ns": 10, "source_sha256": "d" * 64,
        "series": "Bulk", "volume": "01", "chapter": "", "title": "Bulk Vol 01",
        "direction": "rtl", "page_count": 10,
    })

    def fail(*_args, **_kwargs):
        raise AssertionError("planner must not query each book separately")

    monkeypatch.setattr(env.db, "get_book_metadata", fail)
    monkeypatch.setattr(env.db, "get_logical_book", fail)
    plan = build_plan(env.settings, env.db)
    assert any(item.kind == "volume" and item.identity.series == "Bulk"
               for item in plan.items)


def test_planner_previews_volume_and_suppresses_overlapping_chapters(env):
    # Synthetic source rows; no archives are needed for a read-only plan.
    library = env.settings.libraries[0].id
    volume_id, _, _ = env.db.upsert_book({
        "library_id": library, "relative_path": "Series/Series - Vol. 01.cbz",
        "source_size": 10, "source_mtime_ns": 10, "source_sha256": "a" * 64,
        "series": "Series", "volume": "01", "chapter": "", "title": "Series Vol 01",
        "direction": "rtl", "page_count": 10,
    })
    chapter_id, _, _ = env.db.upsert_book({
        "library_id": library, "relative_path": "Series/Series - Ch. 001.cbz",
        "source_size": 10, "source_mtime_ns": 10, "source_sha256": "b" * 64,
        "series": "Series", "volume": "01", "chapter": "001", "title": "Series Ch 001",
        "direction": "rtl", "page_count": 5,
    })
    plan = build_plan(env.settings, env.db)
    volume = next(item for item in plan.items if item.kind == "volume")
    assert volume.identity.volume == "01"
    assert volume.sources[0].book_id == volume_id
    assert any(item["source"]["book_id"] == chapter_id for item in plan.suppressed)


def test_planner_marks_unknown_chapter_volume_ambiguous(env):
    library = env.settings.libraries[0].id
    chapter_id, _, _ = env.db.upsert_book({
        "library_id": library, "relative_path": "Series/Series - Ch. 007.cbz",
        "source_size": 10, "source_mtime_ns": 10, "source_sha256": "c" * 64,
        "series": "Series", "volume": "", "chapter": "007", "title": "Series Ch 007",
        "direction": "rtl", "page_count": 5,
    })
    plan = build_plan(env.settings, env.db)
    item = next(item for item in plan.items if item.kind == "chapter")
    assert item.ambiguous is True
    assert item.sources[0].book_id == chapter_id


def test_virtual_volume_worker_assembles_multiple_archives(env):
    (env.library / "Series").mkdir(parents=True, exist_ok=True)
    make_archive(env.library, name="Series/Series - Vol. 01 - Ch. 001.cbz",
                 comicinfo=False, pages=2)
    make_archive(env.library, name="Series/Series - Vol. 01 - Ch. 002.cbz",
                 comicinfo=False, pages=2)
    scan_once(env.settings, env.db)
    plan = build_plan(env.settings, env.db)
    virtual = next(item for item in plan.items if item.kind == "virtual_volume")
    book_ids = commit_plan(env.settings, env.db, plan, [virtual.logical_id])
    assert len(book_ids) == 1
    virtual_book = env.db.get_book(book_ids[0])
    assert virtual_book["relative_path"].endswith(".pfvirtual")
    assert len(env.db.get_book_sources(book_ids[0])) == 2
    env.db.enqueue(book_ids[0], action="convert")
    result = process_next(env.settings, env.db, "test")
    assert result["state"] in {"completed", "completed_with_warnings"}
    virtual_book = env.db.get_book(book_ids[0])
    output = env.settings.output_dir / virtual_book["output_relpath"]
    assert output.is_file() and output.stat().st_size > 0


def test_virtual_volume_reuses_cached_chapter_detection(env, monkeypatch):
    from panelforge.service import worker
    (env.library / "Cached").mkdir(parents=True, exist_ok=True)
    make_archive(env.library, name="Cached/Cached - Vol. 01 - Ch. 001.cbz",
                 comicinfo=False, pages=2)
    make_archive(env.library, name="Cached/Cached - Vol. 01 - Ch. 002.cbz",
                 comicinfo=False, pages=2)
    scan_once(env.settings, env.db)
    chapters = [
        b for b in env.db.list_books(limit=100)
        if b["relative_path"].startswith("Cached/") and b["chapter"]
    ]
    assert len(chapters) == 2
    for chapter in chapters:
        env.db.enqueue(chapter["id"], action="convert")
        assert process_next(env.settings, env.db, "test")["state"] in {
            "completed", "completed_with_warnings"
        }
    plan = build_plan(env.settings, env.db)
    virtual = next(item for item in plan.items if item.kind == "virtual_volume"
                   and item.identity.series == "Cached")
    book_id = commit_plan(env.settings, env.db, plan, [virtual.logical_id])[0]

    def fail(*_args, **_kwargs):
        raise AssertionError("virtual volume should reuse chapter caches")

    monkeypatch.setattr(worker, "_detect", fail)
    env.db.enqueue(book_id, action="convert")
    assert process_next(env.settings, env.db, "test")["state"] in {
        "completed", "completed_with_warnings"
    }
