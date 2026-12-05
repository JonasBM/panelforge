# API and WebUI

The FastAPI application runs in the same container as the scanner and worker.
The WebUI is server-rendered Jinja HTML (no Node.js runtime).

## 1. Authentication and exposure

- Default: application-managed administrator. First run automatically shows
  `/setup` and requires username, password and confirmation; no token is used.
  Login creates an HttpOnly SameSite=Lax session cookie. Passwords are stored
  only as salted Argon2id hashes in `/config/auth.json` (0600). Password
  recovery is local-CLI only (`panelforge reset-password`).
- Session mutations require `X-CSRF-Token` (API) or `_csrf` query parameter
  (WebUI forms). Logout and password change are POST-only.
- Explicit `PANELFORGE_AUTH_TOKEN` remains supported for legacy HTTP Basic
  authentication; it is never persisted to `settings.json`.
- `/health`, `/api/version` and non-secret `/api/auth/status` are public.
- Set the session lifetime and Secure-cookie flag under **Settings → Security**
  when served through HTTPS (defaults: 12 hours, Secure off). Both are saved in
  `/config/settings.json`.
- The service is intended for a trusted LAN or a reverse proxy with its own
  authentication/TLS. It does not assume public internet exposure.
- File writes are never accepted from unauthenticated clients. Downloads and
  previews are read-only and resolve only paths recorded in the database under
  the configured output/metadata roots; clients cannot supply filesystem paths.

FastAPI's generated OpenAPI docs are at `/docs` and `/openapi.json`.

## 2. Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | DB/worker/scanner status, counts, last scan |
| GET | `/api/version` | version |
| GET | `/api/auth/status` | setup/admin/legacy/authenticated state (no secrets) |
| GET | `/api/overview` | counts, automation, worker pause, recent events |
| GET | `/api/libraries` | configured libraries |
| GET | `/api/books` | filter by `library`, `state`, `review`, `series`, `q`, `limit`, `offset` |
| GET | `/api/books/{id}` | book detail incl. output existence and preview count |
| GET | `/api/books/{id}/panels` | canonical panels.json |
| GET | `/api/books/{id}/previews/{page}` | numbered preview JPEG |
| GET | `/api/books/{id}/download` | KFX download; `X-Content-SHA256` header |
| POST | `/api/scan` | request a scan |
| POST | `/api/books/{id}/convert` | queue a conversion (manual action) |
| POST | `/api/books/{id}/redetect` | queue a forced redetection |
| GET | `/api/queue` | pause state and jobs |
| POST | `/api/queue/clear` | remove finished jobs (history events remain) |
| POST | `/api/queue/pause?paused=true|false` | pause/resume worker |
| POST | `/api/jobs/{id}/cancel` | cancel a job |
| POST | `/api/books/reexport` | confirmed bulk re-export; JSON `{"confirm": true}`; uses valid cached detection, does not force redetection |
| PUT | `/api/books/{id}/review-policy` | set per-book `inherit`, `require`, `warn` or `full-page` |
| PUT | `/api/series/review-policy` | set per-series review policy (`library_id`, `series`, `policy`) |
| PUT | `/api/series/alias` | set/remove a series alias (`library_id`, `alias`, `canonical`) |
| GET | `/api/books/{id}/audit` | one-click audit ZIP (metadata, previews, KFX; no source CBZ) |
| GET | `/api/books/{id}/metadata` | merged bibliographic metadata, provenance and sidecar status |
| GET | `/api/plan` | read-only volume/chapter plan, suppression and ambiguity preview |
| POST | `/api/plan/queue` | confirmed queue of selected logical plans; never queues the whole library automatically |
| GET | `/api/cwa/status` | exchange/adapter readiness and outbox counts |
| POST | `/api/cwa/submit-completed` | confirmed handoff of already-published outputs without detection |
| POST | `/api/jobs/{id}/retry` | retry failed/cancelled/interrupted |
| POST | `/api/jobs/{id}/priority?priority=N` | set queue priority |
| GET | `/api/history` | events and jobs |
| GET | `/api/system` | doctor report and service paths |
| GET | `/api/settings` | settings (token masked) |
| PUT | `/api/settings` | update settings; full-library auto requires `confirm_full_library` |
| GET | `/api/download/zip?ids=1&ids=2` | streamed ZIP of selected outputs (comma or repeated ids) |

Example:

```bash
curl -u u:TOKEN -X POST http://host:8080/api/books/12/convert
curl -u u:TOKEN http://host:8080/api/books/12/download -o book.kfx
curl -u u:TOKEN -H 'Content-Type: application/json' \
  -d '{"confirm": true}' http://host:8080/api/books/reexport
```

ZIP downloads are written to a temporary file under `/work/downloads` and
streamed from disk; they are not built in memory.

## 3. WebUI

- **Overview:** books, converted, queued, active, failed, review, missing,
  automation/worker state, recent activity, scan/pause actions.
- **Library:** filter by library/state/review/search; series/chapter list;
  book status, direction, review, KFX link, convert action.
- **Book:** metadata, source/output checksums, detector/exporter versions,
  panel/review per page, preview links, convert/redetect/download actions.
- **Queue:** jobs, stage, progress, attempts, errors, pause/resume, cancel,
  retry, scan.
- **Review:** read-only list of books requiring review with reasons and preview
  counts. A full manual panel editor is a later milestone; the durable
  `overrides.json` format is already supported by the pipeline.
- **History:** jobs and events.
- **Plan:** read-only volume/chapter preview with selected-source and conflict
  details; no automatic whole-library queueing.
- **Settings:** paths/libraries (read-only), automation enablement, scan
  interval, per-library policy, metadata providers and optional CWA exchange.
  Submission of existing completed books requires explicit confirmation.
  Enabling full-library automation requires the explicit confirmation checkbox.
- **System:** versions, dependencies, exporter/detector availability, counts
  and configured paths.

All UI forms that mutate state are hidden/disabled until setup/login. Session
mutations require CSRF tokens; the API enforces the same authentication and
CSRF rules.

## 4. Concurrency

The scanner is a thread; the processing worker is a **separate process**. KFX
generation can hold the Python GIL, so a separate process keeps the ASGI event
loop responsive. Measured with a real 20-page chapter converting: health
requests stayed under 8 ms. SQLite uses WAL and short transactions so the
worker and API do not block each other.
