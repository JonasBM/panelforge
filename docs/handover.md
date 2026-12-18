# Handover — Phase 1 accepted, Phase 2 revised after device feedback

Date: 2026-12-05. Repository: `https://github.com/JonasBM/panelforge`.

## 1. Bottom line

- **RC19 mixed chapter mode (2026-12-06):** per-series Volume-first, Mixed
  (physical volumes + standalone chapters, no virtual volumes) and
  Chapter-first modes. Mixed unblocks ongoing uncollected chapters without
  dropping existing physical volumes. Series-mode persistence bug fixed.
  Published as `v0.1.0-rc.19` (GHCR digest
  `sha256:1b26723b7a6243d6dbef94f7453712514d130d300f221a81ca029fc19388aa83`).
  See `docs/release-0.1.0-rc.19.md`.
- **RC18 CWA catalog correction (2026-12-06):** adapter `1.0.2` uses shared
  immutable identity validation and corrects only authoritative series/index
  after CWA metadata enrichment, preserving enriched title/author/provider IDs
  and the existing CWA record. Actual CWA auto-metadata test with wrong index
  passed first import and existing/repeated uncertain recovery without
  duplicate. Published as `v0.1.0-rc.18` (GHCR digest
  `sha256:7b2ff9e00c972d48cdb0d843f7efde96cdc3881177d0511986ad3c42e3b48136`).
  See `docs/release-0.1.0-rc.18.md`.
- **RC17 Library/cache fix (2026-12-06):** the production layout regression was
  caused by stale unversioned CSS. Static assets now use content-hash URLs;
  the Library is a compact sortable/searchable series table without covers or
  grid/list controls. Covers remain in publication details. Tested on the
  published image and with a warmed persistent browser cache. Published as
  `v0.1.0-rc.17` (GHCR digest
  `sha256:311a0b94788c3f065beba1e01aac4cfa60f32da990afecf0b727c24c9ab7452a`).
  See `docs/release-0.1.0-rc.17.md`.
- **RC16 CWA identity fix (2026-12-06):** adapter `1.0.1` shares one identity
  validator between first import and existing-record reconciliation; title and
  author enrichment are allowed while unique logical ID, KFX checksum,
  immutable identifiers, series and index remain mandatory. Actual CWA
  automatic-metadata import confirmed without recovery; negative identity
  cases remain blocked. Published as `v0.1.0-rc.16` (GHCR digest
  `sha256:78e87c4cf24636d7f5564f292b255c70cab6d9a1a7be8da97c3cfce07c7c058d`).
  See `docs/release-0.1.0-rc.16.md`.
- **RC15 unified publication Library (2026-12-06):** series-first publication
  Library with cover grid/list, physical + virtual + legacy publications,
  source/exceptions/settings tabs, per-series volume/chapter mode and one
  queue authority across UI/API/scanner/retries/re-exports/redetection. Book
  details are compact and tabbed with paginated pages/events and independent
  coverage/conversion/review/CWA statuses. Plan is no longer top-level; System
  is under Settings and CWA delivery management is under Activity. No second
  persistent projection; page renders use cached provider data only. Published
  as `v0.1.0-rc.15` (GHCR digest
  `sha256:74960f7939636a066401efc7705e03484037016c3c92b451e34ea0882599f36d`).
  See decision 0023 and `docs/release-0.1.0-rc.15.md`.
- **RC14 CWA confirmation/reconciliation (2026-12-06):** CWA requests are
  content-addressed; same-revision retries reuse the request; reconciliation
  scans all confirmation/error files and recovers late confirmations while
  rejecting stale revisions and marking logical/record conflicts uncertain.
  Uncertain/failed handoffs do not auto-resubmit. Operator pass:
  `panelforge cwa-reconcile --config-dir /config [--json]`; inspected
  uncertain records use `panelforge cwa-recover --book-id N --confirm`.
  Readiness age is advisory; version/schema and per-import plugin checks remain
  fail-closed. Released together with RC15 as `v0.1.0-rc.15`. See decision
  0024.
- **RC13 virtual publication fixes (2026-12-05):** virtual volume metadata uses
  the shared physical pipeline and planner volume identity; OPF author,
  language, series index, edition, provider IDs, logical ID and cover are
  correct. The virtual book's own detection cache is validated by ordered
  composite checksum/page/detector identity and reused across metadata, framing
  and review-policy changes. Blocked publication no longer reports success or
  submits to CWA. Verified end-to-end against official CWA v4.0.8/Calibre 9.1.0.
  Published as `v0.1.0-rc.13` (GHCR digest
  `sha256:f519f45c45307d6b1e142ed1e24753348460fc8e416b28db5a78083e8fda6d86`).
  See decision 0022 and `docs/release-0.1.0-rc.13.md`.

- **RC12 canonical planning (2026-12-05):** exact canonical volume/chapter
  identities, Mangarr membership/status validation (including HxH 38), safe
  full/split overlap resolution, series aliases/verified IDs and planner
  ready/status filters. Unresolved items cannot be queued. Published as
  `v0.1.0-rc.12` (GHCR digest
  `sha256:00f193ccecfabc62a0c96d66f987d61dc0b36ca42690265cd686dbcd14e15926`).
  See decision 0021 and `docs/release-0.1.0-rc.12.md`.

- **RC11 planner and credentials (2026-12-05):** `/plan` uses explicit dict-key
  access (the Jinja `plan.items` collision caused a production 500) and has
  authenticated HTML render tests. Planning uses one bulk book/metadata query
  and precomputed Mangarr mappings; 2,621 rows render in ~65 ms locally.
  Mangarr URL/API key are managed in Settings with a live connection test;
  the key is stored in `/config/credentials.json` (0600) and never returned,
  rendered or logged. Published as `v0.1.0-rc.11` (GHCR digest
  `sha256:ca150d81332feebfbf502b19c69b3a59e5f83f94c5a1b2e5254fda9bde23e101`).
  See `docs/release-0.1.0-rc.11.md`.

- **RC10 clean implementation (2026-12-05):** removed pre-release compatibility
  code (setup-token cleanup, auth epoch fallbacks, legacy auth token,
  environment seeding, storage-layout migration, RC6 CWA settings and the CWA
  source-ID fallback). Authentication is session-only; settings come from
  defaults or `/config/settings.json`. Published as `v0.1.0-rc.10` (GHCR digest
  `sha256:2452344024b32bce4d4bda678b359f9aa521572fd4ddef8185a47c413766c46e`).
  See decision 0019 and `docs/release-0.1.0-rc.10.md`.

- **RC9 tokenless authentication (2026-12-05):** first-run setup displays
  automatically with no setup token; account creation is atomic and disabled
  after the administrator exists. `panelforge reset-password` provides local
  Argon2id recovery and invalidates all sessions immediately via the auth
  epoch. Existing accounts are preserved. Published as `v0.1.0-rc.9` (GHCR
  digest
  `sha256:2fbd0d4ce5b7d32c597b2341966629812f25289ae189c8b0cfc0348eef0eed52`).
  See `docs/auth.md`, decision 0018 and `docs/release-0.1.0-rc.9.md`.

- **RC8 configuration ownership (2026-12-05):** deployment templates now contain
  only infrastructure (mounts, host port, PUID/PGID, timezone, resource limits,
  optional `/dev/dri`, masked Mangarr secret). Detector, review/framing,
  inference, software-Vulkan, session policy, metadata, Mangarr URL, CWA,
  automation and library direction are saved in `/config/settings.json` and
  edited in the WebUI. There are no application environment variables
  (superseded by RC10). Secrets remain runtime-injected. Published as
  `v0.1.0-rc.8` (GHCR digest
  `sha256:758d42ede1c90768b6656afec216f3389e5e794d2f4d6484f97e415bea4fd7fc`).
  See `docs/configuration.md` and `docs/release-0.1.0-rc.8.md`.
- **RC7 release (2026-12-05):** `v0.1.0-rc.7` is published as a GitHub
  pre-release and `ghcr.io/jonasbm/panelforge:latest`, digest
  `sha256:7df3c551ec9bd0e3ad3ca7217416f61106685c552bed00dc09204b930ac2e6fb`.
  Not deployed or bulk-run. See `docs/release-0.1.0-rc.7.md`.
- **Cover fix (2026-12-03, device-confirmed):** PDOC thumbnail and Guided View
  passed; EBOK thumbnail failed. Production now uses PDOC with stable ASIN and
  `$214` thumbnail. Existing outputs are marked for re-export.
- **Release (2026-12-04):** `v0.1.0-rc.6` is published as a GitHub pre-release
  and `ghcr.io/jonasbm/panelforge:latest`, digest
  `sha256:4ecfb4bb2e9f7dcb59963106065a922ecc73a0066497b72662ac54ab4b53ae79`.
  See [release-0.1.0-rc.6.md](release-0.1.0-rc.6.md). Not deployed to Unraid
  or Community Applications.
- **Previous release:** `v0.1.0-rc.5`, digest
  `sha256:fd2b5bd5944661c2ed4b8ba427de38a3a73db6ace04ea1c32dafe2840065777c`.

- **Phase 1 is accepted.** Both synthetic PoC KFX files passed the physical
  Kindle acceptance tests (12th-gen Paperwhite Signature, firmware
  5.20.2.0.1, non-jailbroken), as reported by the user via the coordinator.
  The result is recorded separately in
  [device-validation.md](device-validation.md); no device logs were supplied.
- The validated exporter is **frozen** and protected by regression tests.
  Do not replace it with Bokai, KCC, kckfxgen or another exporter without a
  demonstrated requirement and a new device test.
- **Phase 2 automatic detection is implemented** as a CPU-only conventional CV
  hybrid: recursive gutter/whitespace segmentation first, vendored Kumiko
  fallback, text/credits page classification, book-relative spread detection,
  deterministic reading order and an explicit review/full-page policy. It
  produces automatic KFX that passes structural validation.
- **Physical feedback on the first automatic KFX** (reported via the
  coordinator) confirmed Guided View works but found merged panels on HxH 0394
  pages 4/5 and Daemons 0003.1 page 3, plus missing covers. Those files are
  superseded, not accepted.
- **The detector and cover handling are revised:** region-level refinement
  recovers side-by-side and interrupted-gutter panels; review now flags valid
  unused splits; RTL ordering uses an X-Y cut; the `$424` cover reference is
  retained and ComicInfo/`--cover-page` selection is supported.
- **The five chapters were rerun into `~/panelforge-test/results-phase2b/`**:
  Daemons 0003.1 (103 panels), Daemons 0003.2 (97), HxH 0391 (64), HxH 0394
  (143), HxH 0398 (134). All are structurally valid; the four annotated
  feedback pages now match with recall 1.0 and no merges. The revised automatic
  output has **not** been device-tested. Phase 2 is not accepted until the
  Kindle test passes.
- **Optional model inference is implemented (2026-12-02):** ONNX Runtime CPU
  baseline, NCNN CPU/Vulkan with a pinned AGPL YOLO26-nano panel model, model
  hashes/revision in detection metadata, doctor/System reporting, Lavapipe
  detection and safe CPU fallback. Local NVIDIA measurements are not the
  target AMD iGPU; the Unraid Radeon 610M benchmark is pending.
- **Adaptive content-first framing (2026-12-03, local only):** automatic
  viewports now default to source-tight framing, expanding asymmetrically only
  where cached dialogue/caption geometry crosses the source boundary. A
  conservative ownership pass suppresses a non-owner expansion only when the
  complete dialogue is contained by the owner and no meaningful glyph fragment
  is clipped. The window uses zero uniform margin (full width for wide panels);
  legacy 1.2%/3% context is selectable. Re-framing a cached book never reruns
  detection and manual viewport overrides are preserved. Local evaluation:
  584 panels, mean viewport/source area 1.070, 815/815 meaningful text boxes
  covered, 334 expanded panels, 500 full-width windows (legacy 1.163, 814/815,
  0). Not device-tested.
- **Production usability (2026-12-03, local only):** Settings can queue a
  confirmed bulk cached re-export for converted/needs-review books without
  redetection; the book page/API reports the framing policy used by the last
  export and flags a mismatch with the current setting.
  `scripts/audit_framing_visual.py` exports adaptive/legacy KFX from cached
  detection and records per-panel reasons plus a final-KFX geometry audit.
- **RC4 production usability (2026-12-03, local only):** review severity
  classification, per-book/per-series policies, series aliases, filtered page
  gallery, live page progress and one-click audit ZIP. FMA Vol. 06 evaluates at
  908 panels, 11 mandatory review pages (from 41), 0 omitted substantive text;
  the previous five-chapter regression remains 129/129 with 0 FP and IoU 0.972.
  See `docs/release-0.1.0-rc.4.md`. Not published or device-tested.
- **Metadata preservation/export (2026-12-04, RC5):** exact ComicInfo,
  series/volume/chapter and raw XML preservation; volume-only filename parsing
  never derives an author; optional Mangarr public API plus AniList/
  MangaUpdates enrichment uses a persistent series cache; source-cover OPF and
  metadata sidecars are published with each KFX. Calibre import is an external
  `calibredb` handoff; CWA remains separate and its DB is never accessed.
  FMA Vol.06 pilot used cached panels (190 pages/908 panels), enriched author
  and exact page-1 JPEG cover. Published in RC5; no deployment or device test.
- **RC6 CWA integration (superseded by RC7):** used a sidecar store, a
  metadata-reader plugin and a receipt plugin with duplicate handling
  `ignore`. RC7 removes the receipt/installer and uses the `/exchange` adapter
  design described in `docs/cwa-integration.md`.
- **Metadata provenance fix (2026-12-04):** absent ComicInfo no longer reports
  `metadata_source=comicinfo`; regression-tested with a no-ComicInfo merge.
- **Calibre integration pilot prepared (2026-12-04, local only):** an isolated
  package at `~/panelforge-test/calibre-pilot/` contains the pilot KFX/OPF/
  cover/metadata, checksum manifest, idempotent importer, validation runner and
  synthetic Vol.07/Ch.001.5 collision fixtures. It has been exercised only
  against a fake `calibredb`; the real Calibre 9.1.0 run in CWA is pending.
  Direct uncoordinated `calibredb` writes to a live CWA library are explicitly
  not assumed safe. See `docs/calibre-cwa.md`.
- **Visual panel editor (2026-12-03, local only):** the Review WebUI now has a
  real canvas editor and API. It supports per-page detector candidate
  switching, activation/zoom rectangle editing, add/move/resize/delete/split/
  merge, reading order, undo/redo, full-page approval, page/book approval,
  reset and simulated Guided View preview. `overrides.json` is atomic,
  checksum-bound, revision-checked and applied after cached and fresh
  detection. `review_policy` defaults to require-before-publication. Docker RC
  `panelforge:v0.1.0-rc.1` built and smoke-tested; demo/screenshots are under
  `~/panelforge-test/results-editor-rc/`.
- **Multipass audit candidate (2026-12-02):** conservative boundary evidence,
  framed blank panels, banner/thin removal, dialogue coverage and a targeted
  second model pass are implemented in `--detector multipass`. Local outputs
  are in `~/panelforge-test/results-multipass/` (98 pages, 590 panels); the six
  audit-failure pages are corrected. The expanded evaluation is regression
  data, not an unseen benchmark. Not device-tested.
- **Hybrid detection and lossless pages (2026-12-02):** `--detector hybrid`
  combines YOLO26 ONNX CPU with targeted CV additions/splits/merges, rejects
  balloon-only and cross-panel proposals, keeps full coordinate precision and
  uses content-aware balloon viewports. Final local outputs are in
  `~/panelforge-test/results-hybrid/`: 98 pages, 589 panels, all five KFX
  structurally valid. The nine-page local annotation set matches 47/47 with
  0 merged/split/missed, mean IoU 0.920; the crossing balloon on Daemons
  0003.1 p12 is now contained 1/1. All 98 source page bytes are preserved
  exactly, including HxH 0398 p12 as lossless PNG. **Not device-tested.**
- **The persistent service is implemented and tested:** scanner, SQLite queue
  and history, automation policies, separate worker process, staged
  cross-filesystem publication, restart reconciliation, manual overrides,
  backup/reindex, FastAPI/Jinja WebUI and API, health check, service Docker
  image and updated Unraid template. It has not yet been deployed to Unraid.

## 2. Status by capability

| Capability | Status | Evidence |
|---|---|---|
| Phase 1 export structure | **Accepted on device** | user-reported physical test; see device-validation.md |
| Exporter regression protection | Implemented | `tests/integration/test_poc_fixtures.py` asserts accepted contract |
| Safe CBZ handling, ComicInfo, RTL/LTR | Implemented, tested | unit/integration tests |
| Automatic CPU-only detection | Implemented, revised | gutter + region refinement + Kumiko evidence; see detection-quality.md |
| Automatic panel boundaries on real Western art | Visually validated, no regression | Pepper & Carrot E10, 15 panels/6 pages |
| Real manga detection | **Revised, annotated regression passing** | five chapters, 541 panels; reported pages recall 1.0 / IoU 0.946 |
| Automatic RTL ordering | Validated on real manga | all five chapters with direction rtl; previews inspected |
| Text/credits page handling | Implemented, tested | credits page -> full page, no false panels |
| Spread detection/splitting | Implemented, book-relative | synthetic spread; landscape books not misclassified |
| Auto metadata → validated KFX | Implemented, structurally validated | Pepper & Carrot auto KFX; 15 panels |
| Auto KFX device behaviour | **Not verified** | blocking for Phase 2 acceptance |
| Real manga detection quality | **Revised; device test pending** | CV 541 panels; YOLO26 570; hybrid 589; local annotations 47/47 |
| Optional ONNX/NCNN model inference | Implemented, locally benchmarked | model accuracy 27/27 feedback pages; ONNX/NCNN CPU full-precision parity exact |
| AMD Radeon 610M Vulkan benchmark | Pending on Unraid | map `/dev/dri/renderD128`; run inference-benchmark |
| Persistent service (scanner/queue/worker/WebUI/API) | **Implemented, tested** | 29 service tests; container service smoke test |
| Service deployment on Unraid | Not performed | user/ChatGPT coordinate |
| Hybrid YOLO26 + CV detector | Implemented, locally evaluated | 589 panels; 47/47 local annotations; see hybrid-detection.md |
| Multipass/conservative detector | Implemented, locally evaluated | regression-protected 584 panels; 129/129 expanded regression set |
| Visual panel editor + candidates | Implemented, API and browser tested | `docs/panel-editor.md`; Docker RC built |
| Review-gated publication | Implemented | default require/warn/full-page policies |
| Lossless PNG / JPEG pass-through | Implemented, verified in KFX | all 98 source pages present byte-for-byte |
| Manual panel editor UI | Not implemented | overrides JSON pipeline supported |
| Chapter aggregation / CWA exchange | Implemented for RC7 review | planner + virtual volumes + administrator-owned adapter; not published |

## 3. Phase 1 device validation (user-reported)

Target: Kindle Paperwhite Signature Edition, 12th generation, firmware
5.20.2.0.1, non-jailbroken.

Both `artifacts/poc/PoC-Western.kfx` and `artifacts/poc/PoC-Manga.kfx` passed:

- native custom Guided View;
- actual panel boundaries, not quadrants;
- panel navigation in the printed order;
- LTR and RTL reading;
- full-page reading;
- double-page spread display.

The exact exporter structure that passed is now frozen: `CanonicalFormat` 2.0,
`yj_publisher_panels` in both declaration sites, region → `zoom_target` →
window → image, page templates without `virtual_panel`, window/image geometry.
The regression test asserts this contract. See
[decisions/0002-kfx-export-path.md](decisions/0002-kfx-export-path.md).

## 4. Phase 2 automatic detection

### What was built

- `detection/gutters.py`: recursive X-Y cut on page-background white, with a
  text/credits classifier and blank-margin filtering.
- `detection/kumiko.py`: hybrid detector. The conservative gutter result is
  refined and used when it contains no valid missed split; Kumiko is always
  run, supplies refinement hints and replaces the gutter set when it finds
  more panels after a gutter merge was detected. One panel is never counted as
  a successful multi-panel detection: it becomes a full-page page.
- `detection/refine.py`: region-level subdivision using paired frame lines,
  interrupted gutters, single-border interrupted gutters, frame gating and
  Kumiko hint boxes.
- `detection/ordering.py`: RTL recursive X-Y-cut order; LTR row order.
- Optional viewport: CV path uses source + 1.2% page context per side, expanded up to 18% across an interrupted vertical gutter. The model/hybrid path uses content-aware balloon/caption viewports instead.
- Book-relative spread detection: a wide page is a spread only when it is
  significantly wider than the book's median page in a portrait book. All-
  landscape books are not split.
- CLI: `--detector kumiko`, `detect --previews/--report`, `convert
  --previews/--report`, batch automatic mode, doctor reports Kumiko/OpenCV.
- Docker image includes NumPy + OpenCV headless + requests, bundled ONNX/NCNN
  model artifacts (optional), Vulkan userspace and no PyTorch/CUDA/ROCm runtime.

### Available evaluation

Pepper & Carrot E10 (real, CC-BY 4.0, downloaded via Pannello's benchmark
script; not committed):

- 6 pages -> 15 automatically detected panels, unchanged after the refinement
  (no Western regression);
- P02/P03/P05 panel boundaries and counts match the visible layout;
- P01/P04 detected 4/3 panels matching the visible bands; the benchmark's
  labels (6/6) appear to count sub-scenes differently;
- P06 credits page correctly becomes a text page with no panels;
- no quadrant fallback;
- KFX structurally valid. The new refinement is slower; see §5.

Synthetic manga PoC: 10 automatic panels, RTL order correct; page 5
(overlapping/irregular) and page 7 (single panel on a mostly blank page) are
flagged for review and read full-page; pages 1/4 full-page/cover; spread page 6
left half detected. This validates integration
and fallback policy, not real-manga quality.

Kumiko alone was materially worse on the real pages (merged P01, over-split
P02/P05, false panels on the credits page), which is why the gutter-first hybrid
exists. Details and the visual review are in
[detection-quality.md](detection-quality.md).

## 5. Real manga evaluation (revised)

All five archives are local and were processed into
`~/panelforge-test/results-phase2b/` with the manga-library default `rtl`.
The old `~/panelforge-test/results/` is preserved for comparison.

| Chapter | Pages | Panels | Review pages | KFX |
|---|---:|---:|---|---|
| Daemons 0003.1 | 22 | 103 | 3, 4, 7, 11 | 12.5 MB, valid |
| Daemons 0003.2 | 19 | 97 | 8, 10, 12, 16, 17, 18 | 10.6 MB, valid |
| HxH 0391 | 20 | 64 | 2, 3, 4, 10, 11, 12, 15 | 6.3 MB, valid |
| HxH 0394 | 19 | 143 | 2, 6, 7, 13, 15, 17 | 5.7 MB, valid |
| HxH 0398 | 18 | 134 | 5, 6, 9, 11, 12, 13, 14, 17, 18 | 6.0 MB, valid |

Annotated regression pages (HxH 0394 p4/p5/p6, Daemons 0003.1 p3): 27/27
expected panels matched, 0 merged, 0 split, 0 missed, mean IoU 0.946.
Before/after composites are in
`~/panelforge-test/results-phase2b-comparison/`.

Remaining failures are diagonal/borderless action layouts (HxH 0391 stress
pages), spreads whose central art crosses the gutter, and small legitimate
inset panels. They remain flagged, not silently segmented. Viewport expansion
is 1.2% per side normally, and up to 18% across an interrupted vertical
gutter; the latter deliberately overlaps the neighbouring panel so deep
cross-boundary dialogue stays readable.

Timing (two CPUs): Daemons 0003.1 detection 15.5 s / ~313 MiB peak; HxH 0394
detection + KFX export + validation 9.2 s / ~313 MiB peak. The first
`evaluate_samples.py` run also exports and validates, so its table seconds are
higher than detection alone.

The exact Kindle test package, hashes, page-specific checks and cover checks
are in `~/panelforge-test/results-phase2b/KINDLE_TEST.md`. Copyrighted samples
and generated books remain outside the repository.

## 6. Service foundation

Implemented under `src/panelforge/service/`:

- settings/storage contract, multi-library definitions, administrator auth;
- SQLite migrations, book index, durable queue, events;
- recursive scanner with stability checks, checksum identity, move/missing
  detection, first-run discovery-only and `manual`/`new`/`auto` policies;
- separate worker process, cache/override reuse, forced redetect, KFX
  export/validation, staged publication and restart reconciliation;
- FastAPI JSON API + server-rendered WebUI (overview, library, queue, review,
  history, settings, system), KFX downloads and selected-book ZIP;
- backups via the SQLite backup API, `reindex` after database loss;
- Docker service mode (`panelforge serve`) with health check and PUID/PGID;
- updated Unraid template with WebUI port, source/output/metadata/work and
  auth-token settings.

Docker service smoke test: health reported database/worker/scanner alive, the
WebUI/API required auth, a queued real chapter completed and produced KFX +
manifest while `/health` stayed responsive (max ~8 ms).

## 7. Artifacts

Phase 1 (device-validated):

```text
artifacts/poc/PoC-Western.kfx
artifacts/poc/PoC-Manga.kfx
artifacts/poc/VALIDATION.md
```

Phase 2 (structurally validated, not device-tested):

```text
artifacts/phase2/PepperCarrot-E10-auto.kfx   real CC-BY Western art, 15 panels
artifacts/phase2/PoC-Manga-auto.kfx          synthetic RTL, 10 panels
~/panelforge-test/results/<chapter>/                 previous results (preserved)
~/panelforge-test/results-phase2b/<chapter>/         revised five chapters
~/panelforge-test/results-phase2b/<chapter>/previews/ numbered previews
~/panelforge-test/results-phase2b/KINDLE_TEST.md     revised handover/checks
~/panelforge-test/results-phase2b-comparison/        before/after page composites
~/panelforge-test/eval/annotations.json              local manual annotations
~/panelforge-test/results-inference-benchmark/       ONNX/NCNN CPU/Vulkan benchmark
models/panelforge-panel-yolo26n/                     pinned optional model artifacts
```

`artifacts/phase2/README.md` describes transfer and expected sequences for the
Western/synthetic files.

## 8. Next steps

1. Device-test the revised automatic KFX using
   `~/panelforge-test/results-phase2b/KINDLE_TEST.md`; start with HxH 0394 and
   Daemons 0003.1, including pages 4/5/6, page 3, covers, page-1 preservation
   and order.
2. Record any boundary/order failures; fix with conventional CV only, keeping
   the Western and synthetic regression fixtures.
3. Only after device acceptance, declare Phase 2 complete and promote a
   release.
4. Deploy the service through the Unraid WebUI using `docs/unraid.md`; verify
   first-run discovery-only, auth/read-only mode, scan, manual conversion,
   automation confirmation, restart recovery, backups and resource limits in
   production.
5. Benchmark the optional model on the Unraid AMD iGPU and decide whether it
   is accurate enough for production; keep the heavier RTX 2070 SUPER worker
   option only if needed.
6. Advanced features (manual panel editor UI, chapter aggregation, optional
   Calibre ingest) later.

## 9. Commands

```bash
source .venv/bin/activate
pytest -q
ruff check src tests scripts
panelforge doctor
python scripts/make_poc_fixtures.py
python scripts/evaluate_samples.py /path/to/samples /path/to/out --convert
panelforge detect input.cbz --detector kumiko --output panels.json \
  --previews previews/ --report report.json
panelforge convert input.cbz --detector kumiko --output out.kfx
panelforge serve --config-dir /config
panelforge scan --config-dir /config
panelforge backup /config/backups/panelforge.db --config-dir /config
panelforge reindex --config-dir /config
docker build -t panelforge:local .
docker run --rm panelforge:local doctor --json
```

## 10. Evidence language

- "Exporter validated on the Kindle" — true for the two Phase 1 PoC files,
  user-reported.
- "Automatic detection produces valid KFX" — structurally true; not device
  tested.
- "Automatic detection is good enough for real manga" — **not established**;
  the annotated regression passes, but the revised KFX is not device-tested.
- "The reported merges are fixed" — established locally against manual
  annotations for those four pages; not yet on the device.
- "Phase 2 accepted" — **false until the revised automatic manga KFX and
  covers pass on device**.
- "Service implemented" — true and tested locally; "deployed on Unraid" — false
  until the user/ChatGPT installs it.
- "Bokai/KCC/kckfxgen solve the requirement" — they do not; see
  [research.md](research.md).
