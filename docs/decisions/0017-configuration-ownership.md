# 0017 — Configuration ownership: Docker infrastructure vs application settings

Date: 2026-12-05. Status: accepted for RC8.

## Context

RC7 deployments configured application behaviour through a mixture of
`/config/settings.json` and environment variables in the Unraid template,
Compose file and Dockerfile. The loader applied environment overrides after
loading saved settings, so a stale container variable could silently change
detector, review, inference, session or CWA behaviour. Templates also carried
redundant internal path variables.

## Decision

1. Container/Docker configuration owns only deployment infrastructure: mounts,
   host port, PUID/PGID, timezone, resource limits and optional hardware
   (`/dev/dri`).
2. Application behaviour is owned by `/config/settings.json` and the WebUI:
   detector, review/framing, inference backend, software-Vulkan permission,
   session lifetime, secure cookies, metadata enrichment, Mangarr URL, CWA
   integration, automation policies and library direction.
3. Legacy application environment variables seed a brand-new installation when
   `settings.json` does not exist. They are saved immediately and never override
   an existing settings file. `PANELFORGE_CONFIG` remains the config-directory
   override for the service/CLI.
4. Credentials are runtime-injected and never persisted:
   `PANELFORGE_AUTH_TOKEN`, `PANELFORGE_MANGARR_API_KEY` and
   `PANELFORGE_SETUP_TOKEN`.
5. Internal paths keep built-in container defaults (`/config`,
   `/panelforge/Books`, `/panelforge/Metadata`, `/work`, `/models`,
   `/input/manga`, `/exchange`). The image listens on 8080; only the host port
   is deployment configuration.
6. Session lifetime and the Secure-cookie flag are read from current settings
   by the session middleware, so WebUI changes apply without restart.

## Consequences

- Existing RC7 `settings.json` values are preserved; conflicting container
  environment variables are ignored after the file exists.
- Fresh installations may use legacy variables once, then become
  settings-driven.
- Unraid, Compose and Dockerfile examples no longer advertise redundant
  application variables; templates retain the masked Mangarr API-key secret
  and an optional `/dev/dri` device.
- No conversion, detection, framing or CWA integration architecture changes.
