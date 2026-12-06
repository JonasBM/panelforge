# PanelForge v0.1.0-rc.15 — publication Library + CWA reconciliation

Project version: `0.1.0rc15`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.15` |
| Source commit | `e39b6df` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.15` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Published digest | `sha256:74960f7939636a066401efc7705e03484037016c3c92b451e34ea0882599f36d` |

This is the single combined release replacing the separate RC14/RC15 candidates.
It includes the publication-oriented WebUI, the CWA confirmation/reconciliation
fix, unattended CWA readiness, Mangarr membership freshness and the associated
correctness fixes.

## 1. Publication Library and navigation

- Primary navigation: Overview, Library, Queue, Review, Activity, Settings.
  Plan is no longer top-level; System is under Settings and CWA delivery
  management is under Activity.
- Series-first Library with a cover grid and compact list toggle.
- Series pages provide Publications, Source archives, Exceptions and Series
  settings.
- Physical, virtual, planned/unconverted and legacy/manual publications share
  one catalog. Unconverted virtual volumes are visible and queueable.
- Volume/chapter labels replace repeated series names; numeric sorting is used.
- Covers come from existing local sidecars; missing artwork uses a 2:3
  placeholder. Page rendering performs no synchronous external metadata fetch.
- Mobile filters are collapsible; tables contain their own overflow.

## 2. One conversion authority

- `service/publications.py` projects the planner and supplies
  `queue_publications()`, `validate_book_queue()` and action eligibility.
- Library, API, bulk actions, scanner automation, retries, re-exports,
  redetection and editor save-and-export use the same publication eligibility.
- Displayed `can_queue`/`can_reexport`/`can_redetect`/`can_download` values are
  computed from the same eligibility function used by bulk/server paths.
- Commit+queue is process-locked; SQLite's active-job unique index remains the
  database duplicate guard.
- Per-series volume-first/chapter-first mode is persisted in migration v6.
- Bulk operations show operation-specific counts for queue, re-export and
  download, and distinguish current page, filtered results and all eligible
  publications in the series.

## 3. Publication details

- Compact header with cover, resolved metadata, independent Coverage,
  Conversion, Review and CWA statuses.
- Repeated generic titles are reduced to volume/chapter labels; full metadata
  remains in the Metadata tab.
- URL tabs: Summary, Pages & review, Sources, Metadata, Activity.
- Pages and events paginate server-side with severity/flagged filters and
  direct gallery/editor links.
- Primary actions follow state: Review, Download or Convert. Re-export,
  redetection and diagnostic downloads are secondary.
- Raw editor API errors are translated to readable messages.

## 4. CWA confirmation and reconciliation

- Requests are content-addressed by logical ID + KFX SHA-256; re-submitting an
  unchanged revision reuses the request.
- Reconciliation scans all durable confirmations/errors, recovers late
  confirmations from earlier request IDs, ignores stale revisions, and marks
  mismatched or conflicting confirmations uncertain.
- Pending/submitted handoffs retry the same request; uncertain/failed handoffs
  do not auto-resubmit.
- Explicit operator recovery for an inspected uncertain handoff:
  `panelforge cwa-recover --book-id N --confirm`.
- Readiness age is advisory rather than a daily hard expiry. Adapter/plugin
  schema and version checks remain fail-closed, and the adapter re-checks the
  installed metadata-reader plugin before every managed import.
- Supported reconciliation pass:
  `panelforge cwa-reconcile --config-dir /config [--json]`.

## 5. Mangarr membership freshness

- Page rendering uses cached provider data only (no network I/O).
- Scans refresh cached Mangarr series/membership automatically, including when
  automation is manual.
- Queue/plan write paths force a provider refresh before eligibility decisions.
- Changing the Mangarr URL clears the provider cache and verified series links;
  credential replacement/clearing also invalidates the provider cache.
- Source changes are picked up by scan refresh and the on-demand publication
  projection.

## 6. Verification

- Test suite: **250 passed**.
- `ruff check src tests scripts`: clean.
- Browser suite (`tests/browser/rc15_check.mjs`): desktop 1440×1000 and mobile
  390×844, all changed pages, no document-wide horizontal overflow, mobile
  navigation, confirmation dialog, editor preview focus/Escape, return-context,
  grid/list and bulk scope checks.
- Screenshots (actual viewport + full page):
  - `/tmp/pf-ux-shots-rc15/desktop`
  - `/tmp/pf-ux-shots-rc15/mobile`
  - built-container run: `/tmp/pf-ux-shots-combined-container`
- Synthetic fixture: 2,640 publications, 22 series, long title/series names,
  missing covers, real previews and a 189-page publication.
- Real processed publication: HxH Vol. 38 KFX/OPF/cover and a real PanelForge
  service output.
- Official CWA v4.0.8 / Calibre 9.1.0 isolated acceptance:
  - normal submission confirmed with one Calibre record;
  - lost confirmation after import: same-request retry recovered confirmation,
    still one record;
  - late confirmation from an earlier request ID recovered correctly;
  - explicit uncertain HxH recovery (`cwa-recover`) confirmed the existing
    CWA record without creating a duplicate;
  - advisory stale readiness (48 h) stayed accepted while version checks still
    failed closed.
- Real HxH Vol. 38 re-export through the publication queue preserved source
  archives and used the committed logical identity; no duplicate CWA record
  was created.
- Final combined image built and exercised before publication
  (`panelforge:combined-final`); version `0.1.0rc15`; browser suite and
  `cwa-reconcile` passed inside the image.
- The tag workflow passed and published the versioned and `latest` images with
  digest `sha256:74960f7939636a066401efc7705e03484037016c3c92b451e34ea0882599f36d`.
- The published image itself passed the browser suite and `cwa-reconcile`;
  screenshots: `/tmp/pf-ux-shots-rc15-published`.

## 7. Assets

> Superseded: the adapter shipped with this release (`1.0.0`) had a strict
> post-import title comparison. Use the corrected `1.0.1` adapter from
> `docs/release-0.1.0-rc.16.md`.

The CWA asset version remains `1.0.0`; the fix is in PanelForge's outbox and
reconciliation layer and remains compatible with the RC13/RC14 assets.

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.0.py` | `4e765ac292dbccafd2d14c36ddc1a58462c1a6d9f5e9e8956fb7e2104eb56525` |
| `manifest.json` | `d826b07b670a529d8e350cc1a4b24c1d844cca618a942c2a37ff13845d0f9f0c` |

## 8. Deployment and recovery

- No new Docker mappings or environment variables. The five existing mappings
  are unchanged.
- Existing assets remain compatible; `/config` data, detection caches, manual
  override files and published outputs are preserved.
- `adapter-ready.json` no longer needs a daily manual refresh. Freshness is
  shown as an advisory flag; versions and the per-import plugin check remain
  fail-closed.
- Reconcile: `panelforge cwa-reconcile --config-dir /config [--json]`.
- Inspected uncertain record: `panelforge cwa-recover --book-id N --confirm`.
  This re-evaluates the same KFX revision through the adapter; it does not
  bypass identity/checksum checks or overwrite an existing CWA record.
- Unchanged: detection algorithms, KFX/KDF structure, Guided View geometry,
  CWA library-writer boundary, authentication and source archives.
