from __future__ import annotations

import json

from panelforge.organization.planner import build_plan, commit_plan
from panelforge.service import worker
from panelforge.service.scanner import scan_once
from tests.conftest import make_archive
from tests.service.test_virtual_metadata import _seed_provider_cache


def _prepare_virtual(env):
    folder = env.library / "Hunter x Hunter"
    folder.mkdir(parents=True, exist_ok=True)
    make_archive(env.library, name="Hunter x Hunter/Vol. 38 - Ch. 391.cbz",
                 comicinfo=False, pages=2)
    make_archive(env.library, name="Hunter x Hunter/Vol. 38 - Ch. 392.cbz",
                 comicinfo=False, pages=2)
    scan_once(env.settings, env.db)
    plan = build_plan(env.settings, env.db)
    item = next(item for item in plan.items
                if item.kind == "virtual_volume"
                and item.identity.series == "Hunter x Hunter")
    book_id = commit_plan(env.settings, env.db, plan, [item.logical_id])[0]
    return env.db.get_book(book_id)


def test_virtual_review_block_then_cached_reexport_and_cwa(env, monkeypatch):
    _seed_provider_cache(env.settings)
    env.settings.review_policy = "require"
    env.settings.cwa.enabled = True
    env.settings.cwa.exchange_dir = env.root / "exchange"
    env.settings.cwa.exchange_dir.mkdir(exist_ok=True)
    env.settings.save()
    book = _prepare_virtual(env)

    submitted: list[int] = []

    def fake_submit(*_args, **_kwargs):
        submitted.append(1)
        return {"status": "submitted", "request_id": "test"}

    monkeypatch.setattr(worker.cwa, "submit_book", fake_submit)

    def force_review(panel_set, _report):
        page = panel_set.pages[0]
        page.review_required = True
        page.review_severity = "review"
        page.review_reasons = ["forced_rc13_review"]

    monkeypatch.setattr(worker, "reconcile_after_framing", force_review)
    env.db.enqueue(book["id"])
    first = worker.process_next(env.settings, env.db, "test")
    assert first["state"] == "needs_review"
    stored = env.db.get_book(book["id"])
    assert stored["job_state"] == "needs_review"
    assert not stored["output_relpath"]
    assert submitted == []
    events = env.db.events(limit=50)
    assert any(e["event"] == "review_blocked" for e in events)
    assert not any(e["event"] == "published" for e in events)
    metadata_path = env.settings.metadata_dir / stored["metadata_relpath"] / "manifest.json"
    manifest = json.loads(metadata_path.read_text())
    assert manifest["status"] == "needs_review"
    assert manifest["output_relpath"] == ""

    # Change publication policy and framing only. Detection cache must remain.
    env.settings.review_policy = "warn"
    env.settings.framing = "legacy"
    env.settings.save()

    def fail_detect(*_args, **_kwargs):
        raise AssertionError("virtual re-export must not rerun detection")

    monkeypatch.setattr(worker, "_detect", fail_detect)
    env.db.enqueue(book["id"])
    second = worker.process_next(env.settings, env.db, "test")
    assert second["state"] in {"completed", "completed_with_warnings"}
    stored = env.db.get_book(book["id"])
    assert stored["output_relpath"]
    output = env.settings.output_dir / stored["output_relpath"]
    assert output.is_file() and output.stat().st_size > 0
    opf = output.with_suffix(".opf").read_text()
    cover = next(output.with_name(output.stem + f".cover.{ext}")
                 for ext in ("jpg", "png", "gif", "webp")
                 if output.with_name(output.stem + f".cover.{ext}").is_file())
    assert cover.is_file()
    assert "Yoshihiro Togashi" in opf
    assert "calibre:series_index" in opf and 'content="38"' in opf
    assert "<dc:language>en</dc:language>" in opf
    assert "PANELFORGE-LOGICAL" in opf
    assert len(submitted) == 1
    assert "virtual cache unavailable" not in " ".join(second.get("warnings") or [])
