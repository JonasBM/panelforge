# Authentication and sessions

PanelForge v0.1.0-rc.3 uses an application-managed administrator account by
default. No password or password hash is stored in Docker environment variables,
the Unraid template, the settings API or logs.

## Modes

| State | Behaviour |
|---|---|
| No administrator and no legacy token | Setup required. UI redirects to `/setup`; API reads return 401 and writes 403 until an administrator exists. |
| Administrator exists | Login required for the WebUI; session cookie authentication for reads/writes. |
| `PANELFORGE_AUTH_TOKEN` explicitly set | Legacy HTTP Basic compatibility: the token remains valid for API/UI writes. Existing token deployments are not broken. |
| Administrator plus legacy token | Both are accepted; session login is available and Basic token remains valid. |

## First-run setup

At first startup `AuthManager` creates only:

- `/config/session-secret` — persistent session-signing key, mode 0600.

When no administrator exists (and no legacy token is configured), opening the
WebUI automatically shows `/setup`. No setup token is generated, stored or read
from the environment. The form requires username, password and password
confirmation.

Account creation is atomic: the complete `auth.json` is created with an
exclusive hard link, so concurrent first-run requests can create only one
administrator. Once an administrator exists, `/setup` redirects to `/login` and
cannot create another account.

The password must be at least 12 characters unless the strong-password policy
is disabled on the setup form. Only an Argon2id hash (salted, time cost 3,
memory 64 MiB, parallelism 4) is written to `/config/auth.json`. The file is
mode 0600 and is never returned by the settings API. Any obsolete
`/config/setup-token` file from RC8 or earlier is removed on startup.

## Login, cookies and CSRF

- `GET/POST /login` is the login screen; failed attempts show a generic error.
- Successful login establishes a signed session cookie:
  - HttpOnly, SameSite=Lax;
  - Max-Age from the saved session lifetime (default 12 hours), editable in
    **Settings → Security**;
  - `Secure` when the saved secure-cookie setting is enabled (use behind
    HTTPS), also editable in **Settings → Security**.
- The session contains an expiration timestamp, a random CSRF token and the
  authentication epoch. A password change or local reset increments the epoch,
  so every existing session is rejected on its next request.
- Every session-authenticated mutation requires `X-CSRF-Token` (API) or the
  `_csrf` query parameter (WebUI forms). Basic legacy-token writes do not use
  the cookie and retain the existing same-origin/token checks.
- `/logout` is POST-only and CSRF-protected.
- `/account/password` changes the password after verifying the current one and
  rotates the session/CSRF token.
- `/api/auth/status` reports setup/admin/legacy/authenticated state; it never
  returns a hash or password.

## Password strength policy

The administrator policy is persisted in `auth.json` as
`enforce_strong_passwords` and defaults to enabled.

- Enabled: passwords must be at least 12 characters.
- Disabled: any non-empty password is accepted.
- First-run setup shows the checkbox enabled by default.
- Administrators can change it under **Settings → Security**.
- The policy applies to account creation, password changes and local CLI resets.
- Existing accounts without the field are treated as enabled.
- No Docker environment variable is added for this policy; Argon2id hashing,
  sessions and CSRF protection are unchanged.

## Password reset

There is no email, HTTP endpoint or external reset service. Use the local CLI
from the existing container console:

```bash
panelforge reset-password --config-dir /config
```

The command:

- requires an existing administrator account;
- prompts twice for the new password without echoing it;
- applies the current strong-password policy and Argon2id hashing;
- increments the authentication epoch so every existing session is invalidated
  immediately, without restarting or recreating the container;
- writes only `/config/auth.json`; settings, books, metadata and conversion
  state are untouched;
- never reopens public account registration.

There is no unauthenticated password-reset route in the HTTP API.

## Persistence, upgrades and migration

- `/config/auth.json` and `/config/session-secret` are on persistent storage and
  survive restarts, container recreation and image upgrades.
- Existing administrator accounts are preserved; an older `auth.json` without
  a `session_epoch` is treated as epoch 0.
- Obsolete `/config/setup-token` files from RC8 and earlier are removed on
  startup without touching the administrator account.
- The legacy `PANELFORGE_AUTH_TOKEN` is read only from the environment; the
  settings writer explicitly stores an empty token and never persists it.
- To migrate from legacy token auth: remove `PANELFORGE_AUTH_TOKEN`, keep
  `/config` mounted, restart, and complete `/setup`. Do not delete existing
  metadata/output.
- To keep legacy behavior, explicitly set the token environment variable; the
  default Unraid template no longer contains it.
- Passwords/hashes are absent from settings JSON, API responses and logs.

## Tests

Python service tests cover automatic first-run setup without a token, atomic
concurrent account creation, Argon2id hash storage, setup disabled after
creation, existing-installation migration, session cookie flags, CSRF
rejection, password change/reset session invalidation, logout, login and legacy
token compatibility. The Playwright `tests/browser/auth_check.mjs` covers the
real setup/login/password/logout flow.
