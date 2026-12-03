# PanelForge v0.1.0-rc.3 — release handover

Published as a GitHub pre-release and public GHCR image. Not deployed to Unraid and not submitted to Community Applications. The previous rc.1/rc.2 releases remain available.

## Artifact and repository

| Field | Value |
|---|---|
| Repository | `https://github.com/JonasBM/panelforge` |
| GitHub release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.3` |
| Recommended image | `ghcr.io/jonasbm/panelforge:latest` |
| Version-specific image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.3` |
| Published digest | `sha256:3e2ae88e1021ce54a456a0fd4e34153f8de9909a200561f5fc35858ebacd6afc` (also `latest` and `sha-166ba06`) |
| Local candidate image | `panelforge:v0.1.0-rc.3-local` (`d54a64bef238`) |
| Project version | `0.1.0rc3` |
| Detector identity | `panelforge-multipass-v2` |
| Exporter identity | `panelforge-kfx-v2-cover` |
| Candidate cache | version-keyed by detector implementation |
| Container port | `8080` |
| Health endpoint | `GET /health` (public, no auth) |
| Version endpoint | `GET /api/version` (public) |

The publish workflow is `.github/workflows/docker.yml`. It publishes only on a
`v*` tag: the exact tag, `latest`, and the commit SHA tag. Ordinary `main`
commits build/test but do not publish tags. Only a tested release intended for
normal use advances `latest`. The published image supports `linux/amd64`;
attestation manifests are also present.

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

On first start, read the one-time token from `/config/setup-token` and complete
`/setup` to create the administrator. Passwords are stored only as salted
Argon2id hashes. Login uses an HttpOnly SameSite=Lax session cookie; CSRF tokens
protect session-authenticated mutations. Set `PANELFORGE_SECURE_COOKIES=true`
behind HTTPS. Legacy `PANELFORGE_AUTH_TOKEN` remains optional for explicit
existing installations but is no longer in the Unraid template.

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
| `PANELFORGE_AUTH_TOKEN` | unset | optional legacy HTTP Basic compatibility; never persisted |
| `PANELFORGE_SESSION_HOURS` | `12` | admin session lifetime |
| `PANELFORGE_SECURE_COOKIES` | `false` | set true behind HTTPS |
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
`ghcr.io/jonasbm/panelforge:latest`, the port mapping, PUID/PGID, timezone,
storage mounts, review policy, detector and inference settings. It does not
contain an authentication token.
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
- Support and issue links point to the public GitHub repository. Community
  Applications submission has not been performed.

## Packaging and license inspection

- Repository: `https://github.com/JonasBM/panelforge` (public); image:
  `ghcr.io/jonasbm/panelforge:latest` (public; pin `v0.1.0-rc.3` for reproducible
  deployments). GHCR paths use lower-case
  `jonasbm`.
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

## Password strength policy (rc.3)

- First-run setup includes **Enforce strong passwords**, enabled by default.
- Enabled: at least 12 characters. Disabled: any non-empty password.
- The preference is stored in `/config/auth.json` and applies to creation,
  password changes and local CLI resets.
- Administrators can change it under **Settings → Security**.
- No new Docker environment variable is introduced.
- Argon2id hashing, session cookies, expiration and CSRF protection are unchanged.

## Authentication update (rc.2)

- First-run `/setup` requires the one-time token in `/config/setup-token`.
- Administrator passwords use salted Argon2id hashes in `/config/auth.json`
  (0600); no plaintext password/token in Docker env or Unraid XML.
- Signed HttpOnly SameSite=Lax session cookies with `PANELFORGE_SESSION_HOURS`
  expiry (default 12) and `PANELFORGE_SECURE_COOKIES` support.
- CSRF tokens on session-authenticated mutations; POST-only logout and
  password change.
- `/account/password` and local `panelforge reset-password` for reset.
- Legacy `PANELFORGE_AUTH_TOKEN` remains supported for explicit existing
  installations; it is never persisted to `settings.json`.
- Default Unraid template no longer includes an auth token.

See [auth.md](auth.md).

## Local test evidence

- Python: **125 tests passed**; `ruff` clean.
- Authentication browser suite: first-run setup token, Argon2id login, cookie
  flags, CSRF rejection, password change and logout/login.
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
- Community Applications submission is not performed; the beta template,
  profile and icon are prepared in the repository.
