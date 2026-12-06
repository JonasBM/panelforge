from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from panelforge.service.api import create_app
from panelforge.service.db import Database
from panelforge.service.settings import LibraryConfig, ServiceSettings
from tests.service.auth_utils import login


def _add_book(env, relative: str, series: str, *, volume: str = "",
              chapter: str = "", pages: int = 10) -> int:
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
    return book_id


def test_library_page_renders_for_empty_library(tmp_path: Path):
    root = tmp_path / "empty"
    for name in ("config", "books", "metadata", "work", "library"):
        (root / name).mkdir(parents=True)
    settings = ServiceSettings(
        config_dir=root / "config",
        output_dir=root / "books",
        metadata_dir=root / "metadata",
        work_dir=root / "work",
        libraries=[LibraryConfig("manga", root / "library", "rtl", "manual")],
    )
    settings.save()
    db = Database(settings.db_path)
    db.migrate()
    db.sync_libraries(settings.libraries)
    with TestClient(create_app(settings, start_services=False)) as client:
        login(client, settings)
        response = client.get("/library")
        assert response.status_code == 200
        assert "Library" in response.text
        assert "No series match this view" in response.text
        plan = client.get("/plan", follow_redirects=False)
        assert plan.status_code == 303
        assert plan.headers["location"].startswith("/library")


def test_library_series_shows_publications_sources_and_exceptions(env):
    _add_book(env, "Supp/Supp - Vol. 01.cbz", "Supp", volume="01", pages=20)
    _add_book(env, "Supp/Supp - Ch. 001.cbz", "Supp", volume="01", chapter="001", pages=8)
    _add_book(env, "Virtual/Virtual - Vol. 01 - Ch. 001.cbz", "Virtual",
              volume="01", chapter="001", pages=7)
    _add_book(env, "Virtual/Virtual - Vol. 01 - Ch. 002.cbz", "Virtual",
              volume="01", chapter="002", pages=9)
    _add_book(env, "Ambig/Ambig - Ch. 001.cbz", "Ambig", chapter="001", pages=6)

    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        library = client.get("/library")
        assert library.status_code == 200
        assert "Supp" in library.text
        assert "Virtual" in library.text
        assert "Ambig" in library.text

        supp = client.get("/library/series/manga/Supp")
        assert supp.status_code == 200
        assert "Publications" in supp.text
        assert "Vol. 01" in supp.text
        sources = client.get("/library/series/manga/Supp?tab=sources")
        assert sources.status_code == 200
        assert "Supp - Ch. 001.cbz" in sources.text
        assert "overlaps existing physical volume" in sources.text
        # Suppressed sources have no ordinary conversion action.
        assert "/convert" not in sources.text

        virt = client.get("/library/series/manga/Virtual")
        assert virt.status_code == 200
        assert "virtual volume" in virt.text

        ambig = client.get("/library/series/manga/Ambig?tab=exceptions")
        assert ambig.status_code == 200
        assert "volume assignment unknown" in ambig.text

        plan_json = client.get("/api/plan").json()
        blocked = next(
            item for item in plan_json["items"]
            if item["series"] == "Ambig" and not item["ready"]
        )
        queue = client.post(
            "/api/plan/queue",
            json={"confirm": True, "logical_ids": [blocked["logical_id"]]},
        )
        assert queue.status_code == 400


def test_library_navigation_has_no_queue_or_commit_side_effects(env):
    _add_book(env, "Effect/Effect - Vol. 01.cbz", "Effect", volume="01")
    before_jobs = env.db.count_jobs()
    before_logical = len(env.db.list_logical_books())
    before_suppressed = len(env.db.list_source_suppressions())
    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        for path in ("/library", "/library/series/manga/Effect",
                     "/library?state=exceptions"):
            assert client.get(path).status_code == 200
    assert env.db.count_jobs() == before_jobs
    assert len(env.db.list_logical_books()) == before_logical
    assert len(env.db.list_source_suppressions()) == before_suppressed
