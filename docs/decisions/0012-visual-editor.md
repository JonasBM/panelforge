# 0012 — Visual panel editor and review-gated publication

- Status: implemented and locally tested; no physical-Kindle test
- Date: 2026-12-03

## Context

Automatic detection will never be perfect for every comic layout. The
production application needs a practical way to correct panels and regenerate a
book without rerunning detection.

## Decision

- Add a canvas editor to the existing Review WebUI (`/books/{id}/edit`).
- Display activation rectangles and effective zoom viewports separately.
  Editing the viewport is independent but must contain the activation rect.
- Support add/move/resize/delete/split/merge, reading order, full-page marking,
  undo/redo, reset, page/book approval and simulated Guided View preview.
- Preserve detector alternatives per page in `candidates.json`; never choose by
  panel count. The editor loads a candidate as a starting point and saves a
  manual snapshot.
- Reuse the `overrides.json` pipeline. Extend it with viewport, approval,
  revision and candidate id. Saves are atomic and compare-and-swap; stale
  clients get 409. Overrides are keyed to source SHA-256 and page index.
- Apply overrides after cached and fresh detection so corrections survive
  restarts, image updates, detector upgrades and redetection.
- Add `review_policy`: `require` (default; hold KFX), `warn` (publish with
  warnings), `full-page` (explicit safe fallback for unresolved pages).
- Preview is simulated viewport geometry, not a claim about Kindle rendering.

## Evidence

- API tests: editor load/image/save, viewport persistence, 409 conflict,
  restart recovery, candidate store, approval/reset, cached re-export with the
  detector disabled, and KFX validation against saved corrections.
- Browser tests (Playwright/Chromium): draw/move/resize/delete/split/merge,
  undo/redo, candidate switching, coordinate mapping at two display widths,
  zoom edit, preview, save/approve and reload persistence.
- Disposable demo: require policy held KFX; after approval a restart + convert
  published a validated 22-page/97-panel RTL KFX from cached detection and
  overrides; source SHA-256 unchanged.
- Docker RC `panelforge:editor-rc`: conversion and service/editor smoke tests
  passed.

## Consequences

- Corrections are deliberately separate from automatic `panels.json`.
- `require` policy means flagged books have metadata/previews but no KFX until
  approved. This is the initial deployment default.
- Candidate building runs each detector once per book and is cached; it is not
  part of normal page rendering.
- No polygon/rotation editing yet.
