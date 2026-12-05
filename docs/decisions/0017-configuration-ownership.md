# 0017 — Configuration ownership: Docker infrastructure vs application settings

Date: 2026-12-05. Status: accepted for RC8; application environment seeding and
token compatibility removed in RC10 (decision 0019).

## Context

Earlier deployments configured application behaviour through a mixture of
`/config/settings.json` and environment variables in the Unraid template,
Compose file and Dockerfile. The loader applied environment overrides after
loading saved settings, so a stale container variable could silently change
detector, review, inference, session or CWA behaviour. Templates also carried
redundant internal path variables.

## Decision

1. Container/Docker configuration owns only deployment infrastructure: mounts,
   host port, PUID/PGID, timezone and optional hardware (`/dev/dri`).
2. Application behaviour is owned by `/config/settings.json` and the WebUI:
   detector, review/framing, inference backend, software-Vulkan permission,
   session lifetime, secure cookies, metadata enrichment, Mangarr URL, CWA
   integration, automation policies and library direction.
3. There are no application-behaviour environment variables.
   `PANELFORGE_CONFIG` remains the config-directory override for the
   service/CLI.
4. Application-owned credentials (the Mangarr API key) are stored in
   `/config/credentials.json` (0600) and edited in the WebUI; they are never
   returned by the settings API or rendered in HTML.
5. Internal paths keep built-in container defaults (`/config`,
   `/panelforge/Books`, `/panelforge/Metadata`, `/work`, `/models`,
   `/input/manga`, `/exchange`). The image listens on 8080; only the host port
   is deployment configuration.
6. Session lifetime and the Secure-cookie flag are read from current settings
   by the session middleware, so WebUI changes apply without restart.

## Consequences

- Fresh installations and existing files use the same built-in defaults and
  saved settings; environment variables cannot alter them.
- Unraid, Compose and Dockerfile examples advertise no application variables;
  the template retains only the masked Mangarr API-key secret. Optional
  hardware is added by the administrator in the Unraid WebUI.
- No conversion, detection, framing or CWA integration architecture changes.
