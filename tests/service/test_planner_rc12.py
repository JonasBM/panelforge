from __future__ import annotations

import hashlib

from panelforge.metadata.filenames import normalize_series_key
from panelforge.organization.identity import canonical_chapter, canonical_volume
from panelforge.organization.mangarr import MangarrData
from panelforge.organization.planner import build_plan


def _add(env, relative: str, series: str, *, volume: str = "",
         chapter: str = "", pages: int = 10, chapter_kind: str | None = None,
         title: str | None = None) -> int:
    book_id, _, _ = env.db.upsert_book({
        "library_id": env.settings.libraries[0].id,
        "relative_path": relative,
        "source_size": 100,
        "source_mtime_ns": 1,
        "source_sha256": hashlib.sha256(relative.encode()).hexdigest(),
        "series": series,
        "volume": volume,
        "chapter": chapter,
        "title": title or relative,
        "direction": "rtl",
        "page_count": pages,
    })
    if chapter_kind:
        env.db.upsert_book_metadata(book_id, {
            "chapter_kind": chapter_kind,
            "fields": {},
        })
    return book_id


def _detail(title: str, total_volumes: int, chapters: list[dict]) -> MangarrData:
    detail = {
        "title": title,
        "total_volumes": total_volumes,
        "status": "releasing",
        "chapters": chapters,
    }
    key = normalize_series_key(title)
    return MangarrData(
        state="ok", details={key: detail}, series_states={key: "matched"}
    )


def _chapter(number: float, volume: int | None, title: str = "") -> dict:
    return {"number": number, "volume": volume, "title": title}


def test_canonical_volume_deduplicates_physical_and_virtual(env):
    _add(env, "Canon/Canon - Vol. 01.cbz", "Canon", volume="01", pages=100)
    _add(env, "Canon/Canon - Vol. 1.cbz", "Canon", volume="1", pages=100)
    _add(env, "Canon/Canon - Ch. 001.cbz", "Canon", volume="1",
         chapter="001", pages=10)

    first = build_plan(env.settings, env.db)
    volumes = [item for item in first.items
               if item.identity.series == "Canon" and item.kind == "volume"]
    assert len(volumes) == 1
    assert canonical_volume(volumes[0].identity.volume) == "1"
    assert volumes[0].logical_id == volumes[0].identity.logical_id
    assert any(row["source"]["book_id"] for row in first.suppressed
               if row["logical_id"] == volumes[0].logical_id)

    second = build_plan(env.settings, env.db)
    assert [item.logical_id for item in first.items] == [
        item.logical_id for item in second.items
    ]
    assert canonical_chapter("0391") == canonical_chapter("391") == "391"
    assert canonical_chapter("0391.5") == "391.5"


def test_hxh_volume_38_requires_mangarr_membership(env):
    for number in range(391, 401):
        _add(env, f"Hunter x Hunter - Ch. {number:04d}.cbz",
             "Hunter x Hunter", chapter=f"{number:04d}", pages=20)
    chapters = [_chapter(n, 38) for n in range(391, 401)]
    data = _detail("Hunter x Hunter", 39, chapters)

    plan = build_plan(env.settings, env.db, mangarr_series=data)
    volume = next(item for item in plan.items
                  if item.identity.series == "Hunter x Hunter"
                  and item.kind == "virtual_volume"
                  and canonical_volume(item.identity.volume) == "38")
    assert volume.membership_status == "complete"
    assert volume.ready is True
    assert {source.chapter for source in volume.sources} == {
        f"{n:04d}" for n in range(391, 401)
    }
    assert not volume.reasons


def test_hxh_incomplete_volume_is_not_ready(env):
    for number in range(391, 400):
        _add(env, f"Hunter x Hunter - Ch. {number:04d}.cbz",
             "Hunter x Hunter", chapter=f"{number:04d}", pages=20)
    data = _detail("Hunter x Hunter", 39,
                   [_chapter(n, 38) for n in range(391, 401)])
    plan = build_plan(env.settings, env.db, mangarr_series=data)
    volume = next(item for item in plan.items if item.kind == "virtual_volume")
    assert volume.membership_status == "incomplete"
    assert volume.ready is False
    assert any("missing chapters" in reason for reason in volume.reasons)


def test_daemons_split_chapters_do_not_duplicate_content(env):
    _add(env, "Daemons - Ch. 0053.cbz", "Daemons", chapter="0053", pages=40)
    _add(env, "Daemons - Ch. 0053.1.cbz", "Daemons", chapter="0053.1", pages=20)
    _add(env, "Daemons - Ch. 0053.2.cbz", "Daemons", chapter="0053.2", pages=20)
    _add(env, "Daemons - Ch. 0054.cbz", "Daemons", chapter="0054", pages=40)
    _add(env, "Daemons - Ch. 0054.1.cbz", "Daemons", chapter="0054.1", pages=20)
    _add(env, "Daemons - Ch. 0054.2.cbz", "Daemons", chapter="0054.2", pages=20)
    chapters = [
        _chapter(53, 14, "Hunting and Fishing"),
        _chapter(53.1, 14, "Hunting and Fishing"),
        _chapter(53.2, 14, "Hunting and Fishing"),
        _chapter(54, 14, "Funadama-sama and Umibozu"),
        _chapter(54.1, 14, "Funadama-sama and Umibozu"),
        _chapter(54.2, 14, "Funadama-sama and Umibozu"),
    ]
    plan = build_plan(
        env.settings, env.db,
        mangarr_series=_detail("Daemons", 14, chapters),
    )
    volume = next(item for item in plan.items if item.kind == "virtual_volume")
    selected = {canonical_chapter(source.chapter) for source in volume.sources}
    assert selected == {"53", "54"}
    assert volume.ready is True
    suppressed = {
        canonical_chapter(row["source"]["chapter"]) for row in plan.suppressed
        if row["logical_id"] == volume.logical_id
    }
    assert {"53.1", "53.2", "54.1", "54.2"} <= suppressed


def test_unresolved_split_overlap_is_not_ready(env):
    _add(env, "Daemons - Ch. 0053.cbz", "Daemons", chapter="0053", pages=40)
    _add(env, "Daemons - Ch. 0053.1.cbz", "Daemons", chapter="0053.1", pages=5)
    chapters = [
        _chapter(53, 14, "Main chapter"),
        _chapter(53.1, 14, "Distinct bonus"),
    ]
    plan = build_plan(
        env.settings, env.db,
        mangarr_series=_detail("Daemons", 14, chapters),
    )
    volume = next(item for item in plan.items if item.kind == "virtual_volume")
    assert volume.membership_status == "overlap_unresolved"
    assert volume.ready is False
    assert {source.chapter for source in volume.sources} == {"0053", "0053.1"}


def test_special_booklet_stays_with_parent_series_and_distinct_identity(env):
    _add(env, "Daemons/Vol. 06.cbz", "Daemons", volume="06", pages=100)
    _add(
        env,
        "Daemons/Daemons v06.5 - Special Edition Booklet.cbz",
        "Daemons", volume="06.5", chapter="Special Edition Booklet",
        pages=20, chapter_kind="special",
    )
    plan = build_plan(env.settings, env.db)
    items = [item for item in plan.items if item.identity.series == "Daemons"]
    assert len(items) == 2
    booklet = next(item for item in items if item.kind == "special")
    volume6 = next(item for item in items if item.kind == "volume")
    assert booklet.identity.series == "Daemons"
    assert canonical_volume(booklet.identity.volume) == "6.5"
    assert booklet.logical_id != volume6.logical_id
    assert booklet.membership_status == "special"


def test_series_alias_and_punctuation_are_consistent(env):
    library = env.settings.libraries[0].id
    env.db.set_series_alias(
        library, "Demon Slayer Kimetsu no Yaiba",
        "Demon Slayer: Kimetsu no Yaiba",
    )
    _add(env, "Demon Slayer/Vol. 01.cbz",
         "Demon Slayer Kimetsu no Yaiba", volume="01", pages=100)
    _add(env, "Demon Slayer/Vol. 1.cbz",
         "Demon Slayer: Kimetsu no Yaiba", volume="1", pages=100)
    data = _detail(
        "Demon Slayer: Kimetsu no Yaiba", 23,
        [_chapter(n, 1) for n in range(1, 9)],
    )
    plan = build_plan(env.settings, env.db, mangarr_series=data)
    volumes = [item for item in plan.items
               if item.identity.series == "Demon Slayer: Kimetsu no Yaiba"
               and item.kind == "volume"]
    assert len(volumes) == 1
    assert canonical_volume(volumes[0].identity.volume) == "1"


def test_all_sources_are_accounted_for(env):
    ids = {
        _add(env, "All/All - Vol. 01.cbz", "All", volume="01", pages=100),
        _add(env, "All/All - Ch. 001.cbz", "All", volume="01",
             chapter="001", pages=10),
        _add(env, "All/All - Ch. 007.cbz", "All", chapter="007", pages=10),
    }
    plan = build_plan(env.settings, env.db)
    accounted = {source.book_id for item in plan.items for source in item.sources}
    accounted |= {row["source"]["book_id"] for row in plan.suppressed}
    accounted |= {
        row["source"]["book_id"] for row in plan.unknown if row.get("source")
    }
    accounted |= {
        candidate["book_id"]
        for row in plan.unknown
        for candidate in row.get("candidates", [])
    }
    assert ids <= accounted
