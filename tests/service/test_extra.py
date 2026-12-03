from __future__ import annotations

import os
import time

from panelforge.service.db import Database
from panelforge.service.publication import cleanup_work
from panelforge.service.scanner import scan_once
from panelforge.service.settings import LibraryConfig, ServiceSettings
from panelforge.service.worker import process_next
from tests.service.conftest import make_cbz


def _settings(root, library, **kwargs):
    kwargs.setdefault("min_file_age_seconds", 0)
    kwargs.setdefault("stability_seconds", 0)
    settings = ServiceSettings(
        config_dir=root / "config", output_dir=root / "output",
        metadata_dir=root / "metadata", work_dir=root / "work",
        libraries=[LibraryConfig("manga", library, "rtl", "manual")],
        **kwargs,
    )
    settings.ensure_dirs(); settings.save()
    db = Database(settings.db_path); db.migrate()
    return settings, db


def test_recursive_discovery_and_duplicate_scan(tmp_path):
    root = tmp_path / "recursive"
    library = root / "lib"
    for d in (library / "Series", library / "Series" / "Volume 1",
              root / "output", root / "metadata", root / "work", root / "config"):
        d.mkdir(parents=True)
    make_cbz(library / "Series" / "Volume 1" / "Ch. 001.cbz")
    settings, db = _settings(root, library)
    first = scan_once(settings, db)
    second = scan_once(settings, db)
    assert first.new_books == 1
    assert second.new_books == 0
    assert len(db.list_books()) == 1
    assert db.list_books()[0]["relative_path"] == "Series/Volume 1/Ch. 001.cbz"


def test_unstable_new_file_is_skipped(tmp_path):
    root = tmp_path / "unstable"
    library = root / "lib"
    for d in (library, root / "output", root / "metadata", root / "work", root / "config"):
        d.mkdir(parents=True)
    make_cbz(library / "Ch. 001.cbz")
    settings, db = _settings(root, library, min_file_age_seconds=3600)
    summary = scan_once(settings, db)
    assert summary.unstable_skipped == 1
    assert db.list_books() == []


def test_retry_limit(env):
    book = env.db.list_books()[0]
    job_id, _ = env.db.enqueue(book["id"], max_attempts=1)
    env.db.claim_next("test")
    assert env.db.fail_job(job_id, "boom", retryable=True) == "failed"
    assert env.db.get_job(job_id)["attempts"] == 1


def test_read_only_source_is_safe(env):
    book = env.db.list_books()[0]
    path = env.library / book["relative_path"]
    path.chmod(0o444)
    env.library.chmod(0o555)
    try:
        env.db.enqueue(book["id"])
        result = process_next(env.settings, env.db, "test")
        assert result["state"] in {"completed", "completed_with_warnings"}
        assert path.exists()
    finally:
        env.library.chmod(0o755)
        path.chmod(0o644)


def test_unchanged_completed_book_not_requeued(env):
    book = env.db.list_books()[0]
    env.db.enqueue(book["id"])
    process_next(env.settings, env.db, "test")
    env.settings.automation_enabled = True
    env.settings.libraries[0].automation = "auto"
    summary = scan_once(env.settings, env.db)
    assert summary.queued == 0
    assert env.db.get_book(book["id"])["job_state"] in {
        "completed", "completed_with_warnings"
    }


def test_failed_republish_preserves_last_output(env, monkeypatch):
    book = env.db.list_books()[0]
    env.db.enqueue(book["id"])
    assert process_next(env.settings, env.db, "test")["state"] in {
        "completed", "completed_with_warnings"
    }
    book = env.db.get_book(book["id"])
    output = env.settings.output_dir / book["output_relpath"]
    before = output.read_bytes()

    from panelforge.service import worker

    def fail_publish(*_args, **_kwargs):
        raise OSError("simulated disk full")

    monkeypatch.setattr(worker, "publish", fail_publish)
    env.db.enqueue(book["id"])
    result = process_next(env.settings, env.db, "test")
    assert result["state"] in {"queued", "failed"}
    assert output.read_bytes() == before


def test_work_cleanup(tmp_path):
    root = tmp_path / "cleanup"
    library = root / "lib"; library.mkdir(parents=True)
    for d in (root / "output", root / "metadata", root / "work", root / "config"):
        d.mkdir(parents=True)
    settings, _db = _settings(root, library, work_retention_hours=0)
    old = settings.work_dir / "jobs" / "job-1"
    old.mkdir(parents=True)
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    assert cleanup_work(settings) == 1
    assert not old.exists()
