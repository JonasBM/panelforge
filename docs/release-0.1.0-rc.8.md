# PanelForge v0.1.0-rc.8 — configuration ownership

Project version: `0.1.0rc8`. Status: **published as a GitHub pre-release and
public GHCR image.** This release changes configuration ownership only; it does
not alter conversion, detection, framing, Guided View geometry or CWA
integration architecture.

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.8` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.8` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `2ef2ca3` |
| Published digest | `sha256:758d42ede1c90768b6656afec216f3389e5e794d2f4d6484f97e415bea4fd7fc` |

## 1. Ownership rule

- Container/Docker configuration owns deployment infrastructure: mounts, host
  port, PUID/PGID, timezone, resource limits and optional `/dev/dri`.
- PanelForge settings own application behaviour. They live in
  `/config/settings.json` (0600), are edited in the WebUI or `PUT /api/settings`,
  and survive container recreation and application updates.
- Runtime secrets remain deployment-injected and are never persisted:
  `PANELFORGE_AUTH_TOKEN`, `PANELFORGE_MANGARR_API_KEY`,
  `PANELFORGE_SETUP_TOKEN`.

See [configuration.md](configuration.md) and decision 0017.

## 2. Settings moved out of deployment templates

Detector, review policy, Guided View framing, inference backend,
software-Vulkan permission, session lifetime, secure cookies, metadata
enrichment, Mangarr URL, CWA integration, automation and library direction.

Built-in defaults:

| Setting | Default |
|---|---|
| Detector | `multipass` |
| Inference backend | `onnx-cpu` |
| Software Vulkan | off |
| CPU fallback | on |
| Framing | `adaptive` |
| Review policy | `require` |
| Automation | off, libraries `manual` |
| Library direction | `rtl` |
| Session lifetime | 12 h |
| Secure cookies | off |
| Metadata enrichment | off |
| Mangarr URL | empty |
| CWA integration | off, exchange `/exchange` |

The WebUI now exposes detection/inference, software Vulkan, CPU fallback,
per-library direction, session lifetime and secure cookies. Session lifetime
and cookie flags take effect without a rebuild; settings are validated before
an atomic save.

## 3. Environment migration

- Legacy application environment variables seed a brand-new installation when
  `settings.json` does not exist; the result is saved immediately.
- Once the file exists it is authoritative. Changing a detector, review,
  inference, session, metadata, CWA, Vulkan or path variable afterwards has no
  effect.
- Existing RC7 settings are preserved exactly, including CWA state and paths.
  Older files missing newer fields use built-in defaults.
- `PANELFORGE_CONFIG` remains the config-directory override.

## 4. Template and image cleanup

- The Dockerfile no longer sets application defaults; it keeps only runtime
  environment (PATH, thread limits, PUID/PGID/UMASK). The health check uses the
  fixed container port 8080.
- The Unraid template retains mounts, host port, PUID/PGID, TZ,
  `--cpus/--memory`, an optional `/dev/dri` device and the masked
  `PANELFORGE_MANGARR_API_KEY` secret. All other application variables are
  removed.
- Compose keeps PUID/PGID/TZ and documents optional secret injection; no
  application defaults.
- No internal path variable is required by normal deployments.

## 5. Verification

- Full pytest suite: **195 passed**
- `ruff check src tests scripts`: clean
- Fresh container with no `settings.json`: defaults created; legacy seeds
  honored once and saved.
- WebUI/API change to detector, backend, review, framing, session, secure
  cookies, direction and automation persisted through container recreation.
- Restarting with conflicting `PANELFORGE_DETECTOR`, `PANELFORGE_REVIEW_POLICY`,
  `PANELFORGE_SESSION_HOURS` and `PANELFORGE_CWA_ENABLED` left saved values
  unchanged.
- An RC7 `settings.json` was loaded in RC8: detector `multipass`, review `warn`,
  session 12 h, CWA disabled and consolidated paths preserved despite
  conflicting environment values.
- Secrets were not present in `settings.json`.
- Final RC8 image built; doctor and a manual-panel KFX conversion passed.
- Version and `latest` images share digest
  `sha256:758d42ede1c90768b6656afec216f3389e5e794d2f4d6484f97e415bea4fd7fc`
  after the release build-test passed.
- The independent CWA assets are attached to the GitHub release with checksums.

## 6. Not changed

- Detection, framing and frozen KFX/Guided View structures.
- Logical identity, planner/virtual volumes, CWA exchange protocol and adapter.
- Authentication hashing, CSRF or secret storage; only the session policy is
  now a saved setting.
