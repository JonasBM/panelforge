# 0020 — Application-owned Mangarr credential

Date: 2026-12-05. Status: accepted for RC11.

## Context

The Mangarr API key was injected through `PANELFORGE_MANGARR_API_KEY`, while the
URL lived in `settings.json`. The Unraid template therefore carried a
credential variable, and the key could not be replaced, cleared or tested from
the WebUI. RC10 removed environment configuration generally.

## Decision

1. The Mangarr URL and API key are managed together under
   **Settings → Metadata providers**.
2. The API key is stored in `/config/credentials.json` with mode 0600,
   written atomically and owner-preserving. It is never written to
   `settings.json`.
3. The settings API returns only `api_key_configured`; the WebUI renders a
   masked input with no stored value. Secrets are not logged.
4. A blank key field preserves the current key. A typed value replaces it; an
   explicit clear checkbox removes it. Unrelated settings saves never touch it.
5. **Test connection** calls the live Mangarr `/api/v1/series` endpoint with the
   URL/key in the form. Existing stored keys are used for a changed URL only
   when the administrator checks the explicit confirmation.
6. Saving a changed URL without confirmation clears the stored key, preventing
   an existing credential from being sent to an unverified server.
7. Changes update the in-memory settings immediately; no restart is required.
8. No `PANELFORGE_MANGARR_API_KEY` environment fallback or migration remains.

## Consequences

- The public Unraid template contains only PUID, PGID and TZ environment
  variables and no credential field.
- Credentials survive container recreation with the `/config` mount and are
  covered by normal appdata restrictions.
- CSRF and administrator authentication protect all credential changes.
