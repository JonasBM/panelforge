from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from panelforge.organization.identity import LogicalIdentity
from panelforge.organization.planner import Plan, PlanItem, PlanSource
from panelforge.service import publications
from panelforge.service.api import create_app
from panelforge.service.publications import (
    PublicationError,
    build_projection,
    queue_publications,
    validate_book_queue,
)
from tests.service.auth_utils import login


def _book(env, relative: str, series: str, *, volume: str = "", chapter: str = "",
          pages: int = 10, output: str = "") -> int:
    book_id, _, _ = env.db.upsert_book({
        "library_id": env.settings.libraries[0].id,
        "relative_path": relative,
        "source_size": 100,
        "source_mtime_ns": 1,
        "source_sha256": hashlib.sha256(relative.encode()).hexdigest(),
        "series": series,
        "volume": volume,
        "chapter": chapter,
        "title": relative,
        "direction": "rtl",
        "page_count": pages,
    })
    if output:
        target = env.settings.output_dir / output
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"KFX" * 100)
        env.db.record_publication(
            book_id, job_id=None, review_required=False, review_reasons=[],
            output_relpath=output, output_sha256=hashlib.sha256(b"KFX" * 100).hexdigest(),
            output_size=300, metadata_relpath="", detector_version="test",
            exporter_version="test", page_count=pages,
        )
    return book_id


def _source(env, book_id: int) -> PlanSource:
    book = env.db.get_book(book_id)
    return PlanSource(
        book_id=book_id, library_id=book["library_id"],
        relative_path=book["relative_path"], source_sha256=book["source_sha256"],
        source_size=book["source_size"], page_count=book["page_count"],
        direction=book["direction"], volume=book["volume"] or "",
        chapter=book["chapter"] or "", title=book["title"] or "",
    )


def _manual_plan(env, series: str, volume: str, source_ids: list[int],
                 physical: dict[int, str] | None = None) -> Plan:
    plan = Plan()
    for book_id, v in (physical or {}).items():
        plan.items.append(PlanItem(
            identity=LogicalIdentity(series=series, volume=v),
            kind="volume", sources=[_source(env, book_id)],
            title=f"{series} Vol. {v}", direction="rtl",
            membership_status="physical",
        ))
    plan.items.append(PlanItem(
        identity=LogicalIdentity(series=series, volume=volume),
        kind="virtual_volume",
        sources=[_source(env, book_id) for book_id in source_ids],
        title=f"{series} Vol. {volume}", direction="rtl", ready=True,
        complete=True, membership_status="complete",
    ))
    return plan


def test_series_library_shows_physical_and_unconverted_virtual(env, monkeypatch):
    physical_id = _book(env, "Both/Both - Vol. 01.cbz", "Both", volume="01", pages=20)
    chapter_a = _book(env, "Both/Both - Ch. 001.cbz", "Both", volume="02",
                      chapter="001", pages=8)
    chapter_b = _book(env, "Both/Both - Ch. 002.cbz", "Both", volume="02",
                      chapter="002", pages=9)
    plan = _manual_plan(env, "Both", "02", [chapter_a, chapter_b],
                        physical={physical_id: "01"})
    monkeypatch.setattr(publications, "build_current_plan", lambda *_a, **_k: plan)
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        page = client.get("/library/series/manga/Both")
        assert page.status_code == 200
        assert "Vol. 01" in page.text
        assert "Vol. 02" in page.text
        assert "virtual volume" in page.text
        assert "physical volume" in page.text
        virtual = next(item for item in plan.items if item.kind == "virtual_volume")
        detail = client.get(f"/library/publications/{virtual.logical_id}")
        assert detail.status_code == 200
        assert "Both Vol. 02" in detail.text
        assert ">Convert<" in detail.text
        # Merely viewing the Library must not create the virtual book.
        assert env.db.find_book("manga", "Both/Vol. 02.pfvirtual") is None


def test_queue_publication_is_idempotent_and_commits_virtual(env):
    a = _book(env, "Assemble/Assemble - Vol. 01 - Ch. 001.cbz", "Assemble",
              volume="01", chapter="001", pages=8)
    b = _book(env, "Assemble/Assemble - Vol. 01 - Ch. 002.cbz", "Assemble",
              volume="01", chapter="002", pages=9)
    plan = _manual_plan(env, "Assemble", "01", [a, b])
    projection = build_projection(env.settings, env.db, plan=plan)
    virtual = next(item for item in projection.items if item["kind"] == "virtual_volume")
    first = queue_publications(
        env.settings, env.db, [virtual["logical_id"]], projection=projection
    )
    assert first["queued"] == 1
    virtual_book = env.db.find_book("manga", "Assemble/Vol. 01.pfvirtual")
    assert virtual_book is not None
    assert virtual_book["job_state"] == "queued"
    second = queue_publications(
        env.settings, env.db, [virtual["logical_id"]], projection=projection
    )
    assert second["queued"] == 0
    assert second["already_active"] == 1
    assert len(env.db.list_logical_books(source_kind="virtual")) == 1


def test_suppressed_source_is_rejected_by_every_ordinary_queue(env):
    _book(env, "Suppress/Suppress - Vol. 01.cbz", "Suppress", volume="01", pages=20)
    chapter_id = _book(env, "Suppress/Suppress - Ch. 001.cbz", "Suppress",
                       volume="01", chapter="001", pages=8)
    chapter = env.db.get_book(chapter_id)
    with pytest.raises(PublicationError, match="suppressed"):
        validate_book_queue(env.settings, env.db, chapter)
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        response = client.post(f"/api/books/{chapter_id}/convert")
        assert response.status_code == 400
        assert "suppressed" in response.json()["detail"]


def test_chapter_first_preference_is_persistent_and_used_by_planning(env):
    _book(env, "Mode/Mode - Vol. 01.cbz", "Mode", volume="01", pages=20)
    _book(env, "Mode/Mode - Vol. 01 - Ch. 001.cbz", "Mode", volume="01",
          chapter="001", pages=8)
    env.db.set_series_publication_mode("manga", "Mode", "chapter")
    assert env.db.get_series_publication_mode("manga", "Mode") == "chapter"
    plan = publications.build_current_plan(env.settings, env.db)
    kinds = {(item.identity.series, item.kind) for item in plan.items
             if item.identity.series == "Mode"}
    assert ("Mode", "chapter") in kinds


def test_changed_source_keeps_published_output_visible(env):
    book_id = _book(env, "Changed/Changed - Vol. 01.cbz", "Changed", volume="01",
                    pages=10, output="Changed/Changed - Vol. 01.kfx")
    identity = LogicalIdentity(series="Changed", volume="01")
    env.db.upsert_logical_book(
        book_id, logical_id=identity.logical_id, source_kind="archive",
        plan={"logical_id": identity.logical_id, "kind": "volume",
              "series": "Changed", "volume": "01", "title": "Changed Vol. 01",
              "sources": [{"book_id": book_id, "library_id": "manga",
                           "relative_path": "Changed/Changed - Vol. 01.cbz",
                           "source_sha256": "old-revision", "source_size": 1,
                           "page_count": 10}]},
    )
    projection = build_projection(env.settings, env.db)
    item = projection.by_id[identity.logical_id]
    assert item["source_changed"] is True
    assert item["revision_changed"] is True
    assert (env.settings.output_dir / "Changed/Changed - Vol. 01.kfx").is_file()
    # Automatic queueing does not replace a changed published revision.
    from panelforge.service.publications import queue_automatic
    assert queue_automatic(env.settings, env.db, new_ids=set(), changed_ids={book_id}) == 0


def test_library_pagination_and_compact_page_tab(env, monkeypatch):
    for index in range(35):
        _book(env, f"Series {index:02d}/Series {index:02d} - Vol. 01.cbz",
              f"Series {index:02d}", volume="01", pages=4)
    book_id = _book(env, "Big/Big - Vol. 01.cbz", "Big", volume="01", pages=189)
    meta_rel = "manga/Big/Vol. 01"
    meta_dir = env.settings.metadata_dir / meta_rel
    meta_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    for index in range(189):
        pages.append({
            "index": index, "source_name": f"p{index+1:03d}.png",
            "width": 700, "height": 1100, "reading_direction": "rtl",
            "is_spread": False,
            "panels": [{"id": f"p{index+1:03d}-001", "ordinal": 1,
                        "source": {"x": .1, "y": .1, "w": .8, "h": .8},
                        "viewport": {"x": .1, "y": .1, "w": .8, "h": .8},
                        "window": {"x": .1, "y": .1, "w": .8, "h": .8},
                        "image": {"x": -.125, "y": -.125, "w": 1.25, "h": 1.25}}],
            "review": {"required": index == 150, "severity": "review" if index == 150 else "none",
                       "reasons": ["possible_missed_panels"] if index == 150 else []},
        })
    (meta_dir / "panels.json").write_text(json.dumps({
        "schema": "panelforge.panels", "version": 1,
        "book": {"title": "Big", "reading_direction": "rtl"}, "pages": pages,
        "warnings": [],
    }), encoding="utf-8")
    with env.db.transaction() as conn:
        conn.execute("UPDATE books SET metadata_relpath=?, page_count=189 WHERE id=?",
                     (meta_rel, book_id))
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        first = client.get("/library?per_page=10&page=1")
        second = client.get("/library?per_page=10&page=2")
        assert first.status_code == second.status_code == 200
        assert "Page 1 of 4" in first.text
        assert "Page 2 of 4" in second.text
        summary = client.get(f"/books/{book_id}")
        assert summary.status_code == 200
        assert "Page 189" not in summary.text
        page_tab = client.get(f"/books/{book_id}?tab=pages&page=8")
        assert page_tab.status_code == 200
        assert "Page 189" not in page_tab.text  # page 8 is rows 176-189, no page 189? it is page 189
        assert "Preview" in page_tab.text
        first_page_tab = client.get(f"/books/{book_id}?tab=pages&page=1")
        assert "Page 1" in first_page_tab.text


def test_concurrent_queue_requests_do_not_duplicate_jobs(env):
    from concurrent.futures import ThreadPoolExecutor
    _book(env, "Concurrent/Concurrent - Vol. 01.cbz", "Concurrent", volume="01")
    plan = publications.build_current_plan(env.settings, env.db)
    volume = next(item for item in plan.items if item.identity.series == "Concurrent")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(
            lambda _: queue_publications(env.settings, env.db, [volume.logical_id]),
            range(4),
        ))
    assert sum(result["queued"] for result in results) == 1
    assert sum(result["already_active"] for result in results) == 3
    assert len(env.db.list_jobs(state="queued")) == 1


def test_publication_header_shows_confirmed_cwa_record(env):
    book_id = _book(env, "Delivered/Delivered - Vol. 01.cbz", "Delivered",
                    volume="01", output="Delivered/Delivered - Vol. 01.kfx")
    env.db.upsert_cwa_handoff(
        book_id, kfx_sha256="sha-delivered", ingest_name="delivered.kfx",
        sidecar_name=".panelforge/requests/delivered.json",
    )
    env.db.mark_cwa_confirmed(book_id, cwa_book_id=4242)
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        page = client.get(f"/books/{book_id}")
        assert page.status_code == 200
        assert "Delivered" in page.text
        assert "4242" in page.text


def test_library_bulk_queue_and_zip_download(env):
    ready_id = _book(env, "Bulk/Bulk - Vol. 01.cbz", "Bulk", volume="01")
    published_id = _book(env, "Bulk/Bulk - Vol. 02.cbz", "Bulk", volume="02",
                         output="Bulk/Bulk - Vol. 02.kfx")
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        plan = client.get("/api/plan").json()
        ready = next(item for item in plan["items"] if item["series"] == "Bulk"
                     and item["volume"] == "01")
        response = client.post("/ui/library/bulk", data={
            "bulk_action": "queue",
            "logical_id": ready["logical_id"],
            "return_to": "/library/series/manga/Bulk",
        }, follow_redirects=False)
        assert response.status_code == 303
        assert env.db.get_book(ready_id)["job_state"] == "queued"

        projection = build_projection(env.settings, env.db)
        published = next(item for item in projection.items
                         if item["book_id"] == published_id)
        download = client.post("/ui/library/bulk", data={
            "bulk_action": "download",
            "logical_id": published["logical_id"],
            "return_to": "/library/series/manga/Bulk",
        })
        assert download.status_code == 200
        assert download.headers["content-type"] == "application/zip"
        assert download.content[:2] == b"PK"


def test_bulk_scope_all_queues_every_eligible_publication(env):
    for index in range(3):
        _book(env, f"BulkScope/BulkScope - Vol. {index + 1:03d}.cbz", "BulkScope",
              volume=f"{index + 1:03d}")
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        response = client.post("/ui/library/bulk", data={
            "bulk_action": "queue",
            "scope": "all",
            "library_id": "manga",
            "series": "BulkScope",
            "state": "all",
            "q": "",
            "return_to": "/library/series/manga/BulkScope",
        }, follow_redirects=False)
        assert response.status_code == 303
        assert "3+publications+queued" in response.headers["location"]
    assert len(env.db.list_jobs(state="queued")) == 3


def test_publication_action_hierarchy_and_cache_only_provider(env):
    _book(env, "Actions/Actions - Vol. 01.cbz", "Actions", volume="01")
    published_id = _book(env, "Actions/Actions - Vol. 02.cbz", "Actions", volume="02",
                         output="Actions/Actions - Vol. 02.kfx")
    blocked_id = _book(env, "Actions/Actions - Vol. 03.cbz", "Actions", volume="03",
                       output="Actions/Actions - Vol. 03.kfx")
    with env.db.transaction() as conn:
        conn.execute("UPDATE books SET review_required=1, review_reasons=? WHERE id=?",
                     ('["possible_missed_panels"]', blocked_id))
    env.settings.metadata.enabled = True
    env.settings.metadata.mangarr_url = "http://mangarr.example.invalid"
    env.settings.metadata.mangarr_api_key = "test"
    cache_path = env.settings.metadata_cache_path
    assert cache_path.exists() is False
    projection = build_projection(env.settings, env.db, cache_only=True)
    ready = next(item for item in projection.items
                 if item["series"] == "Actions" and item["volume"] == "01")
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        page = client.get(f"/library/publications/{ready['logical_id']}")
        assert page.status_code == 200
        assert ">Convert<" in page.text
        assert cache_path.exists() is False
        published = client.get(f"/books/{published_id}")
        assert ">Download KFX<" in published.text
        assert ">Re-export<" in published.text
        blocked = client.get(f"/books/{blocked_id}")
        assert ">Review pages<" in blocked.text
        # Blocking review is the primary action even though a download exists.
        assert blocked.text.index(">Review pages<") < blocked.text.index(">Download KFX<")


def test_series_publications_sort_numerically_without_series_covers(env):
    _book(env, "Numeric/Numeric - Vol. 10.cbz", "Numeric", volume="10")
    _book(env, "Numeric/Numeric - Vol. 2.cbz", "Numeric", volume="2")
    projection = build_projection(env.settings, env.db, cache_only=True)
    row = next(row for row in projection.series_rows if row["series"] == "Numeric")
    assert "cover_url" not in row
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        page = client.get("/library/series/manga/Numeric")
        assert page.status_code == 200
        assert page.text.index(">Vol. 2<") < page.text.index(">Vol. 10<")


def test_displayed_actions_match_backend_eligibility(env):
    from panelforge.service.publications import action_eligible

    _book(env, "Eligible/Eligible - Vol. 01.cbz", "Eligible", volume="01")
    _book(env, "Eligible/Eligible - Vol. 02.cbz", "Eligible", volume="02",
          output="Eligible/Eligible - Vol. 02.kfx")
    _book(env, "Eligible/Eligible - Ch. 001.cbz", "Eligible", volume="01",
          chapter="001")
    projection = build_projection(env.settings, env.db, cache_only=True)
    assert projection.items
    for item in projection.items:
        assert item["can_queue"] is action_eligible(item, "queue")
        assert item["can_reexport"] is action_eligible(item, "reexport")
        assert item["can_redetect"] is action_eligible(item, "redetect")
        assert item["can_download"] is action_eligible(item, "download")
        if item["suppressed"]:
            assert item["can_queue"] is False
            assert item["can_reexport"] is False
            assert item["can_redetect"] is False


def test_publication_header_simplifies_repeated_series_titles(env):
    book_id = _book(env, "Titles/Titles - Vol. 01.cbz", "Titles", volume="01")
    with env.db.transaction() as conn:
        conn.execute("UPDATE books SET title=? WHERE id=?",
                     ("Titles Vol. 01", book_id))
    projection = build_projection(env.settings, env.db, cache_only=True)
    item = next(item for item in projection.items if item["book_id"] == book_id)
    assert item["display_label"] == "Vol. 01"
    assert item["header_title"] == "Vol. 01"


def test_series_page_exposes_collapsible_filters_and_action_counts(env):
    _book(env, "Counts/Counts - Vol. 01.cbz", "Counts", volume="01")
    _book(env, "Counts/Counts - Vol. 02.cbz", "Counts", volume="02",
          output="Counts/Counts - Vol. 02.kfx")
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        page = client.get("/library/series/manga/Counts")
        assert page.status_code == 200
        assert 'class="filters-drawer"' in page.text
        assert 'data-action-count="queue"' in page.text
        assert 'data-action-count="reexport"' in page.text
        assert 'data-action-count="download"' in page.text
