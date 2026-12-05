# PanelForge v0.1.0-rc.10 — clean configuration and authentication

Project version: `0.1.0rc10`. Status: **published as a GitHub pre-release and
public GHCR image.** This release removes compatibility code for earlier
pre-release implementations and keeps one current architecture. Conversion,
detection, framing and Guided View are unchanged.

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.10` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.10` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `8a6b7d4` |
| Published digest | `sha256:2452344024b32bce4d4bda678b359f9aa521572fd4ddef8185a47c413766c46e` |

## 1. Removed pre-release compatibility

- Setup-token constant and cleanup logic.
- Authentication fallbacks for records without `session_epoch`.
- Legacy `PANELFORGE_AUTH_TOKEN` HTTP Basic authentication from settings, API,
  templates, tests and docs. Authentication is session-only.
- Application environment-variable seeding and all related fallbacks.
- `/output`/`/metadata` storage-layout migration and RC6 CWA settings handling.
- CWA adapter fallback to the source-derived `PANELFORGE` identifier; records
  are matched by `PANELFORGE-LOGICAL`.
- Tests and documentation that existed only for those paths.

## 2. Retained current functionality

- Atomic first-run administrator creation, automatic setup display, Argon2id
  hashing, CSRF, session epoch invalidation and local `reset-password`.
- SQLite schema migrations and publication/recovery mechanisms (data-integrity
  mechanisms, not pre-release compatibility).
- `PANELFORGE_CONFIG` as the config-directory override and
  `PANELFORGE_MANGARR_API_KEY` as a runtime secret.
- The `adaptive`/`legacy` Guided View framing option, which is a current
  selectable rendering policy.
- All settings in `/config/settings.json`, edited through the WebUI.

## 3. Authentication

- No administrator: `/setup` is shown automatically; username, password and
  confirmation are required.
- Account creation is atomic and disabled after the administrator exists.
- `auth.json` requires `session_epoch`; login stores it in the session.
- `panelforge reset-password` prompts interactively, updates Argon2id, bumps
  the epoch and invalidates all sessions without restart.
- No token login and no unauthenticated HTTP reset.

## 4. Configuration

- Built-in defaults apply on a fresh start.
- `settings.json` is the sole application-behaviour configuration.
- No `PANELFORGE_DETECTOR`, `PANELFORGE_REVIEW_POLICY`,
  `PANELFORGE_INFERENCE_BACKEND`, session, metadata, CWA, Vulkan or path
  environment variables are read.
- Only `PANELFORGE_CONFIG` (config directory) and
  `PANELFORGE_MANGARR_API_KEY` (runtime secret) remain.

## 5. Verification

- Full pytest suite: **195 passed**
- `ruff check src tests scripts`: clean
- Fresh container: automatic setup, administrator creation, session login.
- Concurrent setup: exactly one administrator.
- Password reset from the container console: new Argon2id hash, old sessions
  401, new login works, settings untouched.
- Container recreation: administrator and settings persist; old sessions follow
  the epoch rules.
- Final image built; version and `latest` share digest
  `sha256:2452344024b32bce4d4bda678b359f9aa521572fd4ddef8185a47c413766c46e`
  after the release build-test passed.

## 6. CWA assets

The metadata reader is unchanged; the adapter no longer falls back to the
source-derived identifier. Both are attached to the release:

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.0.py` | `5f7de709e58beb212cdb2e636f4461561b6c63faa22bfba0134d3d9ef4aebcde` |

## 7. Not changed

- Detection, framing, KFX/Guided View structures and CWA exchange protocol.
- Planner, metadata, storage contract and database schema integrity.
