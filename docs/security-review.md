# Production security review — v0.1.0-rc.1

Date: 2026-12-03. Scope: FastAPI service, WebUI editor, service/worker, Docker.

## Authentication and authorization

- Public endpoints are limited to `/health` and `/api/version`.
- All read APIs/UI require HTTP Basic when `PANELFORGE_AUTH_TOKEN` is set.
- All mutation endpoints require the token **and** a same-origin request
  (`_require_write`): scan, convert, redetect, queue pause/clear/cancel/retry/
  priority, settings PUT, UI form actions, editor save/reset/approve/build
  candidates.
- Whole-book approval requires `confirm: true` in the JSON body; the WebUI also
  asks for an explicit dialog confirmation.
- Without a token the UI is read-only and writes return 403. First startup
  defaults to discovery-only, automation off, and review policy `require`.

## CSRF

- Requests with an `Origin` header must match the request `Host`.
- Basic credentials are not accepted from a cross-origin browser POST.
- The reverse proxy must preserve the public Host header when it sits in front
  of the service. No CORS middleware is enabled.

## Token handling and logs

- The settings API masks the token as `***`; the WebUI never renders it.
- Settings file is written with mode 0600 and an atomic replace.
- The token is not included in API JSON, KFX metadata, URLs or normal logs.
- Container environment/token visibility remains a deployment concern; use a
  secret-capable orchestration or a protected env file where available.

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
- HTTP Basic is only as strong as the token and TLS termination.
- The service does not enforce a CSP, but templates are autoescaped and editor
  JS is local/static.
- No demo credentials are bundled in the repository image; local demo state
  lives outside the build context.
- No independent penetration test was performed.
