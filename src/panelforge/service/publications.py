"""Publication-oriented library projection and the single queue authority.

The planner remains the identity/grouping/coverage authority.  This module
turns a plan into publication rows for the WebUI/API and provides every queue
entry point with the same eligibility checks.  It deliberately does not add a
second persistent publication model: the projection is rebuilt from existing
planning, logical-book, source, job and CWA tables on demand.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from ..organization.mangarr import load_series_details
from ..organization.planner import Plan, PlanItem, build_plan, commit_plan
from .db import Database
from .publication import safe_join
from .settings import ServiceSettings

# The API is a single process; scanner automation runs in a thread of that
# process.  This lock makes commit-plan + queue atomic with respect to other
# queue requests.  The queue insert itself is also protected by the partial
# unique index in SQLite.
_queue_lock = threading.RLock()


class PublicationError(ValueError):
    """A queue request would bypass publication organization."""


@dataclass
class Projection:
    plan: Plan
    items: list[dict[str, Any]] = field(default_factory=list)
    by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    series: dict[tuple[str, str], list[dict[str, Any]]] = field(default_factory=dict)
    series_rows: list[dict[str, Any]] = field(default_factory=list)
    unknown: list[dict[str, Any]] = field(default_factory=list)
    suppressed: list[dict[str, Any]] = field(default_factory=list)
    books: dict[int, dict[str, Any]] = field(default_factory=dict)
    cwa: dict[int, dict[str, Any]] = field(default_factory=dict)
    logical: dict[str, dict[str, Any]] = field(default_factory=dict)

    def series_items(self, library_id: str, series: str) -> list[dict[str, Any]]:
        return self.series.get((library_id, series), [])


def _read_json(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value or "")
    except (TypeError, ValueError):
        return default


def _metadata_book(book: dict[str, Any] | None) -> dict[str, Any] | None:
    if not book:
        return None
    out = dict(book)
    out["review_reasons"] = _read_json(book.get("review_reasons"), [])
    out["review_severity"] = (
        "blocking" if out.get("review_required")
        else "advisory" if out["review_reasons"]
        else "none"
    )
    return out


def _book_output_exists(settings: ServiceSettings, book: dict[str, Any] | None) -> bool:
    if not book or not book.get("output_relpath"):
        return False
    try:
        return safe_join(settings.output_dir, str(book["output_relpath"])).is_file()
    except (TypeError, ValueError):
        return False


def _as_source(source: Any) -> dict[str, Any]:
    if isinstance(source, dict):
        return dict(source)
    if hasattr(source, "to_dict"):
        return source.to_dict()
    return {
        "book_id": getattr(source, "book_id", 0),
        "library_id": getattr(source, "library_id", ""),
        "relative_path": getattr(source, "relative_path", ""),
        "source_sha256": getattr(source, "source_sha256", ""),
        "source_size": getattr(source, "source_size", 0),
        "page_count": getattr(source, "page_count", 0),
        "direction": getattr(source, "direction", "rtl"),
        "volume": getattr(source, "volume", ""),
        "chapter": getattr(source, "chapter", ""),
        "chapter_kind": getattr(source, "chapter_kind", "none"),
        "title": getattr(source, "title", ""),
    }


def _cover_exists(settings: ServiceSettings, book: dict[str, Any] | None) -> bool:
    if not book or not book.get("output_relpath"):
        return False
    try:
        base = safe_join(settings.output_dir, str(book["output_relpath"]))
    except (TypeError, ValueError):
        return False
    return any(
        base.with_name(base.stem + f".cover.{ext}").is_file()
        for ext in ("jpg", "jpeg", "png", "gif", "webp")
    )


def _source_key(source: dict[str, Any]) -> tuple[int, str]:
    return int(source.get("book_id") or 0), str(source.get("source_sha256") or "")


def _recorded_source_key(logical: dict[str, Any] | None) -> list[tuple[int, str]]:
    if not logical:
        return []
    plan_json = _read_json(logical.get("plan_json"), {})
    return [_source_key(source) for source in (plan_json.get("sources") or [])
            if isinstance(source, dict)]


def _numeric_key(value: Any) -> tuple[int, Any]:
    text = str(value or "").strip()
    if not text:
        return (2, "")
    try:
        return (0, Decimal(text))
    except (InvalidOperation, ValueError):
        return (1, text.casefold())


def _header_title(item: PlanItem, title: str) -> str:
    series = str(item.identity.series or "").strip()
    label = _display_label(item)
    text = str(title or "").strip()
    if not text or text.casefold() == series.casefold():
        return label
    if series and text.casefold().startswith(series.casefold() + " vol"):
        return label
    return text


def _display_label(item: PlanItem) -> str:
    volume = str(item.identity.volume or "").strip()
    chapter = str(item.identity.chapter or "").strip()
    if volume and chapter:
        return f"Vol. {volume} · Ch. {chapter}"
    if volume:
        return f"Vol. {volume}"
    if chapter:
        return f"Ch. {chapter}"
    return str(item.title or "Publication")


def _title(item: PlanItem, book_meta: dict[str, Any] | None) -> str:
    series = item.identity.series or ""
    if item.kind in {"volume", "virtual_volume"}:
        volume = item.identity.volume
        candidate = str(item.title or "").strip()
        if candidate and series.casefold() in candidate.casefold():
            return candidate
        return f"{series} Vol. {volume}".strip()
    return str(item.title or (book_meta or {}).get("title") or series).strip()


def _book_metadata(metadata_map: dict[int, dict[str, Any]],
                   book: dict[str, Any] | None) -> dict[str, Any]:
    if not book:
        return {}
    return metadata_map.get(int(book["id"])) or {}


def _meta_value(meta: dict[str, Any], key: str, default: Any = "") -> Any:
    fields = meta.get("fields") or {}
    entry = fields.get(key) or {}
    return entry.get("value", default)


def _publication_status(settings: ServiceSettings, book: dict[str, Any] | None,
                        item: PlanItem, cwa: dict[str, Any] | None) -> dict[str, Any]:
    state = str((book or {}).get("job_state") or "")
    output_exists = _book_output_exists(settings, book)
    active = state in {"queued", "detecting", "exporting", "validating", "publishing"}
    if not item.ready:
        coverage = {
            "status": "stale" if item.membership_status == "source_changed" else
                      "ambiguous" if item.ambiguous else "incomplete",
            "label": "Stale source" if item.membership_status == "source_changed" else
                     "Ambiguous" if item.ambiguous else str(item.membership_status or "incomplete").replace("_", " "),
            "tone": "warn",
        }
    else:
        coverage = {"status": "ready", "label": "Ready", "tone": "ok"}

    if active:
        conversion = {"status": "processing", "label": state.replace("_", " "), "tone": "info"}
    elif output_exists and state in {"completed", "completed_with_warnings"}:
        conversion = {"status": "published", "label": "Published", "tone": "ok"}
    elif state == "needs_review":
        conversion = {"status": "review_blocked", "label": "Review blocked", "tone": "warn"}
    elif state == "failed":
        conversion = {"status": "failed", "label": "Failed", "tone": "bad"}
    elif state == "source_missing":
        conversion = {"status": "source_missing", "label": "Source missing", "tone": "bad"}
    elif state == "queued":
        conversion = {"status": "queued", "label": "Queued", "tone": "info"}
    elif book:
        conversion = {"status": "not_published", "label": "Not published", "tone": "muted"}
    else:
        conversion = {"status": "not_queued", "label": "Not queued", "tone": "muted"}

    if book and book.get("review_required"):
        review = {"status": "blocking", "label": "Review required", "tone": "warn"}
    elif book and book.get("review_reasons"):
        review = {"status": "advisory", "label": "Advisory", "tone": "info"}
    else:
        review = {"status": "none", "label": "No review flags", "tone": "muted"}

    cwa_status = str((cwa or {}).get("status") or "")
    delivery_labels = {
        "pending": ("Pending", "info"),
        "submitted": ("Submitted", "info"),
        "confirmed": ("Delivered", "ok"),
        "uncertain": ("Uncertain", "warn"),
        "failed": ("Failed", "bad"),
    }
    if not settings.cwa.enabled:
        delivery = {"status": "disabled", "label": "CWA disabled", "tone": "muted"}
    elif cwa_status in delivery_labels:
        label, tone = delivery_labels[cwa_status]
        delivery = {"status": cwa_status, "label": label, "tone": tone}
    else:
        delivery = {"status": "not_submitted", "label": "Not submitted", "tone": "muted"}
    return {
        "coverage": coverage,
        "conversion": conversion,
        "review": review,
        "delivery": delivery,
        "output_exists": output_exists,
    }


def _source_rows(item: PlanItem, suppressed: list[dict[str, Any]],
                 book_sources: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    by_book = {int(row["source_book_id"]): row for row in (book_sources or [])
              if row.get("source_book_id") is not None}
    suppression = {int(row["source"]["book_id"]): row for row in suppressed
                   if isinstance(row.get("source"), dict) and row["source"].get("book_id")}
    rows: list[dict[str, Any]] = []
    for index, source in enumerate(item.sources):
        source_data = _as_source(source)
        book_id = int(source_data.get("book_id") or 0)
        stored = by_book.get(book_id) or {}
        row = source_data
        row.update({
            "ordinal": index + 1,
            "page_start": stored.get("page_start"),
            "page_end": stored.get("page_end"),
            "suppressed_reason": (suppression.get(book_id) or {}).get("reason", ""),
        })
        rows.append(row)
    for source, reason in suppression.items():
        if any(int(row.get("book_id") or 0) == source for row in rows):
            continue
        # A suppressed alternate/overlap remains inspectable on the publication
        # sources tab even when it is not an active member.
        match = next((entry for entry in suppressed
                      if isinstance(entry.get("source"), dict)
                      and int(entry["source"].get("book_id") or 0) == source), None)
        if match:
            row = dict(match["source"])
            row.update({"ordinal": len(rows) + 1, "suppressed_reason": reason})
            rows.append(row)
    return rows


def _item_view(settings: ServiceSettings, db: Database, item: PlanItem,
               book: dict[str, Any] | None, logical: dict[str, Any] | None,
               cwa: dict[str, Any] | None, suppressed: list[dict[str, Any]],
               book_sources: list[dict[str, Any]] | None = None,
               metadata_map: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    meta = _book_metadata(metadata_map or {}, book)
    public_book = _metadata_book(book)
    status = _publication_status(settings, public_book, item, cwa)
    source_rows = _source_rows(item, suppressed, book_sources)
    recorded = _recorded_source_key(logical)
    current = [_source_key(_as_source(source)) for source in item.sources]
    source_changed = bool(recorded and current and recorded != current)
    book_id = int(book["id"]) if book else None
    output_exists = status["output_exists"]
    suppressed_book_ids = {
        int(row["source"]["book_id"]) for row in suppressed
        if isinstance(row.get("source"), dict) and row["source"].get("book_id")
    }
    suppressed_source = bool(book_id and book_id in suppressed_book_ids)
    authors = _meta_value(meta, "authors", []) or []
    language = str(item.identity.language or _meta_value(meta, "language", "") or "")
    edition = str(item.identity.edition or _meta_value(meta, "edition", "") or "")
    view = {
        "logical_id": item.logical_id,
        "plan_item": item,
        "kind": item.kind,
        "source_type": {
            "virtual_volume": "virtual volume",
            "volume": "physical volume",
            "chapter": "chapter",
            "special": "special",
        }.get(item.kind, item.kind.replace("_", " ")),
        "series": item.identity.series,
        "volume": item.identity.volume,
        "chapter": item.identity.chapter,
        "chapter_kind": item.identity.chapter_kind,
        "edition": edition,
        "language": language,
        "publication_type": item.identity.publication_type,
        "direction": item.direction,
        "page_count": item.page_count,
        "title": _title(item, meta),
        "display_label": _display_label(item),
        "header_title": _header_title(item, _title(item, meta)),
        "authors": authors,
        "ready": bool(item.ready),
        "ambiguous": bool(item.ambiguous),
        "membership_status": item.membership_status,
        "status_label": item.membership_status.replace("_", " "),
        "reasons": list(item.reasons),
        "source_count": len(item.sources),
        "sources": source_rows,
        "suppressed_source_ids": list(item.suppressed_source_ids),
        "alternate_editions": list(item.alternate_editions),
        "book_id": book_id,
        "book": public_book,
        "logical": logical,
        "cwa": cwa,
        "metadata": meta,
        "source_changed": source_changed,
        "revision_changed": bool(source_changed and output_exists),
        "statuses": status,
        "suppressed": suppressed_source,
        "output_url": f"/api/books/{book_id}/download" if book_id and output_exists else "",
        "cover_url": f"/api/books/{book_id}/cover" if book_id and _cover_exists(settings, book) else "",
    }
    view["eligible_actions"] = [
        action for action in ("queue", "reexport", "redetect", "download")
        if action_eligible(view, action)
    ]
    view["can_queue"] = "queue" in view["eligible_actions"]
    view["can_reexport"] = "reexport" in view["eligible_actions"]
    view["can_redetect"] = "redetect" in view["eligible_actions"]
    view["can_download"] = "download" in view["eligible_actions"]
    return view


def build_current_plan(settings: ServiceSettings, db: Database,
                       *, cache_only: bool = False,
                       refresh: bool = False) -> Plan:
    series_names = set(db.list_series_names())
    aliases = {
        row["alias"]: row["canonical"]
        for row in db.list_series_aliases()
        if row.get("alias") and row.get("canonical")
    }
    return build_plan(
        settings, db,
        mangarr_series=load_series_details(
            settings, db, series_names,
            provider_ids=db.list_series_provider_ids(),
            series_aliases=aliases,
            cache_only=cache_only,
            refresh=refresh,
        ),
        chapter_first=db.chapter_first_series(),
    )


def build_projection(settings: ServiceSettings, db: Database,
                     *, plan: Plan | None = None,
                     cache_only: bool = False,
                     refresh: bool = False) -> Projection:
    plan = plan or build_current_plan(
        settings, db, cache_only=cache_only, refresh=refresh
    )
    books = {int(book["id"]): book for book in db.list_books(limit=1_000_000)}
    cwa = {int(row["book_id"]): row for row in db.list_cwa_handoffs(limit=1_000_000)}
    logical_rows = db.list_logical_books(limit=1_000_000)
    logical = {str(row["logical_id"]): row for row in logical_rows}
    logical_by_book = {int(row["book_id"]): row for row in logical_rows}
    metadata_map = db.book_metadata_map()
    suppressed = list(plan.suppressed)
    suppressed_by_logical: dict[str, list[dict[str, Any]]] = {}
    suppressed_by_book: dict[int, list[dict[str, Any]]] = {}
    for row in suppressed:
        suppressed_by_logical.setdefault(str(row.get("logical_id") or ""), []).append(row)
        source = row.get("source") if isinstance(row.get("source"), dict) else {}
        if source.get("book_id"):
            suppressed_by_book.setdefault(int(source["book_id"]), []).append(row)

    def relevant_suppressed(item: PlanItem) -> list[dict[str, Any]]:
        rows = list(suppressed_by_logical.get(item.logical_id, []))
        seen = {id(row) for row in rows}
        for source in item.sources:
            for row in suppressed_by_book.get(int(getattr(source, "book_id", 0) or 0), []):
                if id(row) not in seen:
                    seen.add(id(row))
                    rows.append(row)
        return rows

    projection = Projection(plan=plan, books=books, cwa=cwa, logical=logical,
                            suppressed=suppressed, unknown=list(plan.unknown))
    source_books_by_logical: dict[str, dict[str, Any]] = {}
    for row in logical.values():
        book = books.get(int(row["book_id"]))
        if book:
            source_books_by_logical.setdefault(str(row["logical_id"]), book)

    for item in plan.items:
        book = books.get(item.sources[0].book_id) if item.kind != "virtual_volume" else None
        if item.kind == "virtual_volume":
            row = logical.get(item.logical_id)
            if row:
                book = books.get(int(row["book_id"]))
        if book is None:
            book = source_books_by_logical.get(item.logical_id)
        logical_row = logical.get(item.logical_id)
        if logical_row is None and book:
            logical_row = logical_by_book.get(int(book["id"]))
        cwa_row = cwa.get(int(book["id"])) if book else None
        view = _item_view(
            settings, db, item, book, logical_row, cwa_row, relevant_suppressed(item),
            db.get_book_sources(int(book["id"])) if book and item.kind == "virtual_volume" else None,
            metadata_map,
        )
        projection.items.append(view)
        projection.by_id[view["logical_id"]] = view
        library_id = str(item.sources[0].library_id) if item.sources else ""
        projection.series.setdefault((library_id, view["series"]), []).append(view)

    # A previously published logical publication must remain visible even if a
    # source change means the current plan no longer produces it.  It is marked
    # stale and is never silently replaced.
    for logical_id, row in logical.items():
        if logical_id in projection.by_id:
            continue
        book = books.get(int(row["book_id"]))
        if not book:
            continue
        payload = _read_json(row.get("plan_json"), {})
        if not isinstance(payload, dict):
            payload = {}
        series = str(payload.get("series") or book.get("series") or "")
        if not series:
            continue
        identity = {
            "series": series,
            "edition": str(payload.get("edition") or ""),
            "language": str(payload.get("language") or ""),
            "publication_type": str(payload.get("publication_type") or "manga"),
            "volume": str(payload.get("volume") or book.get("volume") or ""),
            "chapter": str(payload.get("chapter") or book.get("chapter") or ""),
            "chapter_kind": str(payload.get("chapter_kind") or "none"),
        }
        from ..organization.identity import LogicalIdentity
        from ..organization.planner import PlanItem, PlanSource
        try:
            ident = LogicalIdentity(**identity)
        except TypeError:
            continue
        sources = []
        for source in payload.get("sources") or []:
            if not isinstance(source, dict):
                continue
            sources.append(PlanSource(
                book_id=int(source.get("book_id") or 0),
                library_id=str(source.get("library_id") or book.get("library_id") or ""),
                relative_path=str(source.get("relative_path") or ""),
                source_sha256=str(source.get("source_sha256") or ""),
                source_size=int(source.get("source_size") or 0),
                page_count=int(source.get("page_count") or 0),
                direction=str(source.get("direction") or "rtl"),
                volume=str(source.get("volume") or ""),
                chapter=str(source.get("chapter") or ""),
                chapter_kind=str(source.get("chapter_kind") or "none"),
                title=str(source.get("title") or ""),
            ))
        if not sources and book.get("relative_path"):
            sources = [PlanSource(
                book_id=int(book["id"]), library_id=str(book["library_id"]),
                relative_path=str(book["relative_path"]),
                source_sha256=str(book.get("source_sha256") or ""),
                source_size=int(book.get("source_size") or 0),
                page_count=int(book.get("page_count") or 0),
                direction=str(book.get("direction") or "rtl"),
                volume=str(book.get("volume") or ""), chapter=str(book.get("chapter") or ""),
                title=str(book.get("title") or ""),
            )]
        fallback = PlanItem(
            identity=ident, kind=str(payload.get("kind") or "volume"),
            sources=sources, title=str(payload.get("title") or series),
            direction=str(payload.get("direction") or book.get("direction") or "rtl"),
            ready=False, ambiguous=False, membership_status="source_changed",
            reasons=["source membership no longer produces this publication"],
        )
        view = _item_view(
            settings, db, fallback, book, row, cwa.get(int(book["id"])),
            [], db.get_book_sources(int(book["id"])), metadata_map,
        )
        projection.items.append(view)
        projection.by_id[view["logical_id"]] = view
        projection.series.setdefault(
            (str(book.get("library_id") or ""), series), []
        ).append(view)

    # Legacy/manual published books that predate an explicit planner commit
    # remain visible and re-exportable.  They are not silently treated as new
    # planner-ready publications.
    for book in books.values():
        if not book.get("output_relpath"):
            continue
        if any(item.get("book_id") == int(book["id"]) for item in projection.items):
            continue
        series = str(book.get("series") or "").strip()
        if not series:
            continue
        from ..organization.identity import LogicalIdentity
        from ..organization.planner import PlanItem, PlanSource
        identity = LogicalIdentity(
            series=series,
            volume=str(book.get("volume") or ""),
            chapter=str(book.get("chapter") or ""),
        )
        if identity.logical_id in projection.by_id:
            continue
        source = PlanSource(
            book_id=int(book["id"]), library_id=str(book.get("library_id") or ""),
            relative_path=str(book.get("relative_path") or ""),
            source_sha256=str(book.get("source_sha256") or ""),
            source_size=int(book.get("source_size") or 0),
            page_count=int(book.get("page_count") or 0),
            direction=str(book.get("direction") or "rtl"),
            volume=str(book.get("volume") or ""), chapter=str(book.get("chapter") or ""),
            title=str(book.get("title") or ""),
        )
        fallback = PlanItem(
            identity=identity,
            kind="chapter" if identity.chapter and not identity.volume else "volume",
            sources=[source], title=str(book.get("title") or series),
            direction=str(book.get("direction") or "rtl"),
            ready=False, ambiguous=True, membership_status="manual",
            reasons=["published source is not produced by the current publication plan"],
        )
        view = _item_view(
            settings, db, fallback, book, logical_by_book.get(int(book["id"])),
            cwa.get(int(book["id"])), [], db.get_book_sources(int(book["id"])),
            metadata_map,
        )
        projection.items.append(view)
        projection.by_id[view["logical_id"]] = view
        projection.series.setdefault(
            (str(book.get("library_id") or ""), series), []
        ).append(view)

    # Series rows are publication-oriented, but retain unknown/exception-only
    # series so no discovered content disappears from navigation.
    for item in projection.items:
        key = (str(item["sources"][0].get("library_id") or "") if item["sources"] else "",
               item["series"])
        if key not in projection.series:
            projection.series[key] = [item]
    for unknown in projection.unknown:
        series = str(unknown.get("series") or "")
        source = unknown.get("source") if isinstance(unknown.get("source"), dict) else {}
        if not source and isinstance(unknown.get("candidates"), list) and unknown["candidates"]:
            candidate = unknown["candidates"][0]
            if isinstance(candidate, dict):
                source = candidate
        library_id = str(source.get("library_id") or "")
        if series and library_id and (library_id, series) not in projection.series:
            projection.series[(library_id, series)] = []

    for (library_id, series), items in projection.series.items():
        items.sort(key=lambda row: (
            _numeric_key(row["volume"]), _numeric_key(row["chapter"]),
            row["title"].casefold(),
        ))
        readiness = [row for row in items if row["ready"]]
        blocked = [row for row in items if row["statuses"]["review"]["status"] == "blocking"]
        delivered = [row for row in items if row["statuses"]["delivery"]["status"] == "confirmed"]
        exceptions = [row for row in items if not row["ready"]]
        cover_url = next((row["cover_url"] for row in items if row.get("cover_url")), "")
        projection.series_rows.append({
            "library_id": library_id,
            "series": series,
            "initial": series[:1].upper() if series else "?",
            "cover_url": cover_url,
            "publications": len(items),
            "ready": len(readiness),
            "published": sum(
                1 for row in items
                if row["statuses"]["conversion"]["status"] == "published"
            ),
            "blocked": len(blocked),
            "delivered": len(delivered),
            "exceptions": len(exceptions),
            "mode": db.get_series_publication_mode(library_id, series),
        })
    projection.series_rows.sort(key=lambda row: (row["library_id"], row["series"].casefold()))
    return projection


def publication_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    return (
        _numeric_key(item.get("volume")), _numeric_key(item.get("chapter")),
        str(item.get("title") or "").casefold(),
    )


def filter_series_items(items: list[dict[str, Any]], *, state: str = "all",
                        q: str | None = None) -> list[dict[str, Any]]:
    shown = items
    if state == "ready":
        shown = [item for item in items if item["ready"]]
    elif state == "review":
        shown = [item for item in items
                 if item["statuses"]["review"]["status"] == "blocking"]
    elif state == "published":
        shown = [item for item in items
                 if item["statuses"]["conversion"]["status"] == "published"]
    elif state == "delivered":
        shown = [item for item in items
                 if item["statuses"]["delivery"]["status"] == "confirmed"]
    elif state == "exceptions":
        shown = [item for item in items if not item["ready"]]
    if q:
        needle = q.casefold()
        shown = [
            item for item in shown
            if needle in item["title"].casefold()
            or needle in item["display_label"].casefold()
            or needle in item["series"].casefold()
            or needle in str(item["volume"]).casefold()
            or needle in str(item["chapter"]).casefold()
            or any(needle in str(source.get("relative_path") or "").casefold()
                   for source in item["sources"])
        ]
    return shown


def action_eligible(item: dict[str, Any], action: str) -> bool:
    book = item.get("book") or {}
    state = str(book.get("job_state") or "")
    active = state in {"queued", "detecting", "exporting", "validating", "publishing"}
    if action == "download":
        return bool(item.get("output_url"))
    if item.get("suppressed"):
        return False
    if book.get("availability") == "missing" or state == "source_missing":
        return False
    if action == "reexport":
        return bool(
            item.get("book_id") and not active
            and (item.get("output_url") or state in {
                "completed", "completed_with_warnings", "needs_review"
            })
        )
    if action == "redetect":
        return bool(
            item.get("book_id") and not active and book.get("metadata_relpath")
        )
    return bool(item["ready"] and not active and not item.get("output_url"))


def find_book_view(projection: Projection, book_id: int) -> dict[str, Any] | None:
    for item in projection.items:
        if item.get("book_id") == book_id:
            return item
    return None


def validate_book_queue(settings: ServiceSettings, db: Database,
                        book: dict[str, Any], *, action: str = "convert") -> dict[str, Any]:
    """Validate a direct book/job queue request.

    Direct source conversion is only allowed when the source belongs to a ready
    publication, or when it is an existing publication being re-exported/
    redetected.  There is no hidden bypass path.
    """
    projection = build_projection(settings, db, refresh=True)
    logical = db.get_logical_book(int(book["id"]))
    if logical and logical.get("source_kind") == "virtual":
        if book.get("availability") == "missing":
            raise PublicationError("publication source is missing")
        return find_book_view(projection, int(book["id"])) or {
            "logical_id": logical.get("logical_id"), "book_id": int(book["id"]),
            "ready": True,
        }
    if db.is_source_suppressed(int(book["id"])) or db_suppressed(projection, int(book["id"])):
        raise PublicationError(
            "this source archive is suppressed by the publication plan; "
            "open its publication instead"
        )
    item = find_book_view(projection, int(book["id"]))
    if item is None:
        raise PublicationError(
            "source is not part of a ready publication; inspect the series plan "
            "and coverage exceptions before converting"
        )
    existing_output = bool(book.get("output_relpath"))
    if not item["ready"] and not existing_output:
        reason = "; ".join(item.get("reasons") or [])
        raise PublicationError(
            "publication is not ready: " + (reason or item.get("status_label") or "incomplete")
        )
    return item


def _selected_items(projection: Projection, logical_ids: list[str],
                    *, allow_existing: bool) -> list[dict[str, Any]]:
    if not logical_ids:
        raise PublicationError("select at least one publication")
    selected: list[dict[str, Any]] = []
    for logical_id in dict.fromkeys(str(value) for value in logical_ids if value):
        item = projection.by_id.get(logical_id)
        if item is None:
            raise PublicationError(f"publication not found: {logical_id}")
        if not item["ready"] and not (allow_existing and item.get("book_id")):
            reason = "; ".join(item.get("reasons") or [])
            raise PublicationError(
                f"{item['title']} is not ready" + (f": {reason}" if reason else "")
            )
        if item["book_id"] and db_suppressed(projection, item["book_id"]):
            raise PublicationError(
                f"{item['title']} is a suppressed source and cannot be queued"
            )
        selected.append(item)
    return selected


def db_suppressed(projection: Projection, book_id: int) -> bool:
    """Whether a selected physical source is suppressed by the plan."""
    return any(
        int(row.get("source", {}).get("book_id") or 0) == int(book_id)
        for row in projection.suppressed
    )


def queue_publications(settings: ServiceSettings, db: Database,
                       logical_ids: list[str], *, action: str = "convert",
                       allow_existing: bool = False,
                       projection: Projection | None = None) -> dict[str, Any]:
    """Commit and queue selected publications atomically for this process.

    ``allow_existing`` is used by explicit re-export/redetect actions.  It does
    not allow a new conversion of an incomplete or suppressed source.
    """
    with _queue_lock:
        projection = projection or build_projection(settings, db, refresh=True)
        selected = _selected_items(projection, logical_ids, allow_existing=allow_existing)
        planned_ids = [item["logical_id"] for item in selected
                       if item.get("logical_id") in {x.logical_id for x in projection.plan.items}]
        created_ids: dict[str, int] = {}
        if planned_ids:
            commit_plan(settings, db, projection.plan, planned_ids)
            for logical_id in planned_ids:
                row = db.find_book_by_logical_id(logical_id)
                if row:
                    created_ids[logical_id] = int(row["id"])
        queued = 0
        already_active = 0
        jobs: list[dict[str, int | str]] = []
        for item in selected:
            logical_id = item["logical_id"]
            book_id = created_ids.get(logical_id) or item.get("book_id")
            if not book_id:
                raise PublicationError(
                    f"{item['title']} has no source book after planning; re-scan the library"
                )
            # Re-read the row after commit; virtual books do not exist before it.
            book = db.get_book(int(book_id))
            if not book:
                raise PublicationError(f"publication source book {book_id} was not created")
            job_id, created = db.enqueue(
                int(book_id), action=action,
                max_attempts=settings.max_attempts, profile=settings.profile,
            )
            jobs.append({"logical_id": logical_id, "book_id": int(book_id),
                         "job_id": job_id, "created": created})
            if created:
                queued += 1
            else:
                already_active += 1
        return {
            "selected": len(selected), "queued": queued,
            "already_active": already_active, "jobs": jobs,
            "logical_ids": [item["logical_id"] for item in selected],
        }


def queue_automatic(settings: ServiceSettings, db: Database,
                    *, new_ids: set[int], changed_ids: set[int]) -> int:
    """Queue ready publications for enabled automation policies.

    Publication readiness is evaluated before commit/queue, so suppressed
    chapters, incomplete virtual volumes and unresolved overlaps are never
    queued by a scan.
    """
    if not settings.automation_enabled:
        return 0
    libraries = {lib.id: lib for lib in settings.libraries if lib.enabled}
    if not any(lib.automation != "manual" for lib in libraries.values()):
        return 0
    projection = build_projection(settings, db, refresh=True)
    selected: list[str] = []
    for item in projection.items:
        library_id = str(item["sources"][0].get("library_id") or "") if item["sources"] else ""
        library = libraries.get(library_id)
        if not library or library.automation == "manual" or not item["ready"]:
            continue
        book = item.get("book")
        state = str((book or {}).get("job_state") or "")
        if state in {"queued", "detecting", "exporting", "validating", "publishing",
                     "source_missing", "failed", "cancelled"}:
            continue
        if item.get("output_exists") and state in {"completed", "completed_with_warnings"}:
            continue
        source_ids = {int(source.get("book_id") or 0) for source in item.get("sources", [])}
        if any(
            str((projection.books.get(book_id) or {}).get("job_state") or "") in {
                "queued", "detecting", "exporting", "validating", "publishing"
            }
            for book_id in source_ids
        ):
            continue
        if library.automation == "new":
            if not (source_ids & (new_ids | changed_ids)):
                continue
        else:
            if book is not None and state not in {"discovered", "outdated"} and not (
                changed_ids & source_ids
            ):
                continue
        selected.append(item["logical_id"])
    if not selected:
        return 0
    try:
        result = queue_publications(settings, db, selected, projection=projection)
    except PublicationError:
        return 0
    return int(result["queued"])
