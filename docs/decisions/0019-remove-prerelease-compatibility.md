# 0019 — Remove pre-release compatibility code

Date: 2026-12-05. Status: accepted for RC10; Mangarr credential storage updated
by decision 0020.

## Context

PanelForge has no released users; development is still validating the initial
installation. RC8 and RC9 accumulated migration and compatibility paths for
earlier pre-release layouts, authentication records and environment variables.
They add branches that cannot be exercised by any supported installation.

## Decision

Remove:

- the setup-token file constant and cleanup logic;
- authentication compatibility for records without `session_epoch`;
- legacy `PANELFORGE_AUTH_TOKEN` HTTP Basic authentication and its settings,
  API, template, test and documentation paths;
- application environment-variable seeding and all related fallbacks;
- the `/output`/`/metadata` storage-layout migration and RC6 CWA settings
  compatibility;
- the CWA adapter's fallback to the source-derived `PANELFORGE` identifier;
- tests and documentation that exist only for those paths.

Retain:

- current administrator session authentication, CSRF, Argon2id hashing, the
  session epoch, atomic first-run creation and local `reset-password`;
- SQLite migrations and publication/recovery mechanisms, which protect schema
  and data integrity rather than pre-release compatibility;
- `PANELFORGE_CONFIG` as the service/CLI config-directory override; the
  credential store replaced the environment secret in RC11 (decision 0020);
- the `adaptive`/`legacy` framing policy, which is a current selectable
  rendering feature, not a migration path.

## Consequences

- One current authentication and configuration implementation.
- Administrator records require `session_epoch`; first-run setup creates it.
- No application settings are read from the environment.
- All settings come from built-in defaults or `/config/settings.json`.
- Future compatibility mechanisms require an explicit request.
