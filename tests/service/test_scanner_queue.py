from __future__ import annotations

import time

from panelforge.service.db import Database
from panelforge.service.scanner import scan_once
from panelforge.service.settings import LibraryConfig
from panelforge.service.worker import process_next
from tests.conftest import make_archive
from tests.service.conftest import make_cbz


def test_first_run_is_discovery_only(env):
    book = env.book()
    assert book["job_state"] == "discovered"
    assert env.db.active_job_for(book["id"]) is None
    assert book["availability"] == "present"


def test_duplicate_enqueue_prevented(env):
    book = env.book()
    first, new1 = env.db.enqueue(book["id"])
    second, new2 = env.db.enqueue(book["id"])
    assert new1 is True and new2 is False and first == second
    assert len(env.db.list_jobs(state="queued")) == 1


def test_manual_conversion_publication(env):
    book = env.book()
    job_id, _ = env.db.enqueue(book["id"])
    result = process_next(env.settings, env.db, "test")
    assert result["state"] in {"completed", "completed_with_warnings"}
    book = env.db.get_book(book["id"])
    assert book["job_state"] in {"completed", "completed_with_warnings"}
    output = env.settings.output_dir / book["output_relpath"]
    meta = env.settings.metadata_dir / book["metadata_relpath"]
    assert output.is_file()
    assert (meta / "panels.json").is_file()
    assert (meta / "report.json").is_file()
    assert (meta / "manifest.json").is_file()
    assert list((meta / "previews").glob("preview-*"))
    assert env.db.get_job(job_id)["state"] in {"completed", "completed_with_warnings"}


def test_new_files_only_policy_queues_ready_publications(env):
    env.settings.automation_enabled = True
    env.settings.libraries[0].automation = "new"
    env.settings.libraries[0].automation_since_ns = time.time_ns()
    env.db.sync_libraries(env.settings.libraries)
    make_archive(env.library, name="Test Series - Vol. 002.cbz",
                 pages=2, comicinfo=False)
    summary = scan_once(env.settings, env.db)
    assert summary.new_books == 1 and summary.queued == 1
    first = env.book("Test Series - Ch. 001.cbz")
    assert first["job_state"] == "discovered"
    second = env.db.find_book("manga", "Test Series - Vol. 002.cbz")
    assert second["job_state"] == "queued"


def test_auto_policy_queues_existing_ready_publications(env):
    make_archive(env.library, name="Test Series - Vol. 003.cbz",
                 pages=2, comicinfo=False)
    env.settings.automation_enabled = True
    env.settings.libraries[0].automation = "auto"
    scan_once(env.settings, env.db)
    volume = env.db.find_book("manga", "Test Series - Vol. 003.cbz")
    assert volume["job_state"] == "queued"
    # The standalone chapter is ambiguous and must not be queued.
    assert env.book()["job_state"] == "discovered"


def test_source_change_marks_outdated(env):
    book = env.book()
    # A different archive at the same path changes size/hash.
    make_cbz(env.library / "Test Series - Ch. 001.cbz", marker=9)
    scan_once(env.settings, env.db)
    updated = env.db.get_book(book["id"])
    assert updated["source_sha256"] != book["source_sha256"]
    assert updated["job_state"] == "outdated"


def test_source_missing_keeps_output(env):
    book = env.book()
    env.db.enqueue(book["id"])
    process_next(env.settings, env.db, "test")
    book = env.db.get_book(book["id"])
    output = env.settings.output_dir / book["output_relpath"]
    (env.library / book["relative_path"]).unlink()
    scan_once(env.settings, env.db)
    book = env.db.get_book(book["id"])
    assert book["availability"] == "missing"
    assert book["job_state"] == "source_missing"
    assert output.is_file()


def test_move_preserves_book_and_output(env):
    book = env.book()
    env.db.enqueue(book["id"])
    process_next(env.settings, env.db, "test")
    old = env.library / "Test Series - Ch. 001.cbz"
    new = env.library / "Renamed Series - Ch. 001.cbz"
    book = env.db.get_book(book["id"])
    old.rename(new)
    summary = scan_once(env.settings, env.db)
    assert summary.moved_books == 1
    moved = env.db.get_book(book["id"])
    assert moved["relative_path"] == "Renamed Series - Ch. 001.cbz"
    assert moved["availability"] == "present"
    assert moved["output_relpath"] == book["output_relpath"]


def test_two_libraries_same_filename_are_namespaced(tmp_path):
    root = tmp_path / "multi"
    a = root / "a"; b = root / "b"
    for d in (a, b, root / "out", root / "meta", root / "work", root / "config"):
        d.mkdir(parents=True)
    make_cbz(a / "Same Name.cbz", marker=1)
    make_cbz(b / "Same Name.cbz", marker=2)
    settings = __import__("panelforge.service.settings", fromlist=["ServiceSettings"]).ServiceSettings(
        config_dir=root / "config", output_dir=root / "out",
        metadata_dir=root / "meta", work_dir=root / "work",
        libraries=[LibraryConfig("manga", a, "rtl", "manual"),
                   LibraryConfig("comics", b, "ltr", "manual")],
        min_file_age_seconds=0, stability_seconds=0,
    )
    settings.ensure_dirs(); settings.save()
    db = Database(settings.db_path); db.migrate()
    scan_once(settings, db)
    books = db.list_books(limit=10)
    assert len(books) == 2
    for book in books:
        db.enqueue(book["id"])
        assert process_next(settings, db, "test")["state"] in {"completed", "completed_with_warnings"}
    books = db.list_books(limit=10)
    rels = {b["output_relpath"] for b in books}
    assert len(rels) == 2
    assert all("/" in rel for rel in rels)


def test_scan_refreshes_mangarr_membership_when_automation_is_manual(env, monkeypatch):
    from panelforge.organization.mangarr import MangarrData
    from panelforge.service import scanner

    env.settings.metadata.enabled = True
    env.settings.metadata.mangarr_url = "http://mangarr:3000"
    env.settings.metadata.mangarr_api_key = "key"
    seen = {}

    def fake_refresh(settings, db, series_names, **kwargs):
        seen["refresh"] = kwargs.get("refresh")
        seen["series"] = set(series_names)
        return MangarrData("ok")

    monkeypatch.setattr(scanner, "load_series_details", fake_refresh)
    scanner.scan_once(env.settings, env.db)
    assert seen["refresh"] is True
    assert "Test Series" in seen["series"]
