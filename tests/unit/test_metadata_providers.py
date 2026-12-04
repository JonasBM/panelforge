from __future__ import annotations

from pathlib import Path

from panelforge.metadata.cache import MetadataCache
from panelforge.metadata.providers.anilist import AniListClient
from panelforge.metadata.providers.mangarr import MangarrClient
from panelforge.metadata.providers.mangaupdates import MangaUpdatesClient


def test_mangarr_matches_folder_and_uses_api_key(monkeypatch, tmp_path: Path):
    client = MangarrClient("http://mangarr:3000", "secret-key")
    cache = MetadataCache(tmp_path / "cache.db")
    calls = []

    def fake_get(path):
        calls.append(path)
        if path == "/series":
            return [
                {"id": 12, "folder_name": "Fullmetal Alchemist",
                 "title": "Hagane no Renkinjutsushi",
                 "english_title": "Fullmetal Alchemist",
                 "alt_titles": "", "anilist_id": 30025,
                 "mangaupdates_id": 19001585632},
            ]
        if path == "/series/12":
            return {"id": 12, "title": "Fullmetal Alchemist", "chapters": []}
        raise AssertionError(path)

    monkeypatch.setattr(client, "_get", fake_get)
    match = client.match(
        folder="Fullmetal Alchemist", series_title="Fullmetal Alchemist",
        title="Fullmetal Alchemist - Vol. 06", volume="06", chapter="",
        cache=cache,
    )
    assert match is not None and match.series["id"] == 12
    assert calls == ["/series"]


def test_provider_metadata_maps_authors_and_ids():
    mu = MangaUpdatesClient._to_metadata({
        "series_id": 19001585632, "title": "Hagane no Renkinjutsushi",
        "associated": [{"title": "Fullmetal Alchemist"}],
        "authors": [{"name": "ARAKAWA Hiromu"}],
        "genres": [{"genre": "Action"}], "year": "2001",
        "description": "desc",
    })
    assert mu.authors == ["ARAKAWA Hiromu"]
    assert mu.external_ids.mangaupdates == "19001585632"
    assert mu.year == 2001

    ani = AniListClient._to_metadata({
        "id": 30025, "idMal": 25,
        "title": {"english": "Fullmetal Alchemist"},
        "description": "desc", "genres": ["Action"],
        "startDate": {"year": 2001},
    })
    assert ani.external_ids.anilist == "30025"
    assert ani.authors == []
