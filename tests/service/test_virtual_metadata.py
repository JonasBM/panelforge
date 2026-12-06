from __future__ import annotations

import hashlib

from panelforge.metadata.cache import MetadataCache
from panelforge.metadata.opf import build_opf
from panelforge.organization.identity import LogicalIdentity
from panelforge.service.worker import _resolve_virtual_metadata


def _virtual_book(env, *, edition: str = ""):
    rel = "Hunter x Hunter/Vol. 38 [en].pfvirtual"
    book_id, _, _ = env.db.upsert_book({
        "library_id": env.settings.libraries[0].id,
        "relative_path": rel,
        "source_size": 57442688,
        "source_mtime_ns": 1,
        "source_sha256": hashlib.sha256(rel.encode()).hexdigest(),
        "series": "Hunter x Hunter",
        "volume": "38",
        "chapter": "",
        "title": "Hunter x Hunter Vol. 38",
        "direction": "rtl",
        "page_count": 189,
    })
    identity = LogicalIdentity(
        series="Hunter x Hunter", edition=edition, language="en", volume="38"
    )
    env.db.upsert_logical_book(
        book_id, logical_id=identity.logical_id, source_kind="virtual",
        edition=edition, language="en", publication_type="manga",
        plan={
            "title": "Hunter x Hunter Vol. 38",
            "series": "Hunter x Hunter",
            "edition": edition,
            "language": "en",
            "volume": "38",
            "chapter": "",
            "chapter_kind": "none",
        },
    )
    return env.db.get_book(book_id)


def _seed_provider_cache(settings, *, anilist: bool = False) -> None:
    settings.metadata.enabled = True
    settings.metadata.mangarr_url = "http://mangarr.invalid"
    settings.metadata.mangarr_api_key = "secret"
    settings.metadata.allow_anilist = anilist
    settings.metadata.allow_mangaupdates = True
    cache = MetadataCache(settings.metadata_cache_path)
    cache.set("mangarr", "series-list", [{
        "id": 2,
        "title": "Hunter x Hunter",
        "folder_name": "Hunter x Hunter",
        "anilist_id": 123,
        "mangaupdates_id": 456,
    }], ttl_seconds=3600)
    cache.set("mangarr", "series:2", {
        "id": 2,
        "title": "Hunter x Hunter",
        "folder_name": "Hunter x Hunter",
        "anilist_id": 123,
        "mangaupdates_id": 456,
        "description": "Series description",
        "year": 1998,
        "genres": "Action,Adventure",
        "total_volumes": 39,
        "chapters": [{"number": float(n), "volume": 38, "title": ""}
                     for n in range(391, 401)],
    }, ttl_seconds=3600)
    cache.set("mangaupdates", "series:456", {
        "series_id": 456,
        "title": "Hunter x Hunter",
        "authors": [{"name": "Yoshihiro Togashi"}],
        "genres": [{"genre": "Action"}],
        "year": "1998",
        "description": "Series description",
        "associated": [],
    }, ttl_seconds=3600)


def test_virtual_metadata_uses_shared_resolution_pipeline(env):
    _seed_provider_cache(env.settings)
    book = _virtual_book(env, edition="official")
    metadata, warnings = _resolve_virtual_metadata(env.settings, env.db, book, 189)

    assert metadata.title == "Hunter x Hunter Vol. 38"
    assert metadata.series == "Hunter x Hunter"
    assert metadata.volume == "38"
    assert metadata.volume_sort == 38.0
    assert metadata.edition == "official"
    assert metadata.authors == ["Yoshihiro Togashi"]
    assert metadata.language == "en"
    assert metadata.external_ids.mangarr == "2"
    assert metadata.external_ids.mangaupdates == "456"
    assert warnings == []

    opf = build_opf(
        metadata, source_sha256=book["source_sha256"],
        cover_filename="Vol. 38 [en].cover.jpg",
        cover_media_type="image/jpeg", logical_id="logical-test",
    ).decode()
    assert "Yoshihiro Togashi" in opf
    assert "calibre:series_index" in opf and 'content="38"' in opf
    assert "PANELFORGE-EDITION" in opf and "official" in opf
    assert "PANELFORGE-VOLUME" in opf and ">38<" in opf
    assert "<dc:language>en</dc:language>" in opf


def test_virtual_metadata_does_not_let_chapter_override_volume_identity(env):
    _seed_provider_cache(env.settings)
    book = _virtual_book(env)
    # Simulate stale/chapter-level metadata on the virtual book.
    env.db.upsert_book_metadata(int(book["id"]), {
        "fields": {
            "title": {"value": "Chapter 391", "source": "filename"},
            "series": {"value": "Hunter x Hunter", "source": "filename"},
            "volume": {"value": "391", "source": "filename"},
            "chapter": {"value": "0391", "source": "filename"},
            "authors": {"value": ["Wrong Author"], "source": "filename"},
            "language": {"value": "", "source": "empty"},
        },
        "external_ids": {},
    })
    metadata, _warnings = _resolve_virtual_metadata(env.settings, env.db, book, 189)
    assert metadata.title == "Hunter x Hunter Vol. 38"
    assert metadata.volume == "38"
    assert metadata.chapter == ""
    assert metadata.authors == ["Yoshihiro Togashi"]
