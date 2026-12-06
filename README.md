# PanelForge

<img src="docs/assets/panelforge-logo.png" alt="PanelForge" width="220">

PanelForge converts comic and manga archives into Kindle **KFX** files that
contain genuine, author-defined guided-reading panels — not virtual halves or
quadrants, and not one cropped page per panel.

> **Status: Phase 1 accepted; Phase 2 revised after device feedback; persistent service implemented.**
> The exporter was validated on the target Kindle (12th-gen Paperwhite
> Signature, firmware 5.20.2.0.1): both PoC books passed native Guided View,
> panel boundaries, order, RTL/LTR, full-page and spread checks (user-reported;
> see [docs/device-validation.md](docs/device-validation.md)).
>
> Automatic detection now uses a conservative gutter/whitespace segmenter plus
> region-level refinement (paired frame lines, interrupted gutters) with Kumiko
> as a second candidate/evidence source. The 2026-12-02 revision fixes the
> reported merged panels on HxH 0394 pages 4/5 and Daemons 0003.1 page 3,
> preserves HxH 0394 page 6's successful panel, and retains the `$424` cover
> reference. All five revised chapters are structurally valid (103/97/64/143/
> 134 panels); difficult layouts remain flagged. The revised automatic KFX has
> **not yet been device-tested**, so Phase 2 is not accepted for a production
> release. See [docs/detection-quality.md](docs/detection-quality.md),
> [docs/handover.md](docs/handover.md) and
> `~/panelforge-test/results-phase2b/KINDLE_TEST.md`.
>
> The persistent service (scanner, SQLite queue, worker, WebUI, API, review
> downloads, backup/recovery) is implemented and tested. It is not yet
> deployed on Unraid; ChatGPT/user coordinate deployment.

## What works now

- CBZ/ZIP inspection: natural page order, safe archive handling,
  `ComicInfo.xml` metadata, RTL/LTR resolution.
- Automatic CPU-only CV detection: recursive gutter/whitespace segmentation,
  region refinement for framed/interrupted gutters, Kumiko candidate/evidence
  pass, text/credits classification, book-relative spreads, RTL X-Y-cut
  ordering, and merge-aware review flags.
- Kindle cover: PDOC with an embedded `$214` thumbnail and stable per-book ASIN/content_id; preserve source page images.
- Visual panel editor in the Review WebUI: numbered activation rectangles, separate effective zoom viewports, per-page detector candidates, add/move/resize/delete/split/merge, reading order, undo/redo, approval and simulated Guided View preview.
- Optional hybrid YOLO26 + conventional CV detection (`--detector hybrid`) and a conservative multipass audit candidate (`--detector multipass`):
  ONNX Runtime CPU proposals with targeted CV additions/splits, full-precision
  boxes, content-aware balloon viewports, lossless JPEG/PNG page pass-through
  and per-decision diagnostics. Optional NCNN CPU/Vulkan runtime, with a
  pinned AGPL panel model under `models/`, backend
  and GPU reporting, Lavapipe detection and safe CPU fallback.
- Persistent service: recursive library scanner, SQLite queue/history,
  automation policies, separate processing worker, crash recovery, safe
  cross-filesystem publication, manual overrides, durable metadata.
- WebUI/API: overview, library, queue, review, history, settings, system,
  KFX downloads, selected-book ZIP download, health endpoint, Argon2id administrator login.
  Settings can queue a confirmed bulk cached re-export to apply a framing-policy
  change to existing books without rerunning detection; the book page reports
  the last recorded policy and flags a mismatch.
- RC4 review usability: blocking/advisory severity, per-book and per-series
  review policies, series aliases, filtered preview gallery, page-level live
  progress and one-click audit ZIP download.
- Metadata preservation and export: exact ComicInfo/volume/chapter values,
  filename volume parsing without author fallback, optional Mangarr/AniList/
  MangaUpdates enrichment with a persistent series cache, actual source-cover
  OPF sidecars and a separate Calibre handoff.
- Optional persistent CWA handoff through a restricted `/exchange` and CWA's
  `CWA_INGEST_PROCESSOR_CMD`: an administrator-owned adapter delegates to the
  original CWA processor, validates checksum-addressed metadata, and records
  durable confirmations. The Calibre metadata-reader plugin is an independent
  release asset; PanelForge never accesses CWA configuration or databases.
- Manual panel metadata with an application-owned, versioned schema.
- Panel geometry: source region, optional expanded zoom viewport and
  page-image crop, with aspect/containment/self-consistency checks. Adaptive
  content-first framing is the default: source-tight viewports, asymmetric
  expansion only where dialogue/captions cross the boundary, conservative
  balloon-ownership suppression for redundant neighbouring expansions, zero
  uniform window margin and full-width use for wide panels. Legacy uniform
  framing remains selectable; re-export reuses cached detection without
  inference.
- Native KFX export via the device-proven calibre `kfxlib` KPF → KFX
  serializer, with `yj_publisher_panels` declarations and
  region → `zoom_target` → window → image fragments.
- Structural validation of the generated KFX: page order, document direction,
  panel ordinals, coordinates, resource references, viewport/zoom geometry and
  the retained cover reference.
- Numbered preview rendering for manual QA and automatic detection.
- Detection reports with per-page timing, panel counts, review/full-page status.
- Batch conversion with automatic detection or sidecar panel files.
- One Docker image running the service by default, non-root/PUID/PGID, health
  check, persistent `/config`, consolidated `/panelforge` (Books/Metadata),
  `/work`, and an optional restricted CWA `/exchange` mount.
- Unraid template with WebUI port, source/PanelForge/work/exchange mappings and
  administrator setup/login (install through the Unraid WebUI; no host Docker commands).

## Not implemented yet

- Chapter aggregation into volumes/collections.
- Optional EPUB generation for CWA email delivery (investigation only; KFX CWA handoff is implemented).
- Device validation of automatically detected KFX (CV or model).
- Actual AMD Radeon 610M benchmark on Unraid; local benchmark used an NVIDIA
  GPU and does not establish AMD performance.
- Splitting a double-page spread into two logical pages. A wide page is
  preserved as one landscape page; detection may split it at the gutter.

## Quick start — service (Docker)

```bash
docker run -d --name panelforge \
  --cpus=2 --memory=4g -p 8080:8080 \
  -v /srv/panelforge/config:/config \
  -v /srv/manga:/input/manga:ro \
  -v /srv/panelforge:/panelforge \
  -v /srv/panelforge/work:/work \
  -e PUID=1000 -e PGID=1000 \
  ghcr.io/jonasbm/panelforge:latest
```

`latest` follows the latest tested release. Pin a version-specific tag such as
`v0.1.0-rc.18` for reproducible deployments and rollback. Open `http://host:8080`.
The first run is discovery-only; set automation in
Settings. Detector, inference, review, metadata, CWA and session policy are
application settings saved in `/config`, not container environment defaults.
The default installation shows the administrator creation page automatically on
first run; no setup token is required. Passwords use Argon2id login, and
`panelforge reset-password` provides local recovery from the container console.
See
[docs/configuration.md](docs/configuration.md),
[docs/operations.md](docs/operations.md), [docs/storage.md](docs/storage.md) and
[docs/api.md](docs/api.md).

## Quick start (local CLI)

Requires Python 3.12 and [uv](https://github.com/astral-sh/uv).

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e '.[test]'
pytest
```

Generate the synthetic proof-of-concept books (original art, no copyrighted
material):

```bash
python scripts/make_poc_fixtures.py
panelforge inspect artifacts/poc/PoC-Western.cbz
panelforge preview artifacts/poc/PoC-Western.cbz \
    --panels artifacts/poc/PoC-Western.panels.json \
    --output artifacts/poc/previews
panelforge convert artifacts/poc/PoC-Western.cbz \
    --panels artifacts/poc/PoC-Western.panels.json \
    --output artifacts/poc/PoC-Western.kfx
panelforge validate artifacts/poc/PoC-Western.kfx \
    --panels artifacts/poc/PoC-Western.panels.json \
    --input artifacts/poc/PoC-Western.cbz
```

The same commands with `PoC-Manga` produce the right-to-left book.

## Automatic detection

```bash
# Detect, write canonical metadata, numbered previews and a quality report
panelforge detect input.cbz --detector kumiko \
    --output input.panels.json \
    --previews previews/ \
    --report detection-report.json

# One command from CBZ to validated KFX
panelforge convert input.cbz --detector kumiko --output output.kfx
# explicit cover page (1-based; default is ComicInfo FrontCover, else page 1)
panelforge convert input.cbz --detector kumiko --cover-page 2 --output output.kfx

# optional specialist model: ONNX CPU baseline, or NCNN CPU/Vulkan
panelforge convert input.cbz --detector model --inference-backend onnx-cpu     --output output-model.kfx
panelforge convert input.cbz --detector hybrid --inference-backend onnx-cpu     --output output-hybrid.kfx
panelforge convert input.cbz --detector multipass --inference-backend onnx-cpu  --output output-multipass.kfx
panelforge convert input.cbz --detector model --inference-backend ncnn-vulkan     --allow-software-vulkan --output output-vulkan.kfx
panelforge inference-benchmark /input/manga --backends onnx-cpu,ncnn-cpu,ncnn-vulkan

# Evaluate every sample in a directory (includes optional KFX export)
python scripts/evaluate_samples.py /path/to/samples /path/to/out --convert
```

The default detector is CPU-only: conventional OpenCV/NumPy code and the
vendored official Kumiko, with no model weights, PyTorch/CUDA/ROCm or network
calls at runtime. Optional model inference uses bundled ONNX/NCNN artifacts
(no runtime download); `--detector model` defaults to ONNX Runtime CPU and
`--inference-backend ncnn-vulkan` can use an optional `/dev/dri/renderD128`.
See [docs/inference.md](docs/inference.md).

## Commands

```text
panelforge inspect INPUT.cbz [--json]
panelforge detect INPUT.cbz --panels SPEC.json --output panels.json
panelforge preview INPUT.cbz --panels panels.json --output DIR/
panelforge export INPUT.cbz --panels panels.json --output OUT.kfx
panelforge convert INPUT.cbz --panels panels.json --output OUT.kfx
panelforge convert INPUT.cbz --detector kumiko --output OUT.kfx
panelforge convert INPUT.cbz --detector full-page --output OUT.kfx
panelforge detect INPUT.cbz --detector kumiko --output panels.json --previews DIR
panelforge validate OUT.kfx [--panels panels.json --input INPUT.cbz]
panelforge batch INPUT_DIR --output OUT_DIR [--panels-dir DIR]
panelforge doctor [--json]
panelforge serve [--host HOST --port PORT --config-dir DIR]
panelforge scan --config-dir DIR [--json]
panelforge worker --config-dir DIR
panelforge backup OUTPUT --config-dir DIR
panelforge reindex --config-dir DIR
```

Exit codes: `0` success, `1` error, `2` usage, `3` unsupported feature,
`4` validation failure, `5` input/panel-data error.

`--panels` accepts either the full PanelForge schema or a compact manual spec:

```json
{
  "reading_direction": "rtl",
  "pages": [
    {"page": 2,
     "panels": [
       {"id": "p02-a", "ordinal": 1, "rect": [0.05, 0.05, 0.45, 0.30]},
       {"id": "p02-b", "ordinal": 2, "rect": [0.55, 0.05, 0.40, 0.60]}
     ]}
  ]
}
```

Page numbers are 1-based here (`index` is 0-based in the full schema).
Rectangles are `x, y, w, h`, top-left origin, normalised to the page image.

## Docker

The image starts the persistent service by default (`panelforge serve`) on port
8080. See the quick-start service command above and
[docs/operations.md](docs/operations.md). The CLI remains available by
overriding the command, for example:

```bash
docker build -t panelforge:local .
docker run --rm -v "$PWD/artifacts/poc:/data:ro" \
    -v /tmp/panelforge-out:/output --user 1000:1000 \
    panelforge:local convert /data/PoC-Western.cbz \
    --panels /data/PoC-Western.panels.json --output /output/PoC-Western.kfx
```

The image has no Rust toolchain, GPU libraries, model weights or Kindle
Previewer. See [docs/unraid.md](docs/unraid.md) for the Unraid WebUI
installation.

## Documentation

- [docs/device-validation.md](docs/device-validation.md) — physical Kindle result (user-reported)
- [docs/storage.md](docs/storage.md) — storage contract, metadata and overrides
- [docs/database.md](docs/database.md) — schema, queue and recovery
- [docs/api.md](docs/api.md) — API, WebUI and security
- [docs/automation.md](docs/automation.md) — library scanning and policies
- [docs/operations.md](docs/operations.md) — deployment, backup, recovery, limits
- [docs/architecture.md](docs/architecture.md) — components and data flow
- [docs/detection-quality.md](docs/detection-quality.md) — Phase 2 evaluation
- [docs/inference.md](docs/inference.md) — optional ONNX/NCNN model inference, parity, Vulkan and GPU reporting
- [docs/adaptive-framing.md](docs/adaptive-framing.md) — source-tight/content-first framing, cached re-export and utilization metrics
- [docs/hybrid-detection.md](docs/hybrid-detection.md) — YOLO26 + CV hybrid, content-aware viewports, precision and lossless pages
- [docs/multipass-detection.md](docs/multipass-detection.md) — conservative boundary evidence, dialogue coverage, multi-pass benchmark
- [docs/panel-editor.md](docs/panel-editor.md) — visual editor, overrides, candidates, review policy and Docker/browser tests
- [docs/release-0.1.0-rc.3.md](docs/release-0.1.0-rc.3.md) — pre-release handover, security, defaults and limitations
- [docs/release-0.1.0-rc.7.md](docs/release-0.1.0-rc.7.md) — RC7 storage consolidation, planning/virtual volumes, AVIF and CWA exchange adapter (review candidate)
- [docs/release-0.1.0-rc.6.md](docs/release-0.1.0-rc.6.md) — RC6 persistent CWA integration, Calibre plugins, outbox and metadata provenance fix
- [docs/release-0.1.0-rc.5.md](docs/release-0.1.0-rc.5.md) — RC5 metadata preservation, OPF/cover exports, migrations and Calibre boundary
- [docs/release-0.1.0-rc.4.md](docs/release-0.1.0-rc.4.md) — RC4 content completeness, review severity, policies, gallery, progress and audit archive
- [docs/metadata.md](docs/metadata.md) — ComicInfo preservation, filename grammar, providers, matching and cache
- [docs/metadata-export.md](docs/metadata-export.md) — OPF/cover sidecars, manifest and audit
- [docs/calibre-cwa.md](docs/calibre-cwa.md) — Calibre CLI handoff and CWA boundary
- [docs/organization.md](docs/organization.md) — logical identity, volume-first planning, virtual volumes, source suppression and AVIF
- [docs/cwa-integration.md](docs/cwa-integration.md) — exchange handoff, CWA adapter, independent metadata-reader plugin, outbox and acceptance evidence
- [docs/metadata-pilot.md](docs/metadata-pilot.md) — Fullmetal Alchemist Vol. 06 local pilot
- [docs/install.md](docs/install.md) — public beta installation, Unraid/CA, Docker and upgrade guidance
- [docs/auth.md](docs/auth.md) — automatic first-run setup, Argon2id login, sessions, CSRF and local password reset
- [docs/cover-thumbnail-test.md](docs/cover-thumbnail-test.md) — PDOC cover thumbnail and stable identifier fix
- [docs/research.md](docs/research.md) — verified upstream findings and licences
- [docs/kfx-guided-view.md](docs/kfx-guided-view.md) — panel fragment structure
- [docs/testing.md](docs/testing.md) — tests, measurements and the device test
- [docs/unraid.md](docs/unraid.md) — installation and resource limits
- [docs/handover.md](docs/handover.md) — current status and acceptance tests
- [docs/decisions/](docs/decisions/) — architecture decision records

## Licence

PanelForge is distributed under **AGPL-3.0-or-later**. The vendored
`kfxlib` is GPLv3 (calibre KFX Output plugin, John Howell); see
[third_party/calibre_kfx_output/](third_party/calibre_kfx_output/). The
vendored official Kumiko is AGPL-3.0; see
[third_party/kumiko/](third_party/kumiko/). Pannello is not vendored and its
optional model/Magi fallbacks are deliberately excluded. This licensing
decision is recorded in [docs/decisions/0001-license.md](docs/decisions/0001-license.md).
