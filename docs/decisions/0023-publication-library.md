# 0023 — Publication-oriented Library and one queue authority

Date: 2026-12-06. Status: accepted for RC15.

## Context

The RC13 WebUI exposed Library as an archive table and Plan as a separate
workflow. Direct source conversion, scanner automation and retries could bypass
the planner's grouping, suppression and readiness decisions. Book details were
an unbounded diagnostic table, and CWA delivery had no first-class navigation.

The accepted UX audit required a series-first publication Library, the planner
retained as backend authority, a single conversion authority and bounded page
details. The audit's snapshot-persistence proposal was explicitly challenged.

## Decision

1. **Planner authority, no second identity model.** `build_plan()` remains the
   source for publication identity, grouping, coverage, suppressions and
   reading readiness. Existing `logical_books`, `book_sources`,
   `source_suppressions`, `book_metadata`, jobs and `cwa_handoff` tables are
   reused.
2. **No persistent projection snapshot.** `service/publications.py` projects
   the current plan plus existing book/logical/job/CWA state on demand. The
   measured 2,624-item fixture builds the plan in ~0.04 s and the full
   projection in ~0.1 s. A second persistent state model is not justified.
   Page rendering uses provider data from the existing metadata cache only;
   it never performs synchronous external metadata requests.
3. **Library hierarchy.** Library → Series → Publication. Physical volumes,
   virtual volumes and manual/legacy published sources share one publication
   list. A cover grid is the default series index; a compact list view is
   available through `?view=list`.
4. **Per-series publication mode.** `series_settings.publication_mode`
   (`volume` or `chapter`) is persisted by migration v6 and passed into the
   planner. Existing review policy and alias behavior is preserved.
5. **One queue authority.** `queue_publications()` validates readiness and
   suppression, commits the selected plan items, and enqueues through the
   existing atomic `db.enqueue()`. UI, API, scanner automation, bulk re-export,
   retries and redetection use that authority. An in-process lock closes the
   commit+queue race in the single application process; the SQLite partial
   unique index remains the database-level duplicate guard.
6. **Source changes.** The projection is recalculated from current sources.
   Newly discovered data, newly complete volumes and resolved missing sources
   become visible without manual replanning. A source revision mismatch is
   recorded as a publication warning; existing output and CWA records are
   preserved, and automatic queueing never replaces a published revision.
7. **Bounded publication details.** Summary, pages/review, sources, metadata
   and activity are separate URL-addressable tabs. Page tables and event tables
   paginate server-side. Technical checksums, raw panel JSON, audit ZIP and
   forced redetection are advanced actions, not primary controls.
8. **Context and bulk scope.** Series, publication, gallery and editor links
   carry a sanitized return URL. Bulk actions explicitly distinguish the
   current page, the filtered result set and all eligible publications in the
   series, and display the applicable counts before submission.

## Consequences

- A raw chapter cannot be converted through an ordinary UI/API path when the
  planner allocates it to a volume or suppresses it as an alternate.
- Unconverted virtual volumes appear in the same series list as physical
  volumes and remain queueable without first opening a separate Plan page.
- Planner/provider freshness is visible rather than hidden: page rendering may
  show cached or unavailable provider membership until a scan or explicit plan
  request refreshes it.
- The projection is recomputed per request. At production fixture scale this
  is cheaper than maintaining and invalidating a second persistent model.
- Legacy/manual published books without a logical commit remain visible as
  non-planner-ready publications and can be explicitly re-exported.
