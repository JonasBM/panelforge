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


def _add_source(env, relative, series, *, volume="", chapter="", title=""):
    book_id, _, _ = env.db.upsert_book({
        "library_id": env.settings.libraries[0].id,
        "relative_path": relative,
        "source_size": 10,
        "source_mtime_ns": 10,
        "source_sha256": __import__("hashlib").sha256(relative.encode()).hexdigest(),
        "series": series,
        "volume": volume,
        "chapter": chapter,
        "title": title or relative,
        "direction": "rtl",
        "page_count": 5,
    })
    return book_id


def test_mixed_mode_keeps_volume_and_publishes_unassigned_chapters(env):
    volume_id = _add_source(env, "Ongoing/Ongoing - Vol. 01.cbz", "Ongoing",
                            volume="01", title="Ongoing Vol 01")
    covered_id = _add_source(env, "Ongoing/Ongoing - Ch. 003.cbz", "Ongoing",
                             volume="01", chapter="003", title="Ongoing Ch 003")
    recent_a = _add_source(env, "Ongoing/Ongoing - Ch. 101.cbz", "Ongoing",
                           chapter="101", title="Ongoing Ch 101")
    recent_b = _add_source(env, "Ongoing/Ongoing - Ch. 102.cbz", "Ongoing",
                           chapter="102", title="Ongoing Ch 102")
    plan = build_plan(
        env.settings, env.db,
        publication_modes={"Ongoing": "mixed"},
    )
    volume = next(item for item in plan.items if item.kind == "volume")
    assert volume.ready is True and volume.sources[0].book_id == volume_id
    assert any(row["source"]["book_id"] == covered_id for row in plan.suppressed)
    chapters = {
        item.sources[0].book_id: item for item in plan.items
        if item.kind == "chapter" and item.identity.series == "Ongoing"
    }
    assert set(chapters) == {recent_a, recent_b}
    assert all(item.ready and not item.ambiguous for item in chapters.values())


def test_mixed_mode_falls_back_to_chapters_when_virtual_volume_incomplete(env):
    from panelforge.metadata.filenames import normalize_series_key
    from panelforge.organization.mangarr import MangarrData

    first = _add_source(env, "Ongoing/Ongoing - Vol. 41 - Ch. 401.cbz", "Ongoing",
                        chapter="401", title="Ongoing Ch 401")
    second = _add_source(env, "Ongoing/Ongoing - Vol. 41 - Ch. 402.cbz", "Ongoing",
                         chapter="402", title="Ongoing Ch 402")
    mangarr = MangarrData(
        state="ok",
        details={
            normalize_series_key("Ongoing"): {
                "id": 50,
                "title": "Ongoing",
                "total_volumes": 50,
                "chapters": [
                    {"number": 401, "volume": 41, "title": ""},
                    {"number": 402, "volume": 41, "title": ""},
                    {"number": 403, "volume": 41, "title": ""},
                ],
            }
        },
    )
    plan = build_plan(
        env.settings, env.db, mangarr_series=mangarr,
        publication_modes={"Ongoing": "mixed"},
    )
    assert not any(item.kind == "virtual_volume" and item.identity.series == "Ongoing"
                   for item in plan.items)
    chapters = [item for item in plan.items
                if item.kind == "chapter" and item.identity.series == "Ongoing"]
    assert {item.sources[0].book_id for item in chapters} == {first, second}
    assert all(item.ready for item in chapters)


def test_mixed_mode_does_not_synthesize_virtual_volumes(env):
    from panelforge.metadata.filenames import normalize_series_key
    from panelforge.organization.mangarr import MangarrData

    _add_source(env, "Complete/Complete - Ch. 001.cbz", "Complete",
                chapter="001", title="Complete Ch 001")
    _add_source(env, "Complete/Complete - Ch. 002.cbz", "Complete",
                chapter="002", title="Complete Ch 002")
    mangarr = MangarrData(
        state="ok",
        details={
            normalize_series_key("Complete"): {
                "id": 51,
                "title": "Complete",
                "total_volumes": 1,
                "chapters": [
                    {"number": 1, "volume": 1, "title": ""},
                    {"number": 2, "volume": 1, "title": ""},
                ],
            }
        },
    )
    plan = build_plan(
        env.settings, env.db, mangarr_series=mangarr,
        publication_modes={"Complete": "mixed"},
    )
    assert not any(item.kind == "virtual_volume" and item.identity.series == "Complete"
                   for item in plan.items)
    chapters = [item for item in plan.items
                if item.kind == "chapter" and item.identity.series == "Complete"]
    assert len(chapters) == 2 and all(item.ready for item in chapters)


def test_series_publication_mode_mixed_persists(env):
    env.db.set_series_publication_mode(env.settings.libraries[0].id, "Ongoing", "mixed")
    assert env.db.get_series_publication_mode(
        env.settings.libraries[0].id, "Ongoing"
    ) == "mixed"
    assert env.db.series_publication_modes()["Ongoing"] == "mixed"


def test_series_settings_ui_persists_mixed_mode(env):
    from fastapi.testclient import TestClient

    from panelforge.service.api import create_app
    from tests.service.auth_utils import login

    _add_source(env, "One Piece/One Piece - Ch. 1202.cbz", "One Piece",
                chapter="1202", title="One Piece Ch 1202")
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        response = client.post("/ui/series/settings", data={
            "library_id": env.settings.libraries[0].id,
            "series": "One Piece",
            "publication_mode": "mixed",
            "policy": "inherit",
            "return_to": "/library/series/manga/One%20Piece?tab=settings",
        }, follow_redirects=False)
        assert response.status_code == 303
        assert env.db.get_series_publication_mode(
            env.settings.libraries[0].id, "One Piece"
        ) == "mixed"
        page = client.get("/library/series/manga/One%20Piece?tab=settings")
        assert 'value="mixed" selected' in page.text
