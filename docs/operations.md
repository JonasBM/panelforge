# Operations

## 1. Run locally with Docker

```bash
docker run -d --name panelforge \
  --cpus=2 --memory=4g \
  -p 8080:8080 \
  -v /srv/panelforge/config:/config \
  -v /srv/manga:/input/manga:ro \
  -v /srv/panelforge:/panelforge \
  -v /srv/panelforge/work:/work \
  -e PUID=1000 -e PGID=1000 \
  -e TZ=America/Sao_Paulo \
  ghcr.io/jonasbm/panelforge:latest
```

The default command is `panelforge serve`; the CLI is still available by
overriding the command (`docker run ... panelforge doctor`, etc.). The image
runs as PUID/PGID, exposes port 8080 and has an HTTP health check.

First start: open the WebUI, verify the library path, run a scan, then choose
an automation policy. Default is discovery only.

## 2. Configuration

- Infrastructure (mounts, host port, PUID/PGID, timezone, resource limits and
  optional `/dev/dri`) is set in the container template/compose file.
- Application behaviour is saved in `/config/settings.json` (0600) and changed
  in the WebUI: detector, review policy, framing, inference backend,
  software-Vulkan permission, session lifetime, secure cookies, metadata
  enrichment, Mangarr URL, CWA integration, automation and library direction.
- Built-in defaults: `/config`, `/panelforge/Books`,
  `/panelforge/Metadata`, `/work`, `/models`, `/input/manga` (direction `rtl`),
  detector `multipass`, inference `onnx-cpu`, review `require`, framing
  `adaptive`, sessions 12 hours, secure cookies off, metadata and CWA off.
- Legacy environment variables seed a brand-new installation only (no
  `settings.json`). Once the file exists, the saved settings are authoritative;
  changing an application environment variable does not override them.
- Runtime secrets stay deployment-injected and are never persisted:
  `PANELFORGE_AUTH_TOKEN` (legacy Basic token) and
  `PANELFORGE_MANGARR_API_KEY`. The Mangarr URL is a normal saved setting and
  must not embed credentials.
- RC6 CWA installer variables are ignored and disable the old configuration
  path on load.
- Library direction and automation are edited in Settings; library paths are
  changed through `PUT /api/settings` or by editing the file while stopped.
- Do not hardcode host paths in application logic.

See [configuration.md](configuration.md) for the full ownership table and
migration behavior.

Settings updates via API are validated; duplicate ids/paths and invalid
directions/ports are rejected. Enabling full-library automation without
`confirm_full_library=true` returns `400` with a job-count estimate.

## 3. Backups

```bash
# Inside the container or with the CLI on a dev host:
panelforge backup /config/backups/panelforge-$(date +%F).db
```

The SQLite backup API is used after `wal_checkpoint(FULL)`, so WAL contents are
included. The command also copies `settings.json` beside the database. Store
backups outside the container or on a backed-up appdata share.

Restore:

1. Stop the service.
2. Restore `panelforge.db` and `settings.json` into `/config`.
3. Start the service. Migrations run on startup; active jobs are recovered.

If the database is lost entirely:

```bash
panelforge reindex --config-dir /config
```

This scans sources (no conversion) and re-attaches outputs from durable
manifests when source and output checksums match. It never deletes or
overwrites source files.

## 4. Restart and failure recovery

- Active jobs found at startup are requeued if attempts remain, otherwise
  failed.
- A staged publication is finalized when the output file exists and its
  SHA-256 matches the manifest; otherwise it is left for retry or discarded
  after the work retention period.
- Output and metadata publication use temporary files and renames. If a crash
  happens between output and metadata promotion, the manifest and staging
  directory let the next startup complete it.
- A failed reprocessing never deletes the last valid output.
- Missing sources and output mismatches are marked `needs_review`; they are
  never deleted automatically.
- Work directories for successful jobs are removed immediately. Failed job
  directories are retained for `work_retention_hours` (default 48).

## 5. Queue operations

UI/API: scan, pause/resume worker, cancel, retry. Cancel is cooperative: the
worker checks the flag between stages; a long detection finishes its current
stage. On restart, an interrupted job is recovered safely.

One worker processes jobs sequentially. `concurrent processing jobs` can be
raised only by adding worker processes; the current design uses one to respect
the 2-CPU / 4-GiB envelope and avoid SQLite contention.

## 6. Health and diagnostics

- `GET /health`: database availability, worker/scanner liveness, counts, last
  scan, automation state.
- Covers: automatic exports use ComicInfo `FrontCover` or source page 1;
  `panelforge convert/export --cover-page N` overrides it. Library thumbnail
  rendering is device-dependent and still requires physical verification.
- `GET /api/system`: doctor report (versions, dependencies, paths, CPU/memory,
  exporter/detector availability), service paths and pause state.
- `panelforge doctor` remains available for CLI diagnostics.
- Logs: container stdout/stderr; `/config/logs` is available for future
  structured logs. The worker runs in a separate process; its logs appear in
  the container log stream.

## 6a. Optional model inference

The default detector is the CV hybrid (`kumiko`). To use the bundled specialist
model standalone or the hybrid detector:

```bash
panelforge convert input.cbz --detector model \
  --inference-backend onnx-cpu --output out-model.kfx
panelforge convert input.cbz --detector hybrid \
  --inference-backend onnx-cpu --output out-hybrid.kfx
panelforge convert input.cbz --detector hybrid \
  --inference-backend ncnn-vulkan --output out-vulkan.kfx
panelforge inference-benchmark /input/manga \
  --backends onnx-cpu,ncnn-cpu,ncnn-vulkan --output /work/inference-benchmark
```

`onnx-cpu` is the baseline. NCNN Vulkan uses a hardware Vulkan device only when
one is visible; Lavapipe/SwiftShader is software and is refused unless
`--allow-software-vulkan` is set. `--no-inference-fallback` turns the default
safe CPU fallback into an error. The selected backend, GPU, model revision,
hashes and settings are recorded in detection metadata and shown by doctor/the
System page. See `docs/inference.md`.

The image contains `/models` and Vulkan userspace libraries. It does not
require privileged mode, ROCm or `/dev/kfd`. To use an AMD iGPU, map
`/dev/dri/renderD128` and give the container access to its group; without that
access it stays on CPU.

## 7. Resource limits and responsiveness

Tested with two CPU cores, non-root, input read-only:

- 22-page Daemons 0003.1, revised detector, detection only: **15.5 s**,
  ~313 MiB peak RSS.
- 19-page HxH 0394, revised detector + KFX export + validation: **9.2 s**,
  ~313 MiB peak RSS (143 panels).
- Pepper & Carrot 6-page book: ~1.7 s detection; 15 panels unchanged.
- Optional ONNX model, 5 chapters / 98 pages: ~94 ms/page, ~488 MiB peak
  process RSS on the development host. NCNN CPU is ~96 ms/page; local Vulkan
  (NVIDIA, not the target AMD GPU) was ~88 ms/page. Lavapipe software Vulkan
  is far slower (~3.4 s/page) and is never selected as hardware.
- Health requests during conversion remained responsive (separate worker).

OpenCV is limited to one thread and `OMP_NUM_THREADS`/BLAS threads are pinned
to 1. The worker is a separate process, so conversion does not block the ASGI
event loop. Re-measure with a representative library before changing limits or
CPU affinity.

## 8. Upgrades and data compatibility

- Pull a versioned image tag and recreate the container through the Unraid
  WebUI; keep `/config` and `/panelforge` mounted.
- Migrations run on startup and are additive.
- Unchanged completed books are not mass-requeued; the scanner compares
  size/mtime/checksum.
- Detector implementation/model changes invalidate cached automatic panels even
  when the book has manual overrides. The overrides are preserved and re-applied
  after fresh detection; use **Redetect** to force this per book. RC4 bumps the
  hybrid/multipass identities to `v3-recovery`.
- Database migration v2 is additive (`book_settings`, `series_settings`); it
  stores per-book/per-series review policies and series aliases. Back up
  `/config/panelforge.db` before upgrading.
- Exporter upgrades regenerate KFX from cached panels without redetection. The
  current exporter identity is `panelforge-kfx-v3-rc4`; books with an older
  exporter version are marked **re-export required** and can be fixed with a
  normal Convert. Cover metadata is regenerated from the existing cover page;
  source page bytes are unchanged.
- Existing `panels.json` files without a `viewport` remain valid; the viewport
  defaults to `source`.
- `framing=adaptive` is the default. Changing it to `legacy` (or back) does not
  invalidate cached detection: a normal Convert rebuilds automatic viewports
  from cached sources and text boxes. Manual viewport overrides are preserved.
  See [adaptive-framing.md](adaptive-framing.md).

## 8a. Metadata and provider operations

- Metadata enrichment is optional and disabled by default. Configure it in
  Settings → Metadata providers. The Mangarr API key is environment-only and is
  never persisted, returned, or logged.
- Book metadata lives in `book_metadata`; exact raw ComicInfo is copied to the
  metadata directory. Successful KFX output has a source-cover OPF and cover
  sidecar next to it; manifest v2 records both hashes.
- External provider lookups are lazy, rate-limited and cached in
  `/config/metadata-cache.db`. Failures are warnings, not conversion failures.
- Optional CWA KFX handoff uses only `/exchange`. The administrator installs
  the independent metadata-reader plugin and `CWA_INGEST_PROCESSOR_CMD` adapter
  on the CWA side. PanelForge writes requests/sidecars and reads durable
  confirmations; CWA's original processor remains the only library writer. See
  [cwa-integration.md](cwa-integration.md).
- The adapter and metadata reader are versioned release assets. PanelForge
  performs no plugin installation and does not access CWA configuration or
  databases. CWA must ignore KFX in Auto-Convert; duplicate handling remains
  `new_record` and the adapter rejects identity collisions.
- A manual public-CLI fallback remains documented in
  [calibre-cwa.md](calibre-cwa.md) for isolated troubleshooting only. Direct
  external `calibredb` writes to a live CWA library are not used.
- On Unraid, set `PANELFORGE_MANGARR_API_KEY` as a masked container variable;
  it survives recreation and is never stored by PanelForge. `mangarr_url` in
  Settings must not contain credentials.

## 8b. RC4 review and audit usability

- Review severity is `review`, `advisory` or `none`. Only `review` pages hold
  publication under `require`; advisory reasons remain visible. Zero-panel
  pages are full-page views and are not mandatory review solely for text
  coverage.
- Per-book policy: book page or `PUT /api/books/{id}/review-policy`.
  Per-series policy: **Settings → Series policies and aliases** or
  `PUT /api/series/review-policy`. Precedence: book → series → global.
- Series aliases collapse variant names and update existing books; future scans
  resolve aliases automatically.
- Book page → **Page gallery** shows preview thumbnails with severity/reason
  filters and editor links.
- Book page → **Download audit archive** streams metadata, previews and the KFX
  without exposing or copying the source CBZ.
- The queue shows the current page message and refreshes while a job is active;
  detection progress is persisted per page.

## 8b. Visual editor and corrections

- Review page → **Edit panels** opens the canvas editor.
- Per-page detector candidates are cached in `candidates.json` beside the
  book metadata; **Build candidates** runs each detector once per book.
- Corrections are stored in `overrides.json`, keyed to the source SHA-256 and
  page index, with an atomic revision check. A stale editor gets HTTP 409.
- Save & re-export queues a normal convert job; the worker uses cached panels +
  overrides and does not rerun detection. Detector upgrades still apply the
  overrides after any redetection.
- `review_policy=require` publishes metadata/previews but withholds the KFX
  until the page/book is approved. `warn` publishes with warnings;
  `full-page` converts unresolved pages to intentional full-page views.
- `framing=adaptive` is selected in Settings → Guided View framing. It applies
  on the next Convert/re-export using cached detection; no redetection is
  needed. **Settings → Apply framing to existing books** queues a confirmed
  bulk cached re-export for converted/needs-review books; the book page shows
  the last recorded policy and a mismatch warning.
- RC4 exporter identity is `panelforge-kfx-v3-rc4`; rc.3 outputs are marked
  **re-export required**. Hybrid/multipass v2 detection caches are rejected by
  the v3 identities and are rebuilt on the next Convert.
- Preview is simulated viewport geometry, not Kindle rendering.

See [panel-editor.md](panel-editor.md).

## 9. Security model

- Application-managed administrator: first-run `/setup` is shown
  automatically and requires no token; Argon2id password hash, login sessions
  with HttpOnly SameSite=Lax cookies, expiry and CSRF tokens. Password changes
  and local CLI resets invalidate existing sessions. Legacy HTTP Basic token
  remains optional for explicitly configured installations; it is not stored in
  `settings.json`.
- Public `/health` and `/api/version` only.
- Downloads and previews resolve database-recorded paths under `/panelforge/Books`
  and `/panelforge/Metadata`; no client path is accepted.
- ZIP downloads are written to `/work` and streamed.
- No Docker socket, no privileged mode, no added capabilities. Optional model Vulkan uses a mapped `/dev/dri` render node, never privileged or ROCm.
- The source library is mounted read-only and never modified.
- For internet exposure, put the service behind a TLS reverse proxy with its
  own authentication; the built-in session login is a LAN baseline.

## 10. Troubleshooting

| Symptom | Check |
|---|---|
| UI 401 | complete first-run `/setup` or log in |
| Write buttons disabled/403 | log in as administrator or complete `/setup` |
| No books discovered | library path mounted at `/input/manga`; file older than `min_file_age_seconds`; scan errors in events |
| Book stays `discovered` | automation disabled or policy `manual`; use Convert |
| `source_missing` | source path gone; output preserved; restore source or review |
| `outdated` | source checksum changed; redetect/reprocess under policy |
| `needs_review` | open Review → Edit panels; approve page/book, then Save & re-export (or policy `warn`) |
| Worker not alive | check container logs and `/health`; restart |
| Disk full | output/work volume space; failed job preserves last output |
| Huge work usage | retention/cleanup; failed jobs retained by policy |
| KFX not on Kindle | output exists and checksum matches; transfer by USB/MTP |
