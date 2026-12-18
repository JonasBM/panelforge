# PanelForge — persistent project instructions

## Objective

CBZ → real comic panel detection → native Kindle KFX with genuine
publisher-defined Guided View regions. Conventional CV is CPU-only and remains
the default. An optional specialist ONNX/NCNN model may use the host AMD iGPU
through Vulkan; one Linux Docker container, no CUDA/PyTorch/LLM/external AI
service at runtime, no jailbreak, no Kindle Create dependency.

The distinguishing feature is **actual panel rectangles and reading order**
embedded as publisher panels, not quadrant virtual panels and not one cropped
page per panel.

## Current phase (2026-12-02)

- **RC19 mixed chapter mode (2026-12-06):** per-series publication modes are
  now Volume-first (strict), Mixed (physical volume archives plus standalone
  chapters, no synthetic virtual volumes) and Chapter-first. Mixed makes
  uncollected recent chapters and chapters from incomplete volumes queueable
  while preserving physical volumes; saving review policy `inherit` or
  removing an alias no longer deletes the selected mode. Verified on built and
  published images with One Piece Vol. 01 + Ch. 1202. Published as
  `v0.1.0-rc.19` (GHCR digest
  `sha256:1b26723b7a6243d6dbef94f7453712514d130d300f221a81ca029fc19388aa83`).
  See `docs/release-0.1.0-rc.19.md`.
- **RC18 CWA catalog correction (2026-12-06):** adapter `1.0.2` validates unique
  logical identity, immutable identifiers and KFX checksum, then corrects only
  authoritative series/index through supported `calibredb set_metadata` when
  CWA enrichment supplied wrong catalog values. It preserves display/provider
  enrichment, re-reads and strictly validates before confirmation. Verified
  with actual CWA auto metadata returning index 3 for HxH Volume 9; first
  import, existing uncertain recovery and repeated recovery preserve the CWA
  record. Published as `v0.1.0-rc.18` (GHCR digest
  `sha256:7b2ff9e00c972d48cdb0d843f7efde96cdc3881177d0511986ad3c42e3b48136`).
  See `docs/release-0.1.0-rc.18.md`.
- **RC17 Library/cache fix (2026-12-06):** production used stale unversioned
  `/static/style.css` from an existing cache. CSS/JS/icon URLs now carry a
  content hash, and the upgrade path was tested with a warmed persistent
  browser cache. The series index is a single compact sortable/searchable
  table (Series, Organization, Publications, Ready, Blocked, Converted,
  Delivered); the cover grid/list toggle and series thumbnails are removed.
  Series covers remain only in publication details. Published as
  `v0.1.0-rc.17` (GHCR digest
  `sha256:311a0b94788c3f065beba1e01aac4cfa60f32da990afecf0b727c24c9ab7452a`).
  See `docs/release-0.1.0-rc.17.md`.
- **RC16 CWA identity fix (2026-12-06):** adapter `1.0.1` uses one shared
  imported-identity validator for first import and existing-record
  reconciliation: unique logical ID, KFX checksum, immutable source/volume
  identifiers, series and series index. CWA title/author/description/cover
  enrichment is allowed. Pre-import OPF/request integrity remains strict.
  Tested with actual CWA automatic metadata fetching and a deterministic
  provider; first import confirms without recovery, while wrong series/index,
  missing identifiers, checksum conflicts and duplicate logical records are
  blocked. Published as `v0.1.0-rc.16` (GHCR digest
  `sha256:78e87c4cf24636d7f5564f292b255c70cab6d9a1a7be8da97c3cfce07c7c058d`).
  See `docs/release-0.1.0-rc.16.md`.
- **RC15 unified publication Library (2026-12-06):** Library is now the
  primary series-first publication interface (cover grid plus compact list),
  with Publications, Source archives, Exceptions and Series settings per
  series. Physical, virtual and legacy/manual publications share one catalog;
  unconverted virtual volumes are visible before commit. The planner remains
  the backend identity/coverage authority with no second persistent
  projection; page renders use cached provider data only. All queue paths
  (Library, API, scanner automation, retries, re-export, redetection, editor)
  go through `service/publications.py` and its process lock plus the existing
  atomic queue insert. Per-series volume-first/chapter-first mode is stored by
  migration v6. Publication details use compact Summary/Pages/Sources/
  Metadata/Activity tabs with paginated pages and events; review, coverage,
  conversion and CWA states are independent; primary actions are Review,
  Download or Convert, with technical actions secondary. Plan is removed from
  top-level navigation; System is under Settings and CWA delivery management
  is under Activity. Published as `v0.1.0-rc.15` (GHCR digest
  `sha256:74960f7939636a066401efc7705e03484037016c3c92b451e34ea0882599f36d`).
  See decision 0023 and `docs/release-0.1.0-rc.15.md`.
- **RC14 CWA confirmation/reconciliation (2026-12-06):** CWA requests are
  content-addressed by logical ID and KFX SHA-256; re-submitting an unchanged
  revision reuses the request. Reconciliation scans all durable
  confirmation/error files, recovers late confirmations from earlier request
  IDs, ignores stale revisions, and marks mismatched or conflicting
  confirmations uncertain. Pending/submitted handoffs retry the same request;
  uncertain/failed handoffs do not auto-resubmit. The supported operator pass
  is `panelforge cwa-reconcile --config-dir /config [--json]`; inspected
  uncertain records can be explicitly re-evaluated with
  `panelforge cwa-recover --book-id N --confirm`. Readiness age is advisory,
  while schema/version checks and the adapter's per-import plugin check remain
  fail-closed. See decision 0024. This is released together with RC15 as
  `v0.1.0-rc.15`.
- **RC13 virtual publication fixes (2026-12-05):** virtual volumes now use the
  shared physical metadata pipeline with planner volume identity (title,
  series, volume, edition, language) and provider enrichment; OPF includes
  author/language/series index/edition/IDs/logical ID/cover. The virtual book's
  own detection cache is validated by ordered composite checksum, page count
  and detector identity, and survives metadata/framing/review-policy changes;
  chapter caches and detection are fallbacks. Review-blocked publication emits
  `review_blocked`, no output path/checksum and no CWA handoff; only committed
  validated output is eligible. The CWA adapter tolerates surrounding Calibre
  CLI output when reading library JSON. Verified against official CWA
  v4.0.8/Calibre 9.1.0. Published as `v0.1.0-rc.13` (GHCR digest
  `sha256:f519f45c45307d6b1e142ed1e24753348460fc8e416b28db5a78083e8fda6d86`).
  See decision 0022 and `docs/release-0.1.0-rc.13.md`.

- **RC12 canonical planning (2026-12-05):** numeric volume/chapter identities
  use exact decimal canonicalization while display strings remain separate.
  Planner grouping, suppression, sorting and logical IDs are canonical, so
  physical/virtual duplicates cannot coexist. Mangarr membership returns
  explicit provider/auth/series/membership/missing/open/overlap/complete states;
  HxH 391–400 requires complete Mangarr membership for volume 38. Full chapters
  and decimal splits are resolved with provider titles/membership and page-count
  evidence, with unresolved sources retained and not queueable. Series aliases
  and verified provider IDs are applied; the special-edition booklet keeps its
  parent series. Planner pages expose ready/status filters and only ready items
  can be queued. A 2,621-book plan renders in ~72 ms. Published as
  `v0.1.0-rc.12` (GHCR digest
  `sha256:00f193ccecfabc62a0c96d66f987d61dc0b36ca42690265cd686dbcd14e15926`).
  See decision 0021 and `docs/release-0.1.0-rc.12.md`.

- **RC11 planner/credentials (2026-12-05):** fixed `/plan` HTML 500 caused by
  Jinja resolving `plan.items` to the dict method; plan templates use explicit
  key access, and authenticated page-render tests cover empty/populated/
  virtual/suppressed/ambiguous plans. Planning uses a bulk book/metadata join,
  distinct-series query and precomputed Mangarr mappings; a 2,621-row plan
  renders in ~65 ms locally. Mangarr URL and API key are managed together in
  Settings; the key is stored in `/config/credentials.json` (0600), never
  returned or rendered, and can be tested, replaced or cleared. The Unraid
  template now has only PUID, PGID and TZ environment variables. Published as
  `v0.1.0-rc.11` (GHCR digest
  `sha256:ca150d81332feebfbf502b19c69b3a59e5f83f94c5a1b2e5254fda9bde23e101`).
  See `docs/release-0.1.0-rc.11.md`.

- **RC10 clean configuration/auth (2026-12-05):** removed pre-release
  compatibility code: setup-token cleanup, auth-record epoch fallbacks, legacy
  `PANELFORGE_AUTH_TOKEN`, application environment seeding, storage-layout
  migration, RC6 CWA settings handling and the CWA source-identifier fallback.
  Authentication is session-only; settings come from defaults or
  `/config/settings.json`; `PANELFORGE_CONFIG` and the Mangarr API key secret
  remain. SQLite migrations and publication recovery are retained. Published
  as `v0.1.0-rc.10` (GHCR digest
  `sha256:2452344024b32bce4d4bda678b359f9aa521572fd4ddef8185a47c413766c46e`).
  See decision 0019 and `docs/release-0.1.0-rc.10.md`.

- **RC9 tokenless setup (2026-12-05):** first-run setup is shown automatically
  when no administrator exists and requires only username/password/confirmation.
  Setup tokens and `PANELFORGE_SETUP_TOKEN` are removed; creation is atomic;
  `/setup` is disabled after creation. `panelforge reset-password` is
  interactive, updates the Argon2id hash, bumps the session epoch and signs out
  all existing sessions without restart. Existing administrators are preserved
  and obsolete setup-token files are removed. Published as `v0.1.0-rc.9`
  (GHCR digest
  `sha256:2fbd0d4ce5b7d32c597b2341966629812f25289ae189c8b0cfc0348eef0eed52`).
  See `docs/auth.md`, decision 0018 and `docs/release-0.1.0-rc.9.md`.

- **RC8 configuration ownership (2026-12-05):** Docker configuration is limited
  to deployment infrastructure (mounts, host port, PUID/PGID, timezone,
  resource limits, optional `/dev/dri`, masked Mangarr secret). Detector,
  review/framing, inference backend, software-Vulkan permission, session
  lifetime, secure cookies, metadata enrichment, Mangarr URL, CWA integration,
  automation policies and library direction are saved in
  `/config/settings.json` and edited in the WebUI. Legacy environment variables
  seed only a brand-new installation and never override saved settings.
  `PANELFORGE_AUTH_TOKEN`, `PANELFORGE_MANGARR_API_KEY` and
  `PANELFORGE_SETUP_TOKEN` remain runtime-injected secrets. Published as
  `v0.1.0-rc.8` (GHCR digest
  `sha256:758d42ede1c90768b6656afec216f3389e5e794d2f4d6484f97e415bea4fd7fc`).
  See `docs/configuration.md` and decision 0017.
- **RC7 release (2026-12-05):** `v0.1.0-rc.7` published as a GitHub
  pre-release and GHCR image, digest
  `sha256:7df3c551ec9bd0e3ad3ca7217416f61106685c552bed00dc09204b930ac2e6fb`.
  Storage consolidation, logical identity/planner, AVIF and the CWA exchange
  adapter were published; not deployed. See `docs/release-0.1.0-rc.7.md`.

- **Phase 1 accepted:** the two Phase 1 PoC KFX files passed physical Kindle
  Guided View (12th-gen Paperwhite Signature, firmware 5.20.2.0.1,
  non-jailbroken), user-reported via the coordinator. See
  `docs/device-validation.md`. The core exporter structure is **frozen**; do
  not replace or alter it without a demonstrated requirement and a new device
  test. The 2026-12-02 expanded-viewport and cover-reference uses are pending a
  new physical test.
- **Phase 2 implemented:** default CPU automatic detection (recursive
  gutter/whitespace segmentation, region-level refinement, Kumiko second
  candidate/evidence, text/credits page classifier, book-relative spread
  detection, RTL X-Y-cut ordering, explicit review/full-page policy),
  automatic metadata and KFX, numbered previews, reports, batch, Docker
  dependencies.
- **PDOC cover fix (2026-12-03, device-confirmed):** physical Kindle testing
  showed PDOC thumbnail/Guided View pass and EBOK thumbnail fail. Production
  now emits PDOC with a stable per-book ASIN/content_id, retains flat `$224`,
  adds `$214` thumbnail resource, and preserves `$424`/cover page bytes.
  Exporter identity is `panelforge-kfx-v2-cover`; existing outputs show
  `exporter_outdated`. CA preparation is in `unraid/panelforge.xml`,
  `ca_profile.xml`, `unraid/panelforge-icon.png`, `docs/install.md`.
- **Adaptive content-first framing (2026-12-03, local only):** automatic
  panels now default to a source-tight viewport; expansion is asymmetric and
  only for associated balloon/caption content crossing the boundary, with no
  uniform context. The window uses zero uniform margin (full width for wide
  panels); legacy 1.2%/3% framing is selectable. Conservative ownership
  suppression removes a non-owner expansion only when one owner contains the
  complete glyph/balloon, the non-owner has no meaningful clipped glyph
  fragment, and ownership is certain; reading order breaks ties. Framing is
  applied after cached detection and never reruns inference. Manual viewport
  overrides are preserved. Local cached evaluation (584 panels) reports mean
  viewport/source area 1.070, text coverage 815/815, 500 full-width windows
  versus 1.163, 814/815 and 0 for legacy; 34 redundant text-panel expansions
  are suppressed. See `docs/adaptive-framing.md` and decision 0016. Not
  device-tested.
- **Production usability additions (2026-12-03, local only):** Settings can
  queue a confirmed bulk cached re-export of converted/needs-review books
  (`POST /api/books/reexport`, `{"confirm": true}`); this re-frames from cached
  detection and never runs inference. The book page/API reports the framing
  policy recorded by the last export and flags a mismatch with the current
  setting. `scripts/audit_framing_visual.py` generates per-panel expansion
  reasons, adaptive/legacy KFX, final-KFX geometry comparisons and page
  overlays without changing the algorithm.
- **RC4 production usability (2026-12-03, local only):** review pages are
  classified `review`/`advisory`/`none`; only blocking pages hold publication.
  Per-book and per-series review policies override the global setting
  (`book_settings`, `series_settings`; precedence book → series → global), and
  series aliases canonicalise existing/future books. The WebUI has a filtered
  page gallery, live per-page queue progress and a one-click audit ZIP. Content
  completeness is measured on all substantive text; framed low-confidence text
  panels are recovered without a general model union. FMA Vol. 06: 190 pages,
  908 panels, 11 mandatory review pages (from 41), 0 omitted substantive text.
  Previous five-chapter annotations preserved at 129/129, 0 FP, IoU 0.972. See
  `docs/release-0.1.0-rc.4.md`.
- **RC7 implementation review candidate (2026-12-05, local only):** storage
  consolidated under `/panelforge` (`Books/`, `Metadata/`) with one restricted
  `/exchange` mount; RC7 adapter/metadata-reader assets are administrator-owned.
  Migration v5 adds logical identity/source revision tables; volume-first
  planning and virtual-volume assembly reuse chapter caches without intermediate
  CBZ; AVIF pages decode and export. CWA adapter tested against official CWA
  v4.0.8/Calibre 9.1.0. Not published, deployed or bulk-run. See
  `docs/release-0.1.0-rc.7.md`, `docs/organization.md`, `docs/cwa-integration.md`.
- **Metadata preservation/export (2026-12-04, RC5):** raw ComicInfo and
  exact series/volume/chapter are preserved; filename parsing fixes
  volume-only names and never produces an author. Optional Mangarr public API
  matching plus AniList/MangaUpdates enrichment use a persistent series cache.
  Each published KFX gains a source-cover OPF/metadata sidecar and manifest v2
  hashes. Calibre import is an external `calibredb add --empty` →
  `set_metadata OPF` → `add_format KFX` handoff; CWA remains separate and its
  database is never accessed. FMA Vol.06 pilot: 190 pages/908 panels, actual
  page-1 JPEG cover, author enriched, OPF/KFX valid. Published as
  `v0.1.0-rc.6` (GHCR digest `sha256:4ecfb4bb…ae79`). See
  `docs/metadata.md`, `docs/metadata-export.md`, `docs/calibre-cwa.md`.
- **Persistent CWA integration (RC6, superseded by RC7):** RC6 used two plugins
  and a receipt plugin. RC7 replaces the installer/receipt with a restricted
  `/exchange`, an administrator-owned adapter and one metadata-reader asset.
- **Metadata provenance fix:** absent ComicInfo no longer reports
  `metadata_source=comicinfo`.
- **Calibre integration pilot prepared (2026-12-04, local only):** an isolated
  package at `~/panelforge-test/calibre-pilot/` includes the pilot KFX/OPF/
  cover/metadata, checksum manifest, idempotent importer, validation runner and
  synthetic Vol.07/Ch.001.5 collision fixtures. It is exercised only against a
  fake `calibredb`; the real Calibre 9.1.0 run inside CWA is pending. CWA
  ingest auto-converts and lacks OPF-sidecar input; uncoordinated `calibredb`
  writes to a live CWA library are not assumed safe.
- **Visual panel editor (2026-12-03, local only):** the Review WebUI now has a
  canvas editor with activation and zoom rectangles, per-page candidate
  switching, add/move/resize/delete/split/merge, order edits, undo/redo,
  page/book approval, reset and simulated Guided View preview. Corrections are
  atomic, checksum-bound, revision-checked `overrides.json` entries applied
  after cached or fresh detection. `review_policy` defaults to `require` and
  holds KFX publication until approval. Browser and API tests are included;
  no physical-Kindle test was performed.
- **Multipass audit candidate (2026-12-02, local only):** `--detector multipass`
  adds conservative light-gutter boundary evidence, framed blank-strip
  preservation, banner/thin removal, unsupported-division merging and an
  independent dialogue-coverage report. Six second-audit failure pages are
  corrected; final local KFX are in `~/panelforge-test/results-multipass/`
  (98 pages, 590 panels). Expanded annotations are regression/tuning data, not
  an unseen benchmark. Not device-tested.
- **Hybrid/model evaluation (2026-12-02, local only):** optional YOLO26 ONNX
  CPU (`--detector model`) and hybrid YOLO26 + targeted CV (`--detector
  hybrid`) are implemented. On nine locally annotated pages the hybrid matches
  47/47 panels (0 merged/split/missed, mean IoU 0.920) versus 44/47 for YOLO26;
  the crossing balloon on Daemons 0003.1 p12 is contained 1/1. Final local KFX
  are in `~/panelforge-test/results-hybrid/` (98 pages, 589 panels), with all
  source page bytes preserved (JPEG pass-through, lossless PNG). This is not
  physical device evidence; Phase 2 remains not accepted.
- **Phase 2 evaluated and revised after device feedback (2026-12-02):**
  physical Guided View worked, but panel merging (HxH 0394 pages 4/5,
  Daemons 0003.1 page 3) and missing covers were reported. Region refinement,
  merge-aware review, RTL XY-cut ordering, cover `$424` retention and explicit
  ComicInfo/`--cover-page` selection were implemented. Revised KFX (all five
  chapters; 541 panels) are in `~/panelforge-test/results-phase2b/`; the test
  package is `~/panelforge-test/results-phase2b/KINDLE_TEST.md`. The previous
  results remain untouched in `~/panelforge-test/results/`.
  Automatic KFX is **not device-tested**; do not claim Phase 2 accepted.
- **Persistent service implemented:** scanner, SQLite queue/history, automation
  policies, separate worker process, safe publication/reconciliation, manual
  overrides, reindex/backup, FastAPI/Jinja WebUI, health check, service Docker.
- **Not implemented:** manual panel editor UI, chapter aggregation, optional
  Calibre ingest, actual Unraid deployment.

Read `docs/handover.md` first, then `docs/detection-quality.md`,
`docs/research.md` and `docs/kfx-guided-view.md`.

## Evidence discipline (mandatory)

Always label findings as one of:

- documented upstream claim;
- source-code evidence;
- local build/execution;
- automated test;
- independent parser cross-check;
- physical Kindle verification;
- unverified assumption.

"Guided View works on the Kindle" is established only for the two Phase 1 PoC
files (user-reported). It is **not** established for automatic Phase 2 KFX. A
structurally valid KFX, or the presence of `yj_publisher_panels` metadata, is
not device proof for a new structure or a new detected book.

Before recommending a new dependency: read its source/docs, verify the claimed
function, license, target-environment compatibility, and input/output fit,
then test locally and record the result.

## Hard constraints

- Run natively on Linux AMD64; one Docker container. Default inference is
  ONNX Runtime CPU; optional NCNN Vulkan uses `/dev/dri/renderD128` only when
  mapped by the user.
- No privileged mode, no ROCm, no `/dev/kfd`, no NVIDIA runtime, no Docker
  socket, no added capabilities; Vulkan userspace libraries are packaged in
  the image.
- Non-root execution; PUID/PGID (Unraid nobody:users = 99:100).
- Source archives are read-only and must remain byte-identical. Never extract
  them into the repository or modify them.
- All application paths configurable; never hardcode Unraid host paths in
  application logic.
- Do not modify or operate the Unraid server, production libraries, containers,
  VMs or hardware from this repository. All Unraid operations go through the
  WebUI; do not instruct the user to use host `docker`/`docker compose`/local
  builds on Unraid.
- Do not commit copyrighted manga, extracted pages, credentials, production
  paths or private configuration. Synthetic or appropriately licensed fixtures
  only. Pepper & Carrot (CC-BY 4.0) and xkcd (CC BY-NC 2.5) evaluation pages
  are local-only and must not be committed.
- Do not add AI model downloads or external conversion services.
- Do not use Send to Kindle as a required path; direct USB/MTP KFX sideload is
  the initial delivery.

## Rejected approaches (do not repeat)

- KCC Cloud KFX: produced EPUB, not native KFX; no custom panels.
- KCC 13.0.3 KFX/MOBI workflow: missing KindleGen, no custom panels.
- Kumiko alone as the automatic detector: executed successfully but merged
  panels on P01, over-split P02/P05 and produced false panels on the credits
  page. Keep the conservative gutter result and region refinement primary;
  Kumiko is a second candidate and refinement evidence, not a count-based
  authority.
- kckfxgen virtual panels: quadrant-only; not the feature. Its container path
  was useful evidence; it is not a dependency.
- Kindle Create as a mandatory runtime dependency: proprietary and not Linux.
- Bokai as the primary exporter: unproven KFX container on device, CLI lacks
  KFX output, enables virtual panels unconditionally. It is a cross-check.
- Enabling Pannello's model fallback by default: downloads weights, violates
  CPU-first/no-external-service and reproducibility. Use `--fallback none` or
  Kumiko directly if Phase 2 proceeds.

## Technical decisions

- Primary KFX route: author a Kindle Create-style KDF (SQLite Ion fragments)
  and serialize with the vendored calibre KFX Output `kfxlib`
  (`src/panelforge/_vendor/kfxlib`, GPLv3, unmodified). The structure passed
  device validation and is frozen; protect it with the regression test. See
  `docs/decisions/0002-kfx-export-path.md`.
- Panel structure: region (`ordinal`, `activate`) → `zoom_target` → window →
  image; `yj_publisher_panels` in both `book_metadata` and `content_features`.
  Do not set `virtual_panel` in the primary export.
- Geometry: separate `source`, optional `viewport`, `window`, `image`.
  `source` remains the tap region. Automatic framing defaults to adaptive:
  `viewport == source` until an associated balloon/caption crosses a boundary,
  then expands only the crossed sides (0.4% content pad). There is no blanket
  context. A crossing balloon is assigned to both panels and overlapping
  viewports are allowed; conservative ownership can suppress the non-owner
  expansion when the complete dialogue is already contained by the owner and
  no meaningful glyph fragment is clipped. The adaptive window has zero
  uniform margin, so wide
  panels reach full width; `legacy` restores the 1.2% context and 3% window
  margin. CV `kumiko` still computes its detector-level bridge evidence, but the
  final adaptive framing pass is text-evidence-driven; use the legacy policy
  when reproducing the old CV viewport. Window
  matches viewport aspect; image formula `(-x/w, -y/h, 1/w, 1/h)`. Manual
  viewport overrides are never re-framed. See `docs/adaptive-framing.md`,
  `docs/decisions/0003-panel-geometry.md` and decision 0016. Adaptive framing
  is not device-tested.
- Inference: `--detector model` defaults to ONNX Runtime CPU; NCNN runs the
  same decode/NMS/postprocessing. Do not treat Vulkan and ONNX as different
  detectors; preserve coordinate/detection parity and record the actual
  backend. Model weights are bundled, never downloaded at runtime. Licence:
  model is AGPL-3.0 (Manga109-s attribution). See
  `docs/decisions/0009-inference-backend.md`.
- Covers: keep the flat metadata `$258.$424` cover reference (only remove
  `$224` ASIN). ComicInfo `FrontCover` selects the cover, page 1 is the
  fallback, `--cover-page N` overrides. No separate `$214` thumbnail is
  authored; library thumbnails need device verification.
- Reading order: RTL uses a recursive X-Y cut over panel rectangles (rows
  top-to-bottom, columns right-to-left); LTR retains the row algorithm.
- Schema: `panelforge.panels` v1 in `src/panelforge/models/panels.py`.
  Pannello output must be normalised, never exposed as the model.
- Detection: `kumiko` (CPU CV) remains the default. The optional `hybrid`
  detector keeps YOLO26 ONNX CPU proposals primary and applies only targeted CV
  additions, splits and false-split repairs; it rejects balloon-only and
  cross-panel proposals, resolves parent overlaps by splitting, de-overlaps
  the final rectangles, and records every decision plus raw proposals in
  diagnostics. It never uses a general model/CV union. Cross-panel proposals
  and balloon-only candidates are rejected. Coordinates are full precision;
  source JPEG/PNG bytes are preserved. See `docs/decisions/0010-hybrid-detection.md`.
  Recursive X-Y cut on page-background white is the CV primary. A
  region-level refinement pass (`detection/refine.py`) recovers side-by-side
  panels using paired frame lines and interrupted gutters, with a framed-panel
  gate for borderless Western art. Kumiko is always run as a second candidate
  and as refinement evidence; its own boxes replace the gutter result only when
  the gutter result still contains a valid unused split and Kumiko found more
  panels. A single panel is never a successful multi-panel detection; it
  becomes full-page. Text/credits pages become full-page. Review/full-page
  fallback is explicit; `possible_merged_panel` is emitted only for a valid
  unused split. See `docs/decisions/0005-detection-backend.md` and
  `docs/detection-quality.md`.
- Service: FastAPI + stdlib sqlite3 (WAL), separate worker **process**,
  scanner thread, staged cross-filesystem publication with manifests,
  SQLite-backed recovery and reindex. See decisions 0006/0007 and
  `docs/database.md`, `docs/operations.md`.
- Auth: application-managed administrator with Argon2id hash, first-run setup
  token, HttpOnly/SameSite session cookies, expiry, CSRF protection and a
  configurable strong-password policy (12 characters, enabled by default);
  optional legacy HTTP Basic token for explicit existing installations. Never
  persist or expose passwords, hashes, setup tokens or session secrets. Never
  expose filesystem paths or writes to clients.
- Licence: AGPL-3.0-or-later, because kfxlib is GPLv3 and Kumiko/Pannello are
  AGPL. See `docs/decisions/0001-license.md`.

## Repository map

```text
src/panelforge/
  cbz.py              safe archive access, natural order, ComicInfo
  imaging.py          upright JPEG encoding, pass-through, spread detection
  models/panels.py    schema, geometry, validation
  detection/          manual + full-page; gutters.py, refine.py, kumiko.py (hybrid),
                      inference.py, model.py, ordering.py
  service/            settings, db, scanner, queue, worker, publication, overrides,
                      reindex, FastAPI/WebUI templates
  exporters/kdf.py    KPF/KDF authoring, publisher panels
  exporters/kfx.py    kfxlib serialization, atomic output
  validation/kfx.py   structural KFX validation
  pipeline.py         orchestration, source hash check, staging
  benchmark.py        ONNX/NCNN CPU/Vulkan benchmark and parity report
  cli.py, doctor.py, config.py, preview.py
  _vendor/kfxlib/     GPLv3 calibre serializer (unmodified)
  _vendor/yj_symbols.py
tests/                unit + integration + service (125 tests); browser/ Playwright
scripts/make_poc_fixtures.py
artifacts/poc/        generated PoC books and KFX (KFX gitignored)
models/panelforge-panel-yolo26n/  pinned AGPL model ONNX/NCNN + manifest
unraid/panelforge.xml
```

## Commands

```bash
source .venv/bin/activate
pytest -q
ruff check src tests scripts
python scripts/make_poc_fixtures.py
panelforge doctor
panelforge inspect artifacts/poc/PoC-Western.cbz
panelforge convert artifacts/poc/PoC-Western.cbz \
  --panels artifacts/poc/PoC-Western.panels.json \
  --output artifacts/poc/PoC-Western.kfx
panelforge convert input.cbz --detector kumiko --cover-page 1 --output out.kfx
panelforge convert input.cbz --detector hybrid --inference-backend onnx-cpu \
  --output out.kfx --previews previews/ --report report.json
panelforge convert input.cbz --detector multipass --inference-backend onnx-cpu \
  --output out-multipass.kfx --previews previews/ --report report.json
panelforge validate artifacts/poc/PoC-Western.kfx \
  --panels artifacts/poc/PoC-Western.panels.json \
  --input artifacts/poc/PoC-Western.cbz
panelforge serve --config-dir /config
panelforge scan --config-dir /config
panelforge worker --config-dir /config
panelforge backup /config/backups/panelforge.db --config-dir /config
panelforge reindex --config-dir /config
panelforge detect input.cbz --detector model --inference-backend onnx-cpu \
  --output panels.json
panelforge inference-benchmark /input/manga --backends onnx-cpu,ncnn-cpu,ncnn-vulkan
panelforge detect input.cbz --detector kumiko --output panels.json \
  --previews previews/ --report report.json
panelforge convert input.cbz --detector kumiko --output out.kfx
python scripts/evaluate_samples.py /path/to/samples /path/to/out --convert
python scripts/evaluate_annotations.py annotations.json before/ after/
docker build -t panelforge:local .
docker run --rm --user 1000:1000 -v "$PWD/artifacts/poc:/data:ro" \
  -v /tmp/pf-out:/output panelforge:local convert /data/PoC-Western.cbz \
  --panels /data/PoC-Western.panels.json --output /output/x.kfx
```

Tests build real KFX files; the `slow` marker covers those (about 1–2 s each).

## Current next milestone

1. Run the optional model in the container on Unraid after mapping
   `/dev/dri/renderD128`; confirm doctor/System report the Radeon 610M as
   hardware, benchmark ONNX CPU vs NCNN Vulkan, and record the numbers. Do not
   use privileged mode, ROCm or `/dev/kfd`.
2. Device-test the revised automatic CV KFX using
   `~/panelforge-test/results-phase2b/KINDLE_TEST.md`; start with HxH 0394 and
   Daemons 0003.1. Specifically check pages 4/5/6 (HxH), Daemons page 3,
   library cover thumbnails, preserved page 1 and panel order.
2. Record failures, fix with conventional CV only, keep Western/synthetic
   regression fixtures and the local annotated pages.
3. Validate deployment of the service image through the Unraid WebUI, then
   verify persistence/restart/backup and resource limits in production.
4. Only then declare Phase 2 accepted and promote a release.
5. The visual editor is implemented. Next: exercise it against production-like
   books, then chapter aggregation and optional Calibre ingest.

## Working style

- Prefer existing reliable implementations over rewriting KFX encoding.
- Keep the exporter replaceable; the model and CLI are the stable interfaces.
- Preserve source files and use atomic output publication.
- Report failures clearly; never silently substitute incorrect panels.
- Do not commit or push unless the user asks.
- The configured repository is public: `https://github.com/JonasBM/panelforge`;
  GHCR uses the lower-case `jonasbm` path. Do not publish a `latest` tag.
