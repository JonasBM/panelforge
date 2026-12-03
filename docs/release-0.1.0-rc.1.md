# PanelForge v0.1.0-rc.1 — release handover

Pre-release preparation only. Nothing has been committed, pushed, published to
GHCR, or deployed to Unraid. The GitHub repository has **not been created yet**;
the URL below is the proposed repository under the configured account.

## Artifact and repository

| Field | Value |
|---|---|
| Proposed repository | `https://github.com/JonasBM/panelforge` (not yet created) |
| Proposed image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.1` (not yet published) |
| Local candidate image | `panelforge:v0.1.0-rc.1-local` (`e2a6ddbba014`) |
| Project version | `0.1.0rc1` |
| Detector identity | `panelforge-multipass-v2` |
| Exporter identity | `panelforge-kfx-v2-cover` |
| Candidate cache | version-keyed by detector implementation |
| Container port | `8080` |
| Health endpoint | `GET /health` (public, no auth) |
| Version endpoint | `GET /api/version` (public) |

The publish workflow is `.github/workflows/docker.yml`. It publishes only on a
`v*` tag, uses `flavor: latest=false`, and must not be run until the user
approves. The repository must be created and the workflow enabled first.

## Container defaults

- Detector: `multipass` (latest regression-protected candidate)
- Inference: `onnx-cpu`; Vulkan optional and disabled
- Review policy: `require`
- Library automation: `manual`; global automation disabled
- Concurrent jobs: one sequential worker process
- Scan interval: 900 seconds (15 minutes)
- PUID/PGID defaults: `99`/`100`
- Timezone template default: `America/Sao_Paulo`
- Privileged mode, added capabilities, Docker socket, ROCm, `/dev/kfd`: none

## Required mounts

| Container path | Purpose | Mode |
|---|---|---|
| `/config` | settings, SQLite DB, backups, logs | read-write, persistent |
| `/output` | published KFX files | read-write, persistent |
| `/metadata` | panels, previews, manifests, overrides, candidates | read-write, persistent |
| `/work` | staging/temp | read-write, persistent (or tmpfs) |
| `/input/manga` | source library | **read-only** |

Optional GPU mapping for Vulkan only: `/dev/dri/renderD128` plus the render
group; never privileged, never ROCm. The default template omits it.

## Authentication

Set `PANELFORGE_AUTH_TOKEN` to a long random value. The UI/API uses HTTP Basic;
the username is ignored and the password must equal the token. Without a token,
the UI/API is read-only and mutation endpoints return 403.

All mutation endpoints require the token and same-origin requests. Whole-book
approval additionally requires `confirm=true` in the JSON body. Keep the
service on a private LAN or behind a TLS reverse proxy. When the proxy is in
another container, set `PANELFORGE_FORWARDED_ALLOW_IPS` to the proxy address or
subnet; the default trusts proxy headers only from `127.0.0.1`.

## Environment variables

| Variable | Default | Notes |
|---|---|---|
| `PANELFORGE_CONFIG` | `/config` | settings/DB/logs |
| `PANELFORGE_OUTPUT` | `/output` | KFX destination |
| `PANELFORGE_METADATA` | `/metadata` | panels/previews/overrides |
| `PANELFORGE_WORK` | `/work` | staging/temp |
| `PANELFORGE_INPUT_MANGA` | `/input/manga` | default library path |
| `PANELFORGE_PORT` | `8080` | internal/listen port |
| `PANELFORGE_HOST` | `0.0.0.0` | bind address |
| `PANELFORGE_AUTH_TOKEN` | empty | empty = read-only |
| `PANELFORGE_LOG_LEVEL` | `INFO` | logging level |
| `PANELFORGE_DETECTOR` | `multipass` | `kumiko`, `model`, `hybrid`, `multipass` |
| `PANELFORGE_REVIEW_POLICY` | `require` | `require`, `warn`, `full-page` |
| `PANELFORGE_INFERENCE_BACKEND` | `onnx-cpu` | `onnx-cpu`, `ncnn-cpu`, `ncnn-vulkan`, `auto` |
| `PANELFORGE_INFERENCE_DEVICE` | unset | Vulkan device index |
| `PANELFORGE_ALLOW_SOFTWARE_VULKAN` | `false` | Lavapipe/software Vulkan opt-in |
| `PANELFORGE_INFERENCE_FALLBACK_CPU` | `true` | CPU fallback |
| `PANELFORGE_MODEL_DIR` | `/models` | bundled model |
| `PANELFORGE_FORWARDED_ALLOW_IPS` | `127.0.0.1` | trusted reverse-proxy addresses |
| `PUID` / `PGID` | `99` / `100` | runtime identity drop |
| `UMASK` | `002` | file creation mask |
| `TZ` | `America/Sao_Paulo` | Unraid template |

Scan interval, retention, preview size, library paths and automation are in
`/config/settings.json` or the WebUI/API.

## Unraid template

Use `unraid/panelforge.xml` through the Unraid WebUI. It sets the image to
`ghcr.io/jonasbm/panelforge:v0.1.0-rc.1`, the port mapping, PUID/PGID, timezone,
storage mounts, auth token, review policy, detector and inference settings. It
does not enable privileged mode or map a GPU. Do not use host `docker` commands
on Unraid.

## Expected startup

1. `Started server process`
2. `worker process started pid=…`
3. `worker started`
4. `Application startup complete`
5. `Uvicorn running on http://0.0.0.0:8080`

`/health` returns `status: ok`, `database: true`, `worker_alive: true`,
`scanner_alive: true`. First startup discovers books but does not convert them;
automation is disabled and libraries are `manual`.

## Community Applications preparation

- Generic beta template: `unraid/panelforge.xml` with no personal library paths.
- Repository profile: `ca_profile.xml`; application icon placeholder:
  `unraid/panelforge-icon.png`.
- Public installation/upgrade/support documentation: [install.md](install.md).
- Support and issue links point to the proposed GitHub repository; the
  repository and GHCR package are not created/published yet.

## Packaging and license inspection

- The repository is not currently a Git repository and has no remote. The
  proposed URL uses the configured GitHub account `JonasBM`; the repository
  must be created before push. GHCR paths use lower-case `jonasbm`.
- `.dockerignore` excludes `.git`, `.github`, `.venv`, caches, `artifacts`,
  `docs`, `scripts`, `tests`, KFX/KPF, CBZ and ZIP files.
- The image contains only application source, models, third-party notices and
  runtime dependencies. A filesystem scan found no CBZ, KFX, SQLite DB,
  settings, overrides or candidate files, and no demo state/credentials.
- Licenses/attribution: AGPL-3.0-or-later project; kfxlib GPLv3; Kumiko
  AGPL-3.0; model AGPL-3.0 with Manga109-s attribution; YJ symbols
  GPL-3.0-or-later; dependencies retain their licenses. `NOTICE`, `LICENSE`,
  `models/panelforge-panel-yolo26n/NOTICE` and third-party texts are copied into
  the image.
- Security review: [security-review.md](security-review.md).
- Cover-thumbnail controlled test: [cover-thumbnail-test.md](cover-thumbnail-test.md).
  Physical result: PDOC thumbnail/Guided View passed; EBOK thumbnail failed.
  Production now uses PDOC + stable ASIN + `$214` thumbnail. Existing outputs
  are marked **re-export required**.
- Community Applications prep: `unraid/panelforge.xml` (generic paths, beta),
  `ca_profile.xml`, `unraid/panelforge-icon.png`, [install.md](install.md).
- Effective UID/GID evidence: [uid-gid-validation.md](uid-gid-validation.md).
  Final image runs server/worker as 99/100 and exposes the values in `/health`.

## Local test evidence

- Python: **120 tests passed**; `ruff` clean.
- Playwright/Chromium editor suite: draw, move, resize, delete, split, merge,
  undo/redo, candidate switching, two display widths, zoom editing, preview,
  save/approve, reload persistence.
- Docker candidate: non-root `1000:1000`; one-off conversion of HxH0398 produced
  18 pages/127 panels/RTL and validated; service container was healthy,
  `/health` OK, editor HTTP 200.
- Controlled demo: require policy withheld KFX until approval; restart preserved
  corrections; cached re-export produced a validated 22-page/97-panel RTL KFX;
  source SHA-256 unchanged.
- Cached re-export after the cover fix: an existing book with an old exporter
  showed `exporter_outdated=true`; Convert reused cached panels (no detection),
  rewrote the KFX with PDOC + `$214` thumbnail + stable ASIN in ~3 s, and
  cleared the flag. Structural validation passed.
- Detector cache invalidation: forcing the stored detector identity back to
  multipass-v1 caused a fresh detection (~16 s) while the book-level manual
  override remained and was re-applied; the manifest was rewritten at v2.
  Cached re-export without invalidation took ~2 s.
- All 98 source page byte strings are preserved in the RC KFX set; all 584
  panels are `panelforge-multipass-v2`, and five cover references were
  independently audited.

## Upgrade and rollback

Upgrade through the Unraid WebUI: stop the container, change the image tag,
start. Keep `/config`, `/output`, `/metadata` and `/work` mounted. Migrations are
additive. Detector implementation/model changes invalidate cached automatic
detection metadata; manual overrides are preserved and re-applied after fresh
detection. Candidate caches are version-keyed and rebuild when implementations
change.

Rollback: stop, set the previous image tag, start. Do not downgrade the database
unless a matching backup is restored; keep the pre-upgrade `/config` backup.

## Backup and restore

- `docker exec -u 99:100 panelforge panelforge backup /config/backups/panelforge-$(date +%F).db --config-dir /config`
  (or the WebUI/API backup action where exposed).
- Also back up `/config/settings.json`, `/metadata` (panels, overrides,
  candidates, manifests) and `/output` (KFX).
- Restore while the service is stopped; restore `/config` and `/metadata` before
  starting, then run a scan/reconcile. Keep the source library read-only.

## Remaining known limitations

- No physical-Kindle test in this milestone. Guided View preview is simulated
  geometry, not device rendering.
- Automatic detection remains imperfect; `require` policy is default and books
  with unresolved pages withhold KFX until reviewed/approved.
- `full-page` policy intentionally discards panel geometry on unresolved pages.
- Candidate building runs each detector once per book and can take tens of
  seconds; it is cached by source checksum and detector versions.
- No manual polygon/lasso panels or rotation.
- Chapter aggregation, Calibre ingest and production Unraid deployment are not
  implemented/validated here.
- Actual AMD Radeon 610M Vulkan performance remains unmeasured; ONNX CPU is the
  baseline.
- The GitHub repository, GHCR package and tag do not exist until created and
  published with explicit approval.
