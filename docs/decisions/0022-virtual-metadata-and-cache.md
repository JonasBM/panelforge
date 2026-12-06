# 0022 — Virtual-volume metadata and cache leadership

Date: 2026-12-05. Status: accepted for RC13.

## Context

The RC12 virtual-volume path read an empty `book_metadata` row directly instead
of running the physical metadata pipeline. It also preferred chapter caches over
the virtual book's own detection cache, and logged a successful publication even
when review policy blocked output.

## Decision

1. Virtual volumes resolve metadata through the same shared
   `resolve_metadata` pipeline as physical books. Planner identity (title,
   series, volume, edition, language) is passed as authoritative local
   overrides; chapter-level metadata cannot override it. Provider enrichment
   fills author/language/identifiers and the result is persisted.
2. BookMetadata/OPF include edition values when available.
3. The virtual book's own cache is primary. It is valid when ordered source
   membership/composite SHA-256, page count/order and detector identity match.
   Metadata and framing settings do not invalidate it. Manual overrides remain
   applied. Chapter caches are fallback; detection is last.
4. Cache invalidation reasons are reported in warnings/report.
5. Review-blocked publication records detection and metadata but no output path
   or checksum; events are `detection_complete`, `review_blocked`, `published`,
   job failure or CWA handoff status as applicable.
6. CWA handoff is shared by both paths and requires a committed validated output.
7. Adapter Calibre JSON parsing tolerates surrounding CLI status text.

## Consequences

- First production virtual volume gets complete OPF metadata and a correct
  cover, and can be re-exported under `warn` without inference.
- A blocked publication cannot masquerade as published or reach CWA.
- CWA import/idempotency is observable through library and handoff state.
