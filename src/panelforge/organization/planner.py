"""Read-only volume/chapter planning and virtual-volume preparation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ..service.db import Database
from ..service.settings import ServiceSettings
from .identity import (
    LogicalIdentity,
    canonical_chapter,
    canonical_volume,
    normalize_key,
    source_revision_id,
)
from .mangarr import MangarrData


@dataclass
class PlanSource:
    book_id: int
    library_id: str
    relative_path: str
    source_sha256: str
    source_size: int
    page_count: int
    direction: str = "rtl"
    volume: str = ""
    chapter: str = ""
    chapter_kind: str = "none"
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "book_id": self.book_id,
            "library_id": self.library_id,
            "relative_path": self.relative_path,
            "source_sha256": self.source_sha256,
            "source_size": self.source_size,
            "page_count": self.page_count,
            "direction": self.direction,
            "volume": self.volume,
            "chapter": self.chapter,
            "chapter_kind": self.chapter_kind,
            "title": self.title,
        }


STATUS_LABELS = {
    "physical": "physical volume",
    "special": "special",
    "chapter_first": "chapter (chapter-first)",
    "ambiguous_volume": "ambiguous volume",
    "provider_unavailable": "provider unavailable",
    "auth_failed": "authentication failed",
    "series_unmatched": "series unmatched",
    "membership_unavailable": "membership unavailable",
    "open_volume": "open / incomplete volume",
    "incomplete": "missing chapters",
    "overlap_unresolved": "overlap unresolved",
    "complete": "complete",
}


@dataclass
class PlanItem:
    identity: LogicalIdentity
    kind: str
    sources: list[PlanSource]
    title: str
    direction: str = "rtl"
    complete: bool = True
    ambiguous: bool = False
    ready: bool = True
    membership_status: str = "physical"
    suppressed_source_ids: list[int] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    alternate_editions: list[str] = field(default_factory=list)

    @property
    def logical_id(self) -> str:
        return self.identity.logical_id

    @property
    def page_count(self) -> int:
        return sum(source.page_count for source in self.sources)

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_id": self.logical_id,
            "kind": self.kind,
            "series": self.identity.series,
            "edition": self.identity.edition,
            "language": self.identity.language,
            "publication_type": self.identity.publication_type,
            "volume": self.identity.volume,
            "chapter": self.identity.chapter,
            "chapter_kind": self.identity.chapter_kind,
            "title": self.title,
            "direction": self.direction,
            "page_count": self.page_count,
            "complete": self.complete,
            "ambiguous": self.ambiguous,
            "ready": self.ready,
            "membership_status": self.membership_status,
            "status_label": STATUS_LABELS.get(
                self.membership_status, self.membership_status.replace("_", " ")
            ),
            "reasons": list(self.reasons),
            "alternate_editions": list(self.alternate_editions),
            "suppressed_source_ids": list(self.suppressed_source_ids),
            "sources": [source.to_dict() for source in self.sources],
        }


@dataclass
class Plan:
    items: list[PlanItem] = field(default_factory=list)
    suppressed: list[dict[str, Any]] = field(default_factory=list)
    unknown: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        counts = {
            "items": len(self.items),
            "virtual_volumes": 0,
            "volumes": 0,
            "chapters": 0,
            "specials": 0,
            "ambiguous": 0,
            "ready": 0,
            "incomplete": 0,
        }
        for item in self.items:
            if item.kind in {"virtual_volume", "volume", "chapter", "special"}:
                key = "virtual_volumes" if item.kind == "virtual_volume" else f"{item.kind}s"
                counts[key] += 1
            if item.ambiguous:
                counts["ambiguous"] += 1
            if item.ready:
                counts["ready"] += 1
            else:
                counts["incomplete"] += 1
        return {
            "schema": "panelforge.plan",
            "version": 1,
            "items": [item.to_dict() for item in self.items],
            "suppressed": list(self.suppressed),
            "unknown": list(self.unknown),
            "counts": counts,
        }


@dataclass
class _Entry:
    source: PlanSource
    series: str
    language: str
    edition: str
    publication_type: str
    is_special: bool
    mangarr_series_id: str = ""
    anilist_id: str = ""
    mangaupdates_id: str = ""


def _metadata_value(metadata: dict[str, Any] | None, name: str, default: Any = "") -> Any:
    fields = (metadata or {}).get("fields") or {}
    entry = fields.get(name) or {}
    return entry.get("value", default)


def _series_key(entry: _Entry) -> tuple[str, str, str, str]:
    return (
        normalize_key(entry.series),
        normalize_key(entry.edition),
        normalize_key(entry.language),
        normalize_key(entry.publication_type),
    )


def _display_volume(volume: str) -> str:
    text = (volume or "").strip()
    return text or "unknown"


def _safe_component(value: str, fallback: str = "Unknown") -> str:
    text = "".join(ch for ch in (value or "") if ch not in '/\\\x00').strip()
    return text or fallback


def _chapter_volume_map(detail: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(detail, dict):
        return {}
    result: dict[str, str] = {}
    for item in detail.get("chapters") or []:
        number = canonical_chapter(str(item.get("number") or ""))
        volume = canonical_volume(str(item.get("volume") or ""))
        if number and volume:
            result[number] = volume
    return result


def _mangarr_volume_chapters(detail: dict[str, Any] | None) -> dict[str, set[str]]:
    if not isinstance(detail, dict):
        return {}
    result: dict[str, set[str]] = {}
    for item in detail.get("chapters") or []:
        volume = canonical_volume(str(item.get("volume") or ""))
        number = canonical_chapter(str(item.get("number") or ""))
        if volume and number:
            result.setdefault(volume, set()).add(number)
    return result


def _mangarr_chapter_titles(detail: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(detail, dict):
        return {}
    result: dict[str, str] = {}
    for item in detail.get("chapters") or []:
        number = canonical_chapter(str(item.get("number") or ""))
        title = normalize_key(str(item.get("title") or ""))
        if number and title:
            result[number] = title
    return result


def _provider_total_volumes(detail: dict[str, Any] | None) -> int | None:
    if not isinstance(detail, dict):
        return None
    try:
        return int(detail.get("total_volumes"))
    except (TypeError, ValueError):
        return None


def _standalone_chapter_item(series: str, chapter: _Entry,
                              membership_status: str = "chapter") -> PlanItem:
    return PlanItem(
        identity=LogicalIdentity(
            series=series, edition=chapter.edition, language=chapter.language,
            publication_type=chapter.publication_type,
            volume=chapter.source.volume, chapter=chapter.source.chapter,
            chapter_kind=chapter.source.chapter_kind,
        ),
        kind="chapter", sources=[chapter.source],
        title=chapter.source.title or f"{series} {chapter.source.chapter}",
        direction=chapter.source.direction,
        membership_status=membership_status,
    )


def build_plan(
    settings: ServiceSettings,
    db: Database,
    *,
    mangarr_series: MangarrData | None = None,
    chapter_first: set[str] | None = None,
    publication_modes: dict[str, str] | None = None,
) -> Plan:
    """Build a read-only plan; no source or queue state is changed."""
    mangarr_data = mangarr_series or MangarrData()
    chapter_first = chapter_first or set()
    chapter_first_keys = {normalize_key(x) for x in chapter_first}
    mode_keys = {
        normalize_key(series): mode
        for series, mode in (publication_modes or {}).items()
        if mode in {"volume", "mixed", "chapter"}
    }
    entries: list[_Entry] = []
    for library in settings.libraries:
        aliases = {
            row["alias"]: row["canonical"]
            for row in db.list_series_aliases(library.id)
            if row.get("alias") and row.get("canonical")
        }

        def resolve_alias(value: str, mapping=aliases) -> str:
            seen: set[str] = set()
            current = value
            while current and current not in seen and current in mapping:
                seen.add(current)
                current = str(mapping[current])
            return current

        for book in db.list_plan_books(library_id=library.id, limit=1_000_000):
            raw_metadata = book.get("metadata_json")
            try:
                metadata = json.loads(raw_metadata) if raw_metadata else {}
            except (TypeError, json.JSONDecodeError):
                metadata = {}
            series = resolve_alias(
                str(book.get("series") or _metadata_value(metadata, "series") or "")
            )
            volume = str(book.get("volume") or _metadata_value(metadata, "volume") or "")
            chapter = str(book.get("chapter") or _metadata_value(metadata, "chapter") or "")
            chapter_kind = str(
                metadata.get("chapter_kind") or ("special" if chapter and not chapter[:1].isdigit() else "none")
            )
            language = str(_metadata_value(metadata, "language", "") or "")
            # Edition/type markers come from containing folders, never from
            # arbitrary words in the archive name.
            path_parts = [part.casefold() for part in Path(book["relative_path"]).parts]
            folder_parts = path_parts[:-1]
            edition = ""
            for marker in ("official", "colored", "colour", "digital"):
                if any(marker in part for part in folder_parts):
                    edition = marker
                    break
            publication_type = "light_novel" if any(
                marker in folder_parts for marker in ("novel", "light novel", "ln")
            ) else "manga"
            source = PlanSource(
                book_id=int(book["id"]),
                library_id=library.id,
                relative_path=book["relative_path"],
                source_sha256=book["source_sha256"] or "",
                source_size=int(book.get("source_size") or 0),
                page_count=int(book.get("page_count") or 0),
                direction=str(book.get("direction") or "rtl"),
                volume=volume,
                chapter=chapter,
                chapter_kind=chapter_kind,
                title=str(book.get("title") or ""),
            )
            entries.append(_Entry(
                source=source, series=series, language=language, edition=edition,
                publication_type=publication_type,
                is_special=chapter_kind in {"special", "range"},
                mangarr_series_id=str(book.get("mangarr_series_id") or ""),
                anilist_id=str(book.get("anilist_id") or ""),
                mangaupdates_id=str(book.get("mangaupdates_id") or ""),
            ))

    plan = Plan()
    groups: dict[tuple[str, str, str, str], list[_Entry]] = {}
    for entry in entries:
        groups.setdefault(_series_key(entry), []).append(entry)

    for group in groups.values():
        series = group[0].series
        series_mode = mode_keys.get(normalize_key(series))
        if series_mode is None:
            series_mode = "chapter" if normalize_key(series) in chapter_first_keys else "volume"
        chapter_first_policy = series_mode == "chapter"
        mixed_policy = series_mode == "mixed"
        mangarr_detail = None
        for entry in group:
            mangarr_detail = mangarr_data.for_external_ids(
                entry.mangarr_series_id, entry.anilist_id, entry.mangaupdates_id
            )
            if mangarr_detail is not None:
                break
        if mangarr_detail is not None:
            mangarr_state = "matched"
        else:
            mangarr_detail, mangarr_state = mangarr_data.for_series(series)
        chapter_volumes = _chapter_volume_map(mangarr_detail)
        chapter_titles = _mangarr_chapter_titles(mangarr_detail)
        total_volumes = _provider_total_volumes(mangarr_detail)
        volume_archives: dict[str, list[_Entry]] = {}
        chapters: list[_Entry] = []
        for entry in group:
            if entry.source.chapter:
                chapters.append(entry)
            elif entry.source.volume:
                volume_archives.setdefault(
                    canonical_volume(entry.source.volume), []
                ).append(entry)
            else:
                plan.unknown.append({
                    "source": entry.source.to_dict(),
                    "reason": "no volume or chapter identity",
                    "series": entry.series,
                })
        mapped_by_book: dict[int, str] = {}
        chapters_by_mapped_volume: dict[str, list[_Entry]] = {}
        for chapter in chapters:
            mapped = canonical_volume(chapter.source.volume) or chapter_volumes.get(
                canonical_chapter(chapter.source.chapter), ""
            )
            mapped_by_book[chapter.source.book_id] = mapped
            if mapped:
                chapters_by_mapped_volume.setdefault(mapped, []).append(chapter)

        selected_volumes: dict[str, _Entry] = {}
        if chapter_first_policy:
            for volume, candidates in volume_archives.items():
                plan.unknown.append({
                    "series": series,
                    "volume": volume,
                    "reason": "chapter-first policy; volume archive not selected",
                    "candidates": [c.source.to_dict() for c in candidates],
                })
        else:
            for volume, candidates in volume_archives.items():
                candidates = sorted(candidates, key=lambda e: (e.source.relative_path.casefold(), e.source.book_id))
                selected_volumes[volume] = candidates[0]
                if len(candidates) > 1:
                    plan.unknown.append({
                        "series": series,
                        "volume": volume,
                        "reason": "multiple volume archives; selected one deterministically",
                        "candidates": [c.source.to_dict() for c in candidates],
                    })

        suppressed_ids: set[int] = set()
        for volume, entry in selected_volumes.items():
            identity = LogicalIdentity(
                series=series, edition=entry.edition, language=entry.language,
                publication_type=entry.publication_type,
                volume=entry.source.volume or volume,
            )
            plan.items.append(PlanItem(
                identity=identity, kind="volume", sources=[entry.source],
                title=entry.source.title or f"{series} Vol. {entry.source.volume or volume}",
                direction=entry.source.direction,
                membership_status="physical",
                alternate_editions=[c.source.relative_path for c in volume_archives[volume][1:]],
            ))
            for chapter in chapters_by_mapped_volume.get(volume, []):
                suppressed_ids.add(chapter.source.book_id)
                plan.suppressed.append({
                    "source": chapter.source.to_dict(),
                    "reason": f"overlaps existing physical volume {entry.source.volume or volume}",
                    "logical_id": identity.logical_id,
                })

        chapters_by_volume: dict[str, list[_Entry]] = {}
        for chapter in chapters:
            if chapter.source.book_id in suppressed_ids:
                continue
            mapped = mapped_by_book.get(chapter.source.book_id, "")
            if chapter.is_special:
                identity = LogicalIdentity(
                    series=series, edition=chapter.edition, language=chapter.language,
                    publication_type=chapter.publication_type,
                    volume=chapter.source.volume,
                    chapter=chapter.source.chapter,
                    chapter_kind=chapter.source.chapter_kind or "special",
                )
                plan.items.append(PlanItem(
                    identity=identity, kind="special", sources=[chapter.source],
                    title=chapter.source.title or f"{series} {chapter.source.chapter}",
                    direction=chapter.source.direction,
                    membership_status="special",
                ))
            elif chapter_first_policy:
                plan.items.append(_standalone_chapter_item(
                    series, chapter, membership_status="chapter_first"
                ))
            elif mapped and not mixed_policy:
                chapters_by_volume.setdefault(mapped, []).append(chapter)
            elif mixed_policy:
                plan.items.append(_standalone_chapter_item(series, chapter))
            else:
                plan.items.append(PlanItem(
                    identity=LogicalIdentity(
                        series=series, edition=chapter.edition, language=chapter.language,
                        publication_type=chapter.publication_type,
                        chapter=chapter.source.chapter,
                        chapter_kind=chapter.source.chapter_kind,
                    ),
                    kind="chapter", sources=[chapter.source],
                    title=chapter.source.title or f"{series} {chapter.source.chapter}",
                    direction=chapter.source.direction,
                    ambiguous=True,
                    ready=False,
                    membership_status="ambiguous_volume",
                    reasons=["volume assignment unknown"],
                ))

        expected = _mangarr_volume_chapters(mangarr_detail)
        for volume, members in sorted(
            chapters_by_volume.items(), key=lambda item: _volume_sort_key(item[0])
        ):
            members.sort(key=lambda e: _chapter_sort(e.source.chapter))
            selected, alternates, overlap_reasons = _resolve_split_overlaps(
                members, expected.get(volume, set()), chapter_titles
            )
            if not selected:
                selected = members
                alternates = []
            available = {
                canonical_chapter(entry.source.chapter) for entry in members
            }
            display_volume = next(
                (entry.source.volume for entry in members if entry.source.volume),
                volume,
            )
            identity = LogicalIdentity(
                series=series, edition=selected[0].edition, language=selected[0].language,
                publication_type=selected[0].publication_type, volume=display_volume,
            )
            known = expected.get(volume)
            reasons: list[str] = []
            if mangarr_state != "matched":
                if mangarr_state == "auth_failed":
                    status = "auth_failed"
                    reasons.append("Mangarr authentication failed")
                elif mangarr_state == "series_unmatched":
                    status = "series_unmatched"
                    reasons.append("series not matched in Mangarr")
                elif mangarr_state == "membership_unavailable":
                    status = "membership_unavailable"
                    reasons.append("Mangarr series detail or chapter membership is unavailable")
                else:
                    status = "provider_unavailable"
                    reasons.append("Mangarr provider unavailable")
            elif not known:
                status = "membership_unavailable"
                reasons.append(
                    f"Mangarr has no chapter membership for volume {display_volume}"
                )
            elif (total_volumes is not None
                  and _volume_number(volume) is not None
                  and _volume_number(volume) > total_volumes):
                status = "open_volume"
                reasons.append(
                    f"volume {display_volume} is beyond Mangarr's published total "
                    f"({total_volumes}); coverage is open/incomplete"
                )
            elif not known.issubset(available):
                status = "incomplete"
                reasons.append(
                    "missing chapters: "
                    + ", ".join(sorted(known - available, key=_chapter_sort))
                )
            else:
                status = "complete"
            if overlap_reasons:
                status = "overlap_unresolved"
                reasons.extend(overlap_reasons)
            if len(selected) < 2:
                reasons.append("virtual volume has fewer than two chapters")
                if status == "complete":
                    status = "incomplete"
            ready = status == "complete"

            alternate_ids = {e.source.book_id for e in alternates}
            source_ids = [e.source.book_id for e in members]
            for entry in members:
                if entry.source.book_id in alternate_ids:
                    plan.suppressed.append({
                        "source": entry.source.to_dict(),
                        "reason": (
                            f"alternate split of chapter content in virtual volume "
                            f"{display_volume}"
                        ),
                        "logical_id": identity.logical_id,
                    })
                else:
                    plan.suppressed.append({
                        "source": entry.source.to_dict(),
                        "reason": f"assembled into virtual volume {display_volume}",
                        "logical_id": identity.logical_id,
                    })
            plan.items.append(PlanItem(
                identity=identity, kind="virtual_volume",
                sources=[e.source for e in selected],
                title=f"{series} Vol. {display_volume}",
                complete=status == "complete",
                ready=ready,
                membership_status=status,
                direction=selected[0].source.direction,
                reasons=reasons,
                suppressed_source_ids=source_ids,
            ))
            suppressed_ids.update(source_ids)

    # A complete volume archive suppresses all chapters mapped to its volume,
    # even when chapter metadata was unavailable.
    suppressed_by_logical: dict[str, set[int]] = {}
    for row in plan.suppressed:
        suppressed_by_logical.setdefault(str(row["logical_id"]), set()).add(
            int(row["source"]["book_id"])
        )
    for item in plan.items:
        if item.kind in {"volume", "virtual_volume"}:
            item.suppressed_source_ids = sorted(
                set(item.suppressed_source_ids)
                | suppressed_by_logical.get(item.logical_id, set())
            )
    return plan


def _volume_number(value: str) -> Decimal | None:
    try:
        return Decimal(canonical_volume(value))
    except (InvalidOperation, ValueError):
        return None


def _volume_sort_key(value: str) -> tuple[int, Any]:
    number = _volume_number(value)
    return (0, number) if number is not None else (1, normalize_key(value))


def _split_title_matches(base: str, full_title: str, part_title: str) -> bool:
    if not part_title:
        return False
    if full_title and full_title in part_title:
        return True
    return bool(re.search(
        rf"\bchapter\s*{re.escape(base)}\s*[-–]\s*[12]\b", part_title
    ))


def _resolve_split_overlaps(
    members: list[_Entry],
    expected: set[str],
    provider_titles: dict[str, str],
) -> tuple[list[_Entry], list[_Entry], list[str]]:
    """Choose between full chapters and decimal split archives.

    Provider membership and titles are primary evidence; page counts from the
    source index provide corroboration when the provider lists both forms.
    Decimal numbering alone never suppresses a source.
    """
    full_by_base: dict[str, _Entry] = {}
    parts_by_base: dict[str, list[_Entry]] = {}
    for entry in members:
        chapter = canonical_chapter(entry.source.chapter)
        try:
            number = Decimal(chapter)
        except (InvalidOperation, ValueError):
            continue
        if number == number.to_integral_value():
            full_by_base[chapter] = entry
        else:
            base = format(number.to_integral_value(rounding=ROUND_FLOOR), "f")
            parts_by_base.setdefault(base, []).append(entry)

    dropped: set[int] = set()
    unresolved: list[str] = []
    for base, full in full_by_base.items():
        parts = parts_by_base.get(base)
        if not parts:
            continue
        full_key = canonical_chapter(full.source.chapter)
        part_keys = [canonical_chapter(part.source.chapter) for part in parts]
        expected_f = full_key in expected if expected else False
        expected_p = bool(expected) and all(key in expected for key in part_keys)
        full_title = provider_titles.get(full_key) or normalize_key(full.source.title)
        part_titles = [
            provider_titles.get(key) or normalize_key(part.source.title)
            for key, part in zip(part_keys, parts)
        ]
        same_title = bool(
            full_title and all(title and title == full_title for title in part_titles)
        )
        split_titles = bool(
            full_title
            and all(_split_title_matches(base, full_title, title)
                    for title in part_titles)
        )
        page_sum = sum(part.source.page_count for part in parts)
        page_match = (
            full.source.page_count > 0
            and page_sum > 0
            and abs(full.source.page_count - page_sum)
            <= max(2, int(0.1 * max(full.source.page_count, page_sum)))
        )
        if expected and expected_f and not expected_p:
            dropped.update(part.source.book_id for part in parts)
        elif expected and expected_p and not expected_f:
            dropped.add(full.source.book_id)
        elif same_title or split_titles or (
            page_match and (expected_f or expected_p or not expected)
        ):
            dropped.update(part.source.book_id for part in parts)
        else:
            unresolved.append(
                f"full chapter {full.source.chapter} and decimal chapters "
                f"{', '.join(part.source.chapter for part in parts)} overlap "
                "without reliable identity evidence"
            )
    selected = [entry for entry in members if entry.source.book_id not in dropped]
    alternates = [entry for entry in members if entry.source.book_id in dropped]
    return selected, alternates, unresolved


def _chapter_sort(value: str) -> tuple:
    text = canonical_chapter(value)
    try:
        return (0, Decimal(text))
    except (InvalidOperation, ValueError):
        return (1, normalize_key(value))


def commit_plan(
    settings: ServiceSettings,
    db: Database,
    plan: Plan,
    selected_logical_ids: list[str],
) -> list[int]:
    """Create virtual books/suppressions and return book ids to queue.

    No conversion is started here; the caller uses the normal queue.
    """
    selected = set(selected_logical_ids)
    book_ids: list[int] = []
    suppressions = [
        {
            "source_book_id": int(source["source"]["book_id"]),
            "logical_id": source["logical_id"],
            "reason": source["reason"],
        }
        for source in plan.suppressed
    ]
    db.set_source_suppressions(suppressions)
    for item in plan.items:
        if item.logical_id not in selected:
            continue
        direction = item.direction or "rtl"
        if item.kind == "virtual_volume":
            suffix = ""
            if item.identity.edition:
                suffix += f" [{_safe_component(item.identity.edition)}]"
            if item.identity.language:
                suffix += f" [{_safe_component(item.identity.language)}]"
            rel = (
                f"{_safe_component(item.identity.series)}/"
                f"Vol. {_safe_component(item.identity.volume)}{suffix}.pfvirtual"
            )
            composite = source_revision_id([s.source_sha256 for s in item.sources])
            book_id, _created, _changed = db.upsert_book({
                "library_id": item.sources[0].library_id,
                "relative_path": rel,
                "source_size": sum(s.source_size for s in item.sources),
                "source_mtime_ns": 0,
                "source_sha256": composite,
                "series": item.identity.series,
                "volume": item.identity.volume,
                "chapter": "",
                "title": item.title,
                "direction": direction,
                "page_count": item.page_count,
                "profile": settings.profile,
            })
            db.set_book_sources(book_id, [{
                "source_book_id": s.book_id,
                "source_relative_path": s.relative_path,
                "source_sha256": s.source_sha256,
                "page_start": 0,
                "page_end": s.page_count,
                "source_page_count": s.page_count,
            } for s in item.sources])
            db.upsert_logical_book(
                book_id, logical_id=item.logical_id, source_kind="virtual",
                edition=item.identity.edition, language=item.identity.language,
                publication_type=item.identity.publication_type,
                plan=item.to_dict(),
            )
            book_ids.append(book_id)
        else:
            source = item.sources[0]
            db.upsert_logical_book(
                source.book_id, logical_id=item.logical_id, source_kind="archive",
                edition=item.identity.edition, language=item.identity.language,
                publication_type=item.identity.publication_type,
                plan=item.to_dict(),
            )
            book_ids.append(source.book_id)
    return book_ids
