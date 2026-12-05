# Production security review — v0.1.0-rc.3

Date: 2026-12-03. Scope: FastAPI service, WebUI editor, service/worker, Docker.

## Authentication and authorization

- Public endpoints are limited to `/health`, `/api/version` and the non-secret
  `/api/auth/status`.
- Default authentication is an application-managed administrator account:
  salted Argon2id password hash in `/config/auth.json` (0600), automatic
  first-run setup with no token or public registration, signed HttpOnly
  SameSite=Lax session cookies with expiration, and CSRF tokens on mutations.
  Account creation is atomic; password changes and local resets invalidate all
  existing sessions.
- All mutation endpoints require an authenticated session with a matching CSRF
  token plus same-origin validation (`_require_write`).
- Whole-book approval requires `confirm: true` in the JSON body; the WebUI also
  asks for an explicit dialog confirmation.
- No administrator/token means setup-required: UI redirects to `/setup`, API
  reads return 401, writes return 403. First startup defaults to discovery-only,
  automation off, and review policy `require`.

## CSRF

- Requests with an `Origin` header must match the request `Host`.
- Basic credentials are not accepted from a cross-origin browser POST.
- The reverse proxy must preserve the public Host header when it sits in front
  of the service. No CORS middleware is enabled.

## Password policy

The first-run setup has **Enforce strong passwords** enabled by default
(12-character minimum). Administrators can disable it under Settings → Security;
any non-empty password is then accepted. The policy is persisted with the
administrator record, applies to creation, change and local reset, and defaults
to enabled for existing records missing the field. Argon2id hashing, sessions
and CSRF behavior are unchanged. No new environment variable is introduced.

## Password/token handling and logs

- Passwords are never stored in plaintext; only salted Argon2id hashes are
  written to `/config/auth.json` (0600).
- The Mangarr API key is stored in `/config/credentials.json` (0600), never in
  `settings.json`, API responses, rendered HTML or logs. It is replaced or
  cleared through an authenticated, CSRF-protected Settings action.
- First-run setup requires username, password and confirmation; it has no token
  file or environment variable. Once an administrator exists the setup endpoint
  cannot create another account.
- Password recovery is local-CLI only (`panelforge reset-password`), prompts
  without echo and applies Argon2id. There is no unauthenticated HTTP reset.
- The settings API never exposes passwords, hashes or session material.
- Passwords/hashes/tokens are not included in API JSON, KFX metadata, URLs or
  normal logs. Login failures use a generic error.
- Session secrets and administrator hashes are not exposed by the settings API.

## Files and paths

- Download/preview/editor-image endpoints never accept client paths. They use
  database/source identities and `safe_join`, which rejects `..` and symlink
  escapes outside `/output` or `/metadata`.
- Source pages are read through the archive API; the source library is mounted
  read-only and never written.
- ZIP downloads are staged under `/work` and deleted after streaming.
- The Docker image scan found no `.cbz`, `.kfx`, `.db`, `settings.json`,
  `overrides.json` or `candidates.json`; demo samples/state live outside the
  repository and build context.

## Concurrency and data loss

- Overrides use an exclusive file lock and revision compare-and-swap; stale
  editor saves get HTTP 409.
- Publication uses staging, checksums and restart reconciliation; the last
  valid output is not deleted on failure.
- Book approval is explicit and revision-checked.

## Reverse proxy

`forwarded_allow_ips` now defaults to `127.0.0.1` instead of `*`. When the proxy
runs in another container, set `PANELFORGE_FORWARDED_ALLOW_IPS` to its address or
subnet. Put the service behind a TLS reverse proxy for remote access; Basic auth
alone is a LAN baseline.

## Residual risks / limitations

- No built-in rate limiting or account lockout; put it behind the proxy/Ingress
  if exposed beyond a trusted LAN.
- The built-in session login is a LAN baseline; use TLS termination at the
  private reverse proxy and enable the Secure-cookie setting under
  **Settings → Security**.
- No email-based password reset exists; reset requires local console access or
  an authenticated password change.
- The service does not enforce a CSP, but templates are autoescaped and editor
  JS is local/static.
- No demo credentials are bundled in the repository image; local demo state
  lives outside the build context.
- No independent penetration test was performed.
