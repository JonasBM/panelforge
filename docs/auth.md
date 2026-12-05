# Authentication and sessions

PanelForge v0.1.0-rc.3 uses an application-managed administrator account by
default. No password or password hash is stored in Docker environment variables,
the Unraid template, the settings API or logs.

## Modes

| State | Behaviour |
|---|---|
| No administrator and no legacy token | Setup required. UI redirects to `/setup`; API reads return 401 and writes 403 until an administrator exists. |
| Administrator exists | Login required for the WebUI; session cookie authentication for reads/writes. |
| `PANELFORGE_AUTH_TOKEN` explicitly set | Legacy HTTP Basic compatibility: the token remains valid for API/UI writes. No setup token is generated. Existing token deployments are not broken. |
| Administrator plus legacy token | Both are accepted; session login is available and Basic token remains valid. |

## First-run setup

At first startup `AuthManager` creates:

- `/config/session-secret` — persistent session-signing key, mode 0600;
- `/config/setup-token` — one-time token, mode 0600, only while setup is pending.

Open `/setup`, read the token from `/config/setup-token` (appdata share or
container console), and create the administrator. The token is required to
create the account; an unauthenticated or wrong-token request cannot create an
administrator. The token file is deleted after success.

The password must be at least 12 characters. Only an Argon2id hash (salted,
time cost 3, memory 64 MiB, parallelism 4) is written to `/config/auth.json`.
The file is mode 0600 and is never returned by the settings API.

## Login, cookies and CSRF

- `GET/POST /login` is the login screen; failed attempts show a generic error.
- Successful login establishes a signed session cookie:
  - HttpOnly, SameSite=Lax;
  - Max-Age from the saved session lifetime (default 12 hours), editable in
    **Settings → Security**;
  - `Secure` when the saved secure-cookie setting is enabled (use behind
    HTTPS), also editable in **Settings → Security**.
- The session contains an expiration timestamp and a random CSRF token.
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

There is no email or external reset service. Use the local CLI with console
access and an interactive hidden prompt:

```bash
panelforge reset-password --config-dir /config
# or inside the container:
docker exec -it panelforge panelforge reset-password --config-dir /config
```

The command verifies an administrator exists, prompts twice without echoing,
and replaces only the Argon2id hash. Existing sessions remain valid until their
cookie expiration; restart the container to invalidate all sessions immediately
if needed.

## Persistence, upgrades and migration

- `/config/auth.json`, `/config/session-secret` and `/config/setup-token` are on
  persistent storage and survive restarts and image upgrades.
- The legacy `PANELFORGE_AUTH_TOKEN` is read only from the environment; the
  settings writer explicitly stores an empty token and never persists it.
- To migrate from legacy token auth: remove `PANELFORGE_AUTH_TOKEN`, keep
  `/config` mounted, restart, and complete `/setup`. Do not delete existing
  metadata/output.
- To keep legacy behavior, explicitly set the token environment variable; the
  default Unraid template no longer contains it.
- Passwords/hashes are absent from settings JSON, API responses and logs.

## Tests

Python service tests cover setup-token rejection, account creation, Argon2id
hash storage, session cookie flags, CSRF rejection, password change, logout,
login, legacy token compatibility and local password reset. The Playwright
`tests/browser/auth_check.mjs` covers the real setup/login/password/logout flow.
