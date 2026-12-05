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


def test_plan_page_renders_for_empty_library(tmp_path: Path):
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
        response = client.get("/plan")
        assert response.status_code == 200
        assert "Manga organization plan" in response.text
        assert "Queue selected" in response.text or "Writes are disabled" in response.text


def test_plan_page_renders_physical_virtual_suppressed_and_ambiguous(env):
    # Physical volume plus an overlapping chapter.
    _add_book(env, "Supp/Supp - Vol. 01.cbz", "Supp",
              volume="01", pages=20)
    _add_book(env, "Supp/Supp - Ch. 001.cbz", "Supp",
              volume="01", chapter="001", pages=8)
    # Two chapters that assemble into a virtual volume.
    _add_book(env, "Virtual/Virtual - Ch. 001.cbz", "Virtual",
              volume="01", chapter="001", pages=7)
    _add_book(env, "Virtual/Virtual - Ch. 002.cbz", "Virtual",
              volume="01", chapter="002", pages=9)
    # A chapter with no volume mapping is ambiguous.
    _add_book(env, "Ambig/Ambig - Ch. 001.cbz", "Ambig",
              chapter="001", pages=6)

    with TestClient(create_app(env.settings, start_services=False)) as client:
        login(client, env.settings)
        response = client.get("/plan")
        assert response.status_code == 200, response.text
        html = response.text
        assert "Manga organization plan" in html
        assert "Supp" in html
        assert "Virtual" in html
        assert "Ambig" in html
        assert "Suppressed overlaps" in html
        assert "volume assignment unknown" in html
        assert 'name="logical_id"' in html
        assert "ambig" in html.casefold()

        ambiguous = client.get("/plan?status=ambiguous")
        assert ambiguous.status_code == 200
        assert "Ambig" in ambiguous.text
        assert "Volume / chapter" in ambiguous.text

        filtered = client.get("/plan?series=Virtual")
        assert filtered.status_code == 200
        assert "Virtual" in filtered.text
        assert 'value="Virtual" selected' in filtered.text

        plan_json = client.get("/api/plan").json()
        blocked = next(
            item for item in plan_json["items"]
            if item["series"] == "Ambig" and not item["ready"]
        )
        queue = client.post(
            "/ui/plan/queue",
            data={
                "confirm": "on",
                "logical_id": blocked["logical_id"],
            },
            follow_redirects=False,
        )
        assert queue.status_code == 303
        assert "plan+selection+not+ready" in queue.headers["location"]

        api_queue = client.post("/api/plan/queue", json={
            "confirm": True,
            "logical_ids": [blocked["logical_id"]],
        })
        assert api_queue.status_code == 400
