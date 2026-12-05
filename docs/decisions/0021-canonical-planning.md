# 0021 — Canonical planning identities and provider membership

Date: 2026-12-05. Status: accepted for RC12.

## Context

The RC11 planner grouped and identified volumes/chapters by display strings and
Mangarr chapter numbers arrived as floats. `01`/`1` and `0391`/`391` therefore
formed distinct logical publications, producing duplicate physical/virtual
volumes. Mangarr volume membership was effectively unavailable because
`391.0` did not match `0391`, and planner pages exposed no ready/incomplete
state.

## Decision

1. Canonicalize numeric volume/chapter identifiers with exact decimal
   semantics before matching, grouping, sorting, suppression and logical-ID
   generation. Keep raw display tokens in `PlanItem`.
2. Use `LogicalIdentity` canonical keys so physical and virtual volumes cannot
   share a canonical volume without being the same item.
3. Return a `MangarrData` provider state from `load_series_details`, with
   per-series states: provider unavailable, authentication failure, series
   unmatched, membership unavailable, incomplete, open volume, overlap
   unresolved and complete. Complete requires positive provider membership.
4. Resolve full/decimal split overlaps with provider membership/titles and
   source page counts. Prefer a full chapter or the only provider-listed form;
   retain unresolved sources and mark the volume non-ready. Never suppress by
   decimal numbering alone.
5. Apply existing series aliases per library; use verified provider IDs ahead of
   title matching; match normalized folder/title punctuation without fuzzy
   merging.
6. Expose ready/status/reasons in both JSON and HTML. Only ready items can be
   queued; API and UI enforce it. `/plan` supports series and status filters.
7. Keep one bulk planner query, one distinct-series query per request and
   precomputed provider maps.

## Consequences

- Duplicate canonical volumes disappear; logical IDs are stable across plans.
- HxH 391–400 becomes volume 38 only when Mangarr confirms all ten chapters.
- Daemons 53/54 full+split duplicates are suppressed with reasons when evidence
  supports it; otherwise they remain visible and non-queueable.
- Every source archive remains represented as an item source, suppression or
  unknown candidate.
