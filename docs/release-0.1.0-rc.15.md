# PanelForge v0.1.0-rc.15 — unified publication Library

Project version: `0.1.0rc15`. Status: **release candidate prepared; not yet
published.**

> Release sequencing note: the repository and GitHub releases currently end at
> `v0.1.0-rc.13`; no RC14 tag, commit or release is present. RC15 was developed
> on that current main. The RC14 CWA confirmation fix was not touched or mixed
> into this release.

## 1. Library and navigation

- Primary navigation is Overview, Library, Queue, Review, Activity and
  Settings. Plan is no longer a top-level workflow; System lives under
  Settings and CWA delivery management lives under Activity.
- Library is series-first: a compact cover grid with a list-view toggle.
- Each series provides Publications, Source archives, Exceptions and Series
  settings.
- Physical volumes, virtual volumes and legacy/manual publications appear in
  one list. Unconverted virtual volumes are visible and queueable.
- Publication rows use volume/chapter labels instead of repeating the series
  name, with numeric volume/chapter sorting.
- Series covers and publication covers come from existing local sidecars only.
  Missing artwork uses a consistent 2:3 placeholder. Page rendering performs no
  synchronous external metadata fetch.

## 2. One conversion authority

- New `service/publications.py` projects the planner and provides
  `queue_publications()`, `validate_book_queue()` and automation eligibility.
- Library, API, bulk actions, scanner automation, job retries, re-exports,
  redetection and editor save-and-export no longer enqueue raw sources that
  bypass grouping, suppression or readiness.
- The commit+queue sequence is process-locked; SQLite's active-job unique index
  remains the database duplicate guard.
- Per-series volume-first/chapter-first mode is persisted in migration v6 and
  used by the planner and scanner.

## 3. Publication details

- Compact header with cover, resolved metadata, independent Coverage,
  Conversion, Review and CWA statuses.
- URL tabs: Summary, Pages & review, Sources, Metadata, Activity.
- Pages and events paginate server-side. Page severity, flagged-only and
  direct preview/editor links are available.
- Covers values, OPF/cover artifacts, logical identity, checksums, detector,
  exporter and framing status are summarized; technical controls are under
  Advanced.
- Primary actions follow state: Review for blocking review, Download for a
  published output, Convert for a ready unconverted publication. Re-export,
  redetection and diagnostic downloads are secondary.

## 4. Source changes and delivery

- Source membership changes, newly complete volumes and resolved missing
  sources are reflected by the next projection/scan.
- A changed published revision is flagged, its old output and CWA record are
  preserved, and automatic queueing does not replace it.
- CWA status, record identifier and errors appear on the publication and in
  Activity → Deliveries.

## 5. UI foundation

- Shared Jinja macros for badges, pagers and empty states; reusable page
  headers, filter bars, tabs, responsive tables, status details and
  confirmation dialog.
- Auth pages use a separate focused shell without the application navigation.
- Mobile layouts avoid document-wide horizontal overflow; operational tables
  collapse or scroll within their own container.
- Warning reasons in publication lists are summarized in an accessible
  `<details>` disclosure rather than repeated as long strings.

## 6. Verification

- Full test suite: **232 passed**.
- `ruff check src tests scripts`: clean.
- Browser suite (`tests/browser/rc15_check.mjs`) against the populated fixture:
  desktop 1440×1000 and mobile 390×844, all changed pages, no document-wide
  horizontal overflow, mobile navigation, confirmation dialog, editor preview
  focus/Escape and return-context checks.
- Screenshots (full-page and actual viewport):
  - `/tmp/pf-ux-shots-rc15/desktop`
  - `/tmp/pf-ux-shots-rc15/mobile`
- The same browser suite passed against the actual built container
  (`/tmp/pf-ux-shots-rc15-container`), and an explicit publication re-export
  queued and completed through the container worker.
- The fixture includes 2,640 publications, 22 synthetic series, a long
  series/title, missing covers, real processed previews and a 189-page
  publication. Zero-byte synthetic previews are handled as unavailable
  artwork, not as evidence of a production preview-generation defect.

## 7. Not changed

Detection algorithms, KFX/KDF structure, Guided Volume geometry, CWA protocol,
Docker mappings/variables, authentication semantics and source archives.
RC16 retains the remaining audit work for Overview, Queue, Review, Activity,
Settings, System and editor usability.
