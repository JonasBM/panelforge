# 0015 — Configurable password-strength policy

- Status: implemented for v0.1.0-rc.3
- Date: 2026-12-03

## Context

The default 12-character minimum is appropriate for normal deployment, but some
private installations need to accept a shorter existing password or a
deployment-specific credential policy.

## Decision

- The first-run setup screen has **Enforce strong passwords**, enabled by
  default.
- Enabled: non-empty passwords of at least 12 characters.
- Disabled: any non-empty password; empty passwords remain invalid.
- Store `enforce_strong_passwords` in `/config/auth.json` and default it to true
  for existing records that lack it.
- Administrators can change it under **Settings → Security**.
- Apply the stored policy to account creation, password changes and local
  `panelforge reset-password`.
- Do not add a Docker environment variable. Argon2id hashing, session cookies,
  expiry and CSRF behavior are unchanged.

## Consequences

- Changing the policy affects future passwords, not the existing hash.
- Existing rc.2 installations default to enforcing 12 characters until changed.
