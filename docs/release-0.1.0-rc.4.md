# PanelForge v0.1.0-rc.4 — integrated release-candidate report

Project version: `0.1.0rc4`. Status: **published as a GitHub pre-release and
public GHCR image; not deployed to Unraid and not device-tested.**
The accepted adaptive framing implementation remains frozen; this milestone
does not change its viewport decisions.

| Field | Value |
|---|---|
| Repository | `https://github.com/JonasBM/panelforge` |
| GitHub release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.4` |
| Release tag | `v0.1.0-rc.4` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.4` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` |
| Commit SHA tag | `ghcr.io/jonasbm/panelforge:sha-9685718` |
| Published digest | `sha256:a2820ccf8505a59cb51e39ff093531dc5e1201e1e5ee67313c31676b98fac927` |
| Source commit | `9685718` |
| Previous recommended release | `v0.1.0-rc.3` |
| Container port | `8080` |
| Health endpoint | `GET /health` (public) |

## 1. RC4 features

### 1.1 Content completeness and missing narrative recovery

- Added a substantive-text completeness metric to framing diagnostics:
  `text_substantive`, `text_complete`, `text_omitted` per page and in aggregate.
  A zero-panel page is treated as full-page coverage rather than content loss.
- A low-confidence model candidate that contains text **and** has a real frame
  is no longer rejected as a white/blank balloon. This recovers a missed
  mostly-white dialogue panel without a general low-confidence model union.
- Post-framing reconciliation clears `uncovered_dialogue` when the final
  viewport set covers every substantive text box on the page.
- Detector identities bumped to `panelforge-hybrid-v3-recovery` and
  `panelforge-multipass-v3-recovery`.

### 1.2 Review severity

`panelforge.detection.review` classifies page reasons:

- `review` — missing content / merge / overlap / hole / crash when the page has
  panels;
- `advisory` — internal refinement decisions, full-page/text pages, and all
  zero-panel diagnostics (a full-page view does not omit content);
- `none` — no reasons.

Only `review` pages are mandatory under the default `require` policy. The full
reason list is retained and each page now stores `review.severity`.

### 1.3 Per-book, per-series review policies

- Book override: `inherit`, `require`, `warn`, `full-page`.
- Series override: the same values, stored per library + series.
- Precedence: book override → series policy → global setting.
- UI: **Book → Review policy** and **Settings → Series policies and aliases**.
- API: `PUT /api/books/{id}/review-policy`,
  `PUT /api/series/review-policy`.

### 1.4 One-click audit archive

`GET /api/books/{id}/audit` streams a ZIP containing:

- `README.txt` with source/detector/exporter/review identity;
- `metadata/` panels, report, manifest, overrides, candidates and diagnostics;
- `previews/`;
- `kfx/` output when published.

The source CBZ is deliberately excluded. The book page has a
**Download audit archive** link.

### 1.5 Visual review gallery and page filtering

`GET /books/{id}/gallery` renders preview thumbnails with page number, panel
count, severity and reasons. Filters: severity (`review`, `advisory`, `none`)
and reason substring. Each card links directly to the editor page. Linked from
the book and review pages.

### 1.6 Live page-level conversion progress

Detectors accept a page-progress callback. The worker updates the job stage,
message and percentage after each detected page and during the multipass
dialogue audit. The queue page shows the message and refreshes every 3 seconds
while work is active. Progress events are not written individually to the
event log.

### 1.7 Series aliases

- `series_settings` stores an alias and canonical series name.
- Saving an alias immediately updates existing books and resolves future scans
  through the scanner.
- UI: **Settings → Series policies and aliases**.
- API: `PUT /api/series/alias`.

## 2. Fullmetal Alchemist Vol. 06 evaluation

Source: local read-only CBZ, RTL, multipass ONNX CPU, adaptive framing.

| Metric | Previous cached result | RC4 |
|---|---:|---:|
| Pages | 190 | 190 |
| Panels | 907 | **908** |
| Mandatory review pages | 41 | **11** |
| Advisory pages | not classified | **53** |
| No-flag pages | — | **126** |
| Substantive text boxes | not measured | **789** |
| Omitted substantive text | unknown | **0** |
| Full-page pages | 16 | 16 |

Adaptive framing on this volume (unchanged from the accepted implementation):
mean viewport/source area ratio **1.051**, mean magnification **0.979**,
408/908 expanded viewports and 15 redundant text-panel expansions suppressed.
The previously missed top-right narrative panel on page 187 is recovered
(4 → 5 panels). The bonus/full-page pages remain full-page views, including
pages 185 and 189; a zero-panel full-page view preserves all visible content.

Remaining mandatory review pages: 15, 36, 45, 52, 82, 108, 128, 137, 156, 182,
187. They are predominantly `hole` coverage diagnostics on pages with panels;
they remain mandatory because a coverage hole can indicate omitted artwork.

## 3. Preserved regression result

The previous five-chapter set was rerun into
`~/panelforge-test/results-rc4-regression/` without overwriting the prior
results:

- five chapters, **98 pages, 584 panels**;
- expanded local annotations: **129/129 matched, 0 false positives, 0 merged,
  0 split, 0 missed, mean IoU 0.972, precision/recall/F1 1.0**;
- mandatory review pages reduced from 26 to 8;
- the earlier `results-editor-rc`, `results-multipass` and other result
  directories remain untouched.

## 4. Final validation evidence (2026-12-04)

### Zero-panel FMA pages

- **Page 81** (3600×2700 spread): zero panels, zero mandatory review; delivered
  as one full-page landscape view. All artwork and text on both halves remain
  visible. Book-relative spread detection did not mark this page `is_spread`;
  this is a known orientation/layout limitation, not content omission.
- **Page 88** (1800×2700): zero panels, `full_page`, advisory only; the
  full-page splash and both captions remain visible as one view.

### FMA page 186 reading order

RTL, four rows × two columns; the exported order is row-by-row with the right
column first:

| Ordinal | Source (x, y, w, h) |
|---:|---|
| 1 | 0.54483, 0.151933, 0.395232, 0.182044 |
| 2 | 0.089531, 0.150675, 0.403206, 0.179471 |
| 3 | 0.543533, 0.351169, 0.398234, 0.180733 |
| 4 | 0.090462, 0.349419, 0.401165, 0.179929 |
| 5 | 0.542658, 0.552024, 0.398388, 0.178551 |
| 6 | 0.092751, 0.5493, 0.397545, 0.181489 |
| 7 | 0.540699, 0.750683, 0.399897, 0.188729 |
| 8 | 0.090311, 0.749923, 0.398635, 0.189075 |

Order is top-to-bottom, right-to-left within each row: 1, 2, 3, 4, 5, 6, 7, 8.
This matches the page layout.

### RC3 migration and rollback

A synthetic RC3 installation was created with the RC3 code and v1 schema:
Argon2id administrator, library row, settings (`multipass`, `require`, custom
scan interval), book metadata/output and a revision-3 manual override. Current
code verified:

- migration `v1 → v2` succeeds;
- administrator login with the preserved RC3 password succeeds;
- library path/id, book series/chapter/review state, settings and output remain;
- `overrides.json` remains valid and applies after migration;
- a pre-migration v1 `panelforge.db` backup can be opened and restored.

Backup before upgrade, using the **currently running rc.3 image**:

```bash
docker exec -u 99:100 panelforge \
  panelforge backup /config/backups/pre-rc4-migration.db --config-dir /config
```

(On Unraid use the container console/WebUI; do not use host Docker commands.)

Rollback: stop the container, restore `/config/panelforge.db` from that v1
backup (and matching `/config`/`/metadata` state), start the previous rc.3 image.
Migration v2 is additive; no existing table or column is dropped. Do not
restore only the database while leaving a newer service running.

### Browser suite

All three Playwright/Chromium suites passed locally:

- `auth_check.mjs`: first-run setup, Argon2id login, strong-password policy,
  password change, logout/login, CSRF rejection;
- `editor_check.mjs`: candidate switch, add/move/resize/delete/split/merge,
  undo/redo, zoom editing, Guided View preview, save/re-export, page/book
  approval, persistence;
- `rc4_check.mjs`: series policy, series alias, per-book policy, gallery
  thumbnails and filters, audit ZIP download (`PK` ZIP), editor page load.

### Live page-level progress

A 190-page FMA conversion through the live worker was polled through
`/api/history`. Observed **185 distinct page-progress messages**, including
`detecting page 1/190` (0.152) through `detecting page 190/190` (0.600), then
exporting 0.65, validating 0.85 and publishing 0.95. No backwards progress was
observed. Evidence: `~/panelforge-test/results-rc4-progress.json`. The multipass dialogue-audit callback was removed from
the progress path because it reset the percentage; the queue therefore holds
at 0.60 during that audit and advances to exporting.

### Framing/export invalidation

- RC4 advances the exporter identity to `panelforge-kfx-v3-rc4`.
- Cached detection identities advanced to
  `panelforge-hybrid-v3-recovery` / `panelforge-multipass-v3-recovery`.
- An existing rc.3 book with exporter `panelforge-kfx-v2-cover` is reported as
  `exporter_outdated=true`; `_cached_panels` also rejects its
  `multipass-v2` detection identity, so a normal Convert regenerates detection
  and KFX under the new implementation.

## 5. Tests

Final suite: **156 tests passed**; `ruff check src tests scripts` clean. The new tests
cover review severity, full-page advisory classification, content completeness
and omission, framed-text recovery behavior, per-book/series policy precedence,
series aliases, audit archives, gallery filters, page progress callbacks and
framing-review reconciliation.

## 6. Compatibility and limitations

- Database migration v2 adds `book_settings` and `series_settings`; no existing
  columns are removed.
- No new required environment variables and no Unraid template changes. The
  framing policy remains an optional setting; RC4 usability is managed in the
  WebUI/API.
- Cached detection is invalidated when its hybrid/multipass implementation
  version differs; manual overrides remain preserved and are re-applied.
- Adaptive framing is unchanged from the accepted implementation.
- No physical-Kindle test was performed in this milestone.
- Full-page pages with internal comic panels (for example a bonus strip) stay
  full-page; the content is visible but not panel-zoomed.
- Page-level review classification uses detector reasons and final text
  completeness; art-only missing panels can still be flagged as coverage holes
  and require review.
- Published as a GitHub pre-release and GHCR image; not deployed to Unraid,
  submitted to Community Applications, or tested on a physical Kindle.
