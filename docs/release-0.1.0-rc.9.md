# PanelForge v0.1.0-rc.9 — tokenless setup and local password reset

Project version: `0.1.0rc9`. Status: **published as a GitHub pre-release and
public GHCR image.** This release changes authentication and first-run behaviour
only; conversion, detection, framing, Guided View geometry and CWA integration
are unchanged.

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.9` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.9` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `d4f47ae` |
| Published digest | `sha256:2fbd0d4ce5b7d32c597b2341966629812f25289ae189c8b0cfc0348eef0eed52` |

## 1. First-run setup

- With no administrator account, the WebUI automatically redirects `/` to the
  administrator creation page.
- The form requires username, password and password confirmation.
- No setup token is required, generated, read from the environment or stored as
  a file. Obsolete `/config/setup-token` files are removed on startup.
- Account creation is atomic: the complete `auth.json` is installed with an
  exclusive hard link. Concurrent first-run requests can create exactly one
  administrator; the loser is redirected to `/login`.
- Once an administrator exists, `/setup` redirects to `/login` and cannot
  create another account. Protected application functionality remains
  inaccessible until setup is complete.

## 2. Local password recovery

```bash
panelforge reset-password --config-dir /config
```

From the existing container console, the command:

- requires an existing administrator;
- prompts twice for the new password without echoing it;
- uses the existing `auth.json` storage and Argon2id hashing;
- applies the current strong-password policy;
- increments the authentication epoch, invalidating every existing session on
  its next request without a restart or container recreation;
- writes only `auth.json`; settings, books, metadata and conversion state are
  unchanged;
- never reopens public registration.

There is no unauthenticated HTTP password-reset route. The container entrypoint
now recognises `reset-password` as a CLI subcommand.

## 3. Compatibility

- Existing administrator accounts and passwords are preserved.
- Older `auth.json` files without `session_epoch` are treated as epoch 0;
  existing sessions remain valid until a password change/reset or expiry.
- Obsolete setup-token files are deleted; no other `/config` state is touched.
- Legacy `PANELFORGE_AUTH_TOKEN` remains supported for explicit installations
  and does not reopen registration.
- The atomic auth-file writer preserves the existing file owner, so a console
  command run as root does not break the service running as PUID/PGID.

## 4. Documentation

- README and authentication/API/install/operations/storage/security docs updated.
- Unraid template overview now says the administrator is created directly in
  the WebUI and documents `panelforge reset-password`; no setup-token file.
- Decision 0018 records the model.

## 5. Verification

- Full pytest suite: **198 passed**
- `ruff check src tests scripts`: clean
- Fresh container: `/` redirects to setup, no setup-token file, account created.
- Concurrent first-run POSTs: one administrator, one login; the other request
  could not authenticate.
- Existing RC8-style admin (no `session_epoch`) plus setup-token file: token
  removed, login preserved, setup disabled.
- Password reset through the container console: hidden prompts, Argon2id
  updated, old session 401, new login works, settings file hash unchanged,
  `auth.json` ownership preserved.
- Session survived container recreation before reset; after reset it was
  invalidated without restarting the service.
- Final image built; version and `latest` share digest
  `sha256:2fbd0d4ce5b7d32c597b2341966629812f25289ae189c8b0cfc0348eef0eed52`
  after the release build-test passed.

## 6. Not changed

- Conversion, detection, framing and frozen KFX/Guided View structures.
- CWA integration, planner, metadata and storage contracts.
- CSRF, session cookie flags, Argon2id parameters or legacy token handling.
