# Architecture

## 1. Scope

The current CLI pipeline supports manual and automatic panels:

```text
CBZ/ZIP
  │  cbz.open_archive        safe listing, natural order, ComicInfo
  ▼
page images                   imaging.load_pages: upright JPEGs, no resize,
  │                           book-relative spread flags
  ├── panel metadata ◄──────── detection.manual: compact/full JSON
  │                     ◄──── detection.kumiko: gutter XY-cut + region refinement
  │                           + Kumiko evidence + classifier + ordering + review
  ▼
models.PanelSet               versioned source of truth
  │
  ▼
exporters.kdf.build_kpf       author book.kdf + book.kcb (frozen structures)
  │
  ▼
exporters.kfx.export_kfx      vendored kfxlib: KPF → KFX
  │
  ▼
validation.kfx.validate_kfx   structural checks
  │
  ▼
atomic publish                .part → os.replace
```

The Phase 1 exporter structure was device-validated and must not change
without a new device test. A service loop, database, web UI and integrations
are deliberately absent; the interfaces leave room for them.

## 2. Modules

| Module | Responsibility |
|---|---|
| `panelforge.cbz` | Read-only archive access. Rejects traversal, absolute paths, backslashes, symlinks, encrypted members; limits entry count/size; natural page order; `ComicInfo.xml` (defusedxml). |
| `panelforge.imaging` | Decode pages, apply EXIF orientation, pass plain JPEGs through byte-for-byte, re-encode everything else once as RGB JPEG, detect wide/spread pages. Never resizes. |
| `panelforge.models.panels` | `Rect`, `Panel`, `PageInfo`, `PanelSet`; normalisation; geometry computation and validation; schema v1 JSON. |
| `panelforge.detection.gutters` | Recursive X-Y cut on page-background white, text/credits classifier, blank-margin filtering. |
| `panelforge.detection.kumiko` | Hybrid detector: conservative gutter result, region refinement, Kumiko candidate/evidence, review/full-page policy, spread splitting, stats. |
| `panelforge.detection.refine` | Region-level subdivision using paired frame lines, interrupted gutters and a framed-panel gate. |
| `panelforge.detection.inference` | Optional pinned model loading, ONNX CPU / NCNN CPU/Vulkan backends, parity decoding and GPU/software-Vulkan reporting. |
| `panelforge.detection.model` | Opt-in specialist model detector with model/backend/device metadata. |
| `panelforge.detection.hybrid` | YOLO26 primary + targeted CV corrections, decision diagnostics and content-aware viewports. |
| `panelforge.detection.multipass` | Conservative boundary evidence, framed blank panels, dialogue coverage and targeted second-pass diagnostics. |
| `panelforge.detection.framing` | Post-detection adaptive/legacy viewport policy, cached text-box extraction, window/image recomputation and coverage/utilization diagnostics. Never runs inference. |
| `panelforge.detection.review` | Blocking/advisory/none review severity; zero-panel full-page classification; post-framing content-completeness reconciliation. |
| `panelforge.metadata` | ComicInfo preservation, filename parsing, precedence, Mangarr/AniList/MangaUpdates clients, cache and OPF generation. |
| `panelforge.service.publication` | Atomic KFX plus OPF/cover/metadata sidecar promotion and reconciliation. |
| `panelforge.organization` | Logical identity, Mangarr/volume planning, virtual-volume preparation and source suppression. |
| `panelforge.service.cwa` | Optional `/exchange` request/confirmation outbox; no CWA library/config/database access. |
| `panelforge.cwa_plugin` | Independent Calibre metadata-reader plugin asset source; installed by the CWA administrator. |
| `cwa_assets/` | Administrator-owned CWA_INGEST_PROCESSOR_CMD adapter and release asset inputs. |
| `panelforge.service.editor` | Per-page candidate store, editor payload, validated overrides, approval and page-image access. |
| `panelforge.benchmark` | ONNX/NCNN CPU/Vulkan benchmark and parity report. |
| `panelforge.detection.ordering` | RTL recursive X-Y-cut order; LTR row order. |
| `panelforge.detection.manual` | `ManualDetector` (user JSON) and explicit `FullPageDetector`. |
| `panelforge.exporters.kdf` | Author the KPF SQLite database and Ion fragments, including publisher-panel structures. |
| `panelforge.exporters.kfx` | Call the vendored kfxlib serializer, fix PDOC/cover metadata, write atomically. |
| `panelforge.validation.kfx` | Parse the generated KFX and verify structure, geometry, ordinals, direction and resources against the expected PanelSet. |
| `panelforge.pipeline` | CLI orchestration: inspect, detect, export/convert, validate, preview, batch; source-hash preservation check. |
| `panelforge.service.settings` | persistent settings, libraries, paths, automation, session policy |
| `panelforge.service.auth` | first-run setup, Argon2id admin hash, sessions, CSRF and legacy-token compatibility |
| `panelforge.service.db` | SQLite schema/migrations, book index, durable queue, events |
| `panelforge.service.scanner` | recursive discovery, stability/checksum identity, policies, moves/missing |
| `panelforge.service.worker` | sequential job execution, cache/override reuse, export/validation, publication |
| `panelforge.service.publication` | staged cross-filesystem publication, manifests, reconciliation |
| `panelforge.service.overrides` | durable manual corrections |
| `panelforge.service.reindex` | rebuild the index from sources and durable manifests |
| `panelforge.service.api` | FastAPI JSON API, auth, server-rendered WebUI |
| `panelforge.cli` | argparse commands, exit codes, human/JSON output. |
| `panelforge.doctor` | Versions, dependencies, CPU/memory/cgroup, paths, detector/exporter availability. |
| `panelforge.config` | Container-path defaults and environment overrides. |
| `panelforge._vendor.kfxlib` | Unmodified calibre KFX Output serializer (GPLv3). |
| `panelforge._vendor.yj_symbols` | Shared KFX symbol-name table. |
| `panelforge._vendor.kumiko` | Vendored official Kumiko (AGPL-3.0), CPU CV fallback; optional model code is separate. |

## 3. Data model

`PanelSet` is the application-owned source of truth. It is deliberately not
Pannello's output, and not KFX fragments.

```json
{
  "schema": "panelforge.panels",
  "version": 1,
  "book": {
    "title": "...", "author": "...", "publisher": "...", "language": "en",
    "reading_direction": "rtl",
    "source": {"name": "...", "sha256": "...", "size": 123, "page_count": 7}
  },
  "pages": [{
    "index": 0, "source_name": "p01.png", "width": 1264, "height": 1680,
    "reading_direction": "rtl", "is_spread": false,
    "panels": [{
      "id": "p02-001", "ordinal": 1,
      "source": {"x": 0.05, "y": 0.05, "w": 0.45, "h": 0.30},
      "viewport": {"x": 0.038, "y": 0.038, "w": 0.474, "h": 0.324},
      "window": {"x": 0.03, "y": 0.15, "w": 0.94, "h": 0.70},
      "image":  {"x": -0.11, "y": -0.17, "w": 2.22, "h": 3.33},
      "polygon": null, "confidence": 1.0,
      "detector": "manual", "detector_version": "1", "method": "manual",
      "manual_override": true, "warnings": []
    }],
    "review": {"required": false, "reasons": []}
  }],
  "warnings": []
}
```

Coordinates are top-left origin, fractions of the page image. `source` is the
tap region; `viewport` (optional) is the content-required zoom region (adaptive
framing keeps it equal to `source` unless a balloon/caption crosses the
boundary), and `window`/`image` are defined in
[kfx-guided-view.md](kfx-guided-view.md).
The schema is versioned; unknown versions are rejected rather than guessed.

Panel IDs are unique within a set. Ordinals are unique per page and must be
1..N; gaps are rejected rather than silently renumbered. Page indices are
0-based; the compact manual spec accepts 1-based `page` for humans.

## 4. Source preservation

- Archives are opened read-only (`zipfile`), never extracted to disk.
- `open_archive` computes SHA-256 before processing; `export` recomputes it
  after publication and raises if it changed.
- Output is never written inside the input archive.
- Tests assert the source bytes are identical after inspection and conversion.

## 5. Atomic publication

The KDF is built in a temporary directory. The KPF is zipped to a `.part`
file and `os.replace`d. The KFX serializer writes to a hidden `.part`, and the
pipeline stages the KFX as `.<stem>.unvalidated.kfx`, validates it, then
`os.replace`s it to the final name. A failed validation leaves the file as
`<name>.kfx.failed` for diagnosis and does not publish a valid-looking output.
Downstream consumers never see a partially written KFX. SIGTERM raises
`SystemExit` so Python unwinds the pipeline's `finally` blocks and removes the
staging files; the entrypoint `exec`s the CLI, so it receives the signal as
PID 1 in the container.

## 6. Error handling and exit codes

Errors that are expected are typed (`InputError`, `PanelDataError`,
`ExportError`, `ValidationFailure`, `UnsupportedError`) and printed without a
traceback. `--debug` adds the traceback. Exit codes are stable:

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | general/export error |
| 2 | command-line usage |
| 3 | requested feature is not implemented (e.g. automatic detection) |
| 4 | structural validation failed |
| 5 | input archive or panel-data error |

No page is silently replaced with four quadrants. The only automatic fallback
is explicit (`--detector full-page`), and it emits warnings.

## 7. Extensibility

- A detector implements `Detector.detect(pages, direction, metadata)` and
  returns a `PanelSet` plus warnings/review pages and stats. The automatic
  backend defaults to a gutter/Kumiko hybrid; the optional model detector uses
  the same PanelSet interface. Another detector can be added behind the
  same interface without touching the frozen exporter.
- An exporter consumes `PanelSet` + page images. Phase 1 has KFX only; an
  EPUB intermediate or a second KFX route can be added without changing the
  model.
- The KDF writer is internal to the KFX exporter; if a simpler reliable KFX
  route emerges, it can replace `exporters/kfx.py` while the model, CLI,
  validation and tests stay.

## 8. Resource model

The pipeline is single-process, sequential. It reads one archive at a time and
holds one page's encoded bytes plus the KDF in memory. Measured peaks:

- Phase 1 manual export with validation: ~65 MiB RSS for a 7-page book.
- Phase 2 automatic detection + export + validation + previews on a real
  6-page Pepper & Carrot book in a 2-CPU/4-GiB container: ~119 MiB RSS,
  2.18 s.

The default path uses no GPU, model weights, external service or Docker socket. OpenCV is
limited to one thread. `Settings.jobs` is reserved for a later queue; the
pipeline does not parallelise yet. Do not assume the proposed 2 CPU / 4 GiB
limits are required; measure a real library first.

## 9. Service runtime

The production container runs `panelforge serve`:

```text
FastAPI/ASGI (main process)
  ├── scanner thread ──► scan_once ──► books/jobs (SQLite, WAL)
  └── worker process ──► claim job ──► cache/detect ──► KFX ──► validate
                                           └──► staged metadata + output copy
                                                   └──► manifest/DB completion
```

- The scanner and worker are independent of the HTTP requests.
- The worker is a separate process, so Python-heavy KFX serialization does not
  stall the ASGI event loop. SQLite uses WAL and short transactions.
- Queue claims/recovery/publication are recorded in the same database; output
  and metadata may be on different filesystems and are published with staging
  and manifests.
- The WebUI is server-rendered Jinja; no Node runtime.
- The service is initialized at startup: settings/dirs, migrations, library
  sync, interrupted-job recovery, publication reconciliation, work cleanup.

## 10. Storage

| Container path | Purpose | Access |
|---|---|---|
| `/config` | settings, SQLite DB, logs, backups | RW |
| `/input/manga` | source library (additional libraries possible) | RO |
| `/panelforge/Books` | finalized KFX | RW |
| `/panelforge/Metadata` | durable panels/manifests/review previews | RW |
| `/work` | disposable jobs and downloads | RW |
| `/exchange` | optional restricted CWA exchange | RW |

Container mounts, host port, PUID/PGID, timezone and resource limits are
deployment configuration. Application settings (detector, review/framing,
inference, metadata, CWA, automation, library direction and session policy) are
persisted in `/config/settings.json` and changed in the WebUI. Secrets are
runtime-injected only. See [configuration.md](configuration.md).

Paths come from `ServiceSettings`; see [storage.md](storage.md). No host path
is hardcoded in processing logic; the Unraid template supplies defaults.

## 11. Known architectural gaps

- Real-manga detection quality is measured/flagged, but automatic KFX is not
  device-tested.
- No manual panel editor UI yet (overrides JSON is supported by the pipeline).
- No chapter aggregation yet.
- Calibre ingestion is an external OPF/KFX handoff; CWA remains separate and its private database is never accessed.
- One worker process; increasing concurrency needs an explicit design.
- No spread splitting into two logical pages; a wide page remains one page.
- Review is read-only; manual corrections use the supported overrides JSON but
  there is no editor UI yet.
- No EPUB intermediate.
- Automatic KFX physical Kindle behaviour is unverified (Phase 1 manual export
  is device-validated).
