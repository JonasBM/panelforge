# 0018 — Tokenless first-run setup and local password reset

Date: 2026-12-05. Status: accepted for RC9; pre-release compatibility portions
superseded by decision 0019.

## Context

RC8 first-run setup required a one-time `/config/setup-token` file (or the
`PANELFORGE_SETUP_TOKEN` environment variable). This added a deployment step,
a token lifecycle and an environment secret for a service that is normally
reached only from the LAN or behind an authenticating reverse proxy. Password
recovery was implemented but did not invalidate existing sessions.

## Decision

1. When no administrator exists, `/` automatically shows the administrator
   creation page. The form requires username, password and confirmation. No
   token file or environment variable is generated or read.
2. Account creation writes `auth.json` with an exclusive hard link. Concurrent
   first-run requests cannot create more than one administrator.
3. Once an administrator exists, `/setup` redirects to `/login` and refuses to
   create another account. There is no public registration route.
4. This release removed the legacy `PANELFORGE_AUTH_TOKEN` mode; session login
   is the only authentication mechanism.
5. Password recovery is local-CLI only:
   `panelforge reset-password --config-dir /config`. It uses hidden interactive
   prompts, the existing Argon2id storage and the current strong-password
   policy. No HTTP reset route exists.
6. `auth.json` carries a `session_epoch`. Login records it in the session;
   password changes and local resets increment it and invalidate every existing
   session on its next request. No restart or container recreation is needed.
7. Existing administrators are preserved. Records without `session_epoch` are
   epoch 0. Obsolete `setup-token` files are deleted on startup.

## Consequences

- First-run deployment needs no out-of-band secret.
- `PANELFORGE_SETUP_TOKEN` is removed.
- `PANELFORGE_AUTH_TOKEN` is removed; administrator sessions are the only
  authentication path.
- Password recovery is available from the container console without exposing a
  network endpoint.
- CSRF, Argon2id hashing and session cookie flags are unchanged.
