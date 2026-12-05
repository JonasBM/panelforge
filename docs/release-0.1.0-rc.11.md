# PanelForge v0.1.0-rc.11 — planner rendering and Mangarr credentials

Project version: `0.1.0rc11`. Status: **published as a GitHub pre-release and
public GHCR image.** This release fixes the production planner page and moves
Mangarr credentials into application settings. Detection, conversion,
authentication and CWA architecture are unchanged.

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.11` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.11` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `bb254bd` |
| Published digest | `sha256:ca150d81332feebfbf502b19c69b3a59e5f83f94c5a1b2e5254fda9bde23e101` |

## 1. Planner rendering and performance

- `GET /plan` failed because Jinja resolved `plan.items` to the dictionary
  method. The template now uses explicit dictionary-key access
  (`plan["items"]`, `plan["counts"]["items"]`); all plan row/source accesses use
  the same style.
- Authenticated HTML page tests cover empty and populated libraries, physical
  volumes, virtual volumes, suppressed sources and ambiguous chapters.
- Planning now uses one joined book/logical/metadata query per library instead
  of two queries per book; the series list uses a distinct-series query.
- Mangarr chapter/volume mappings and chapter-first policy keys are computed
  once per series, not per volume/chapter pair.
- Suppressed-source IDs are normalized with one map instead of scanning all
  suppressions for every item.
- Local benchmark with 2,621 archived book rows: plan build ~35 ms,
  serialization ~7 ms, authenticated `/plan` request ~65 ms, HTTP 200.

## 2. Mangarr credential management

- The Mangarr URL and API key are managed together in
  **Settings → Metadata providers**.
- The key is stored in `/config/credentials.json` (0600), atomically and
  owner-preserving; it is never written to `settings.json`.
- The stored value is never returned by the API or rendered in HTML. The form
  shows whether a key is configured and a masked input.
- A blank key preserves the stored value; a typed key replaces it; the clear
  checkbox explicitly removes it. Unrelated settings saves do not touch it.
- **Test connection** calls the live Mangarr `/api/v1/series` API with the URL
  and key in the form.
- Changing the Mangarr URL clears the stored key unless the administrator
  explicitly confirms keeping it for the new server. Test connection applies
  the same confirmation rule.
- Changes update the running settings immediately; no restart is required.
- `PANELFORGE_MANGARR_API_KEY` is removed from the environment loader, Compose,
  docs and the Unraid template. The public template now contains only PUID,
  PGID and TZ as environment variables.

## 3. Verification

- Full pytest suite: **201 passed**
- `ruff check src tests scripts`: clean
- Authenticated `/plan` page renders with empty, physical, virtual, suppressed
  and ambiguous data.
- Credential save/replace/clear, masked display, no API/HTML leakage, and
  persistence are tested.
- Live connection test is tested against a local HTTP Mangarr endpoint,
  including the changed-URL confirmation guard.
- Container WebUI validation: authenticated `/plan` returned 200 with indexed
  planned books, physical/suppressed/ambiguous output; credential save,
  replace, unrelated-save retention, clear, URL-change clearing, explicit
  confirmation and live connection testing all passed. The key persisted
  across container recreation, was absent from settings/API/HTML/logs, and the
  credentials file was mode 0600.
- Version and `latest` share digest
  `sha256:ca150d81332feebfbf502b19c69b3a59e5f83f94c5a1b2e5254fda9bde23e101`
  after build-test passed.

## 4. Not changed

- Detection, framing, KFX/Guided View structures and conversion behavior.
- Administrator authentication/CSRF, CWA exchange protocol and database
  schema.
