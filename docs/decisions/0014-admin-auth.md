# 0014 — Application-managed administrator authentication

- Status: implemented for v0.1.0-rc.2; setup-token and legacy-token portions
  superseded by decisions 0018 and 0019
- Date: 2026-12-03

## Context

Docker environment variables and Unraid XML are visible to anyone with host or
container inspection access. Storing a plaintext authentication token there is
not acceptable for initial deployment.

## Decision

- First-run `/setup` creates an administrator; it requires the one-time token in
  `/config/setup-token` (0600), deleted after success.
- Store only a salted Argon2id hash in `/config/auth.json` (0600). No plaintext
  password or hash is returned by the settings API or written to logs.
- Login uses a signed HttpOnly SameSite=Lax session cookie with configurable
  expiry (`PANELFORGE_SESSION_HOURS`, default 12). `PANELFORGE_SECURE_COOKIES`
  enables the Secure flag behind HTTPS.
- Session-authenticated mutations require a CSRF token via header or hidden form
  field; logout and password change are POST-only. The session/CSRF token is
  rotated on password change.
- `/account/password` verifies the current password and updates the hash.
- Local console password reset: `panelforge reset-password --config-dir /config`.
- A persistent `/config/session-secret` signs sessions across restarts.
- Legacy `PANELFORGE_AUTH_TOKEN` remains accepted for explicitly configured
  installations, but is environment-only and never persisted to `settings.json`.
- Remove the auth-token variable from the default Unraid template.

## Evidence

- API tests cover setup-token rejection, Argon2id-only storage, session cookie
  flags, CSRF rejection, password change, login/logout, legacy token and reset.
- Playwright `tests/browser/auth_check.mjs` covers the browser flow.
- Manual container test: setup, login, password change, restart persistence and
  legacy-token compatibility.

## Consequences

- The first-run token must be read from the persistent config volume or console.
- Password reset requires local console access; there is no email reset service.
- Existing token users can keep the environment variable or remove it and
  complete setup; no metadata/output migration is required.
