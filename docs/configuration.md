# Configuration ownership

PanelForge separates deployment infrastructure from application behaviour.

- **Docker/container configuration** owns mounts, host port, PUID/PGID,
  timezone, resource limits and optional hardware access.
- **PanelForge settings** own detector, review policy, inference backend,
  software-Vulkan permission, session lifetime, secure cookies, metadata
  enrichment, Mangarr connection, CWA integration, automation policies and
  library direction. They are saved in `/config/settings.json` (mode 0600) and
  edited through the WebUI or `PUT /api/settings`.
- **Runtime secrets** are deployment-injected and never persisted:
  `PANELFORGE_AUTH_TOKEN` (legacy Basic token), `PANELFORGE_MANGARR_API_KEY`,
  and `PANELFORGE_SETUP_TOKEN` (first-run only).

## Application settings and defaults

| Setting | Default | WebUI location |
|---|---|---|
| Detector | `multipass` (`kumiko`, `model`, `hybrid` selectable) | Settings → Detection and inference |
| Inference backend | `onnx-cpu` (`ncnn-cpu`, `ncnn-vulkan`, `auto`) | Settings → Detection and inference |
| Software Vulkan permission | off | Settings → Detection and inference |
| CPU fallback | on | Settings → Detection and inference |
| Guided View framing | `adaptive` (`legacy` selectable) | Settings → Guided View framing |
| Review policy | `require` (`warn`, `full-page`) | Settings → Review and publication |
| Automation enabled | off | Settings → Automation |
| Scan interval | 900 s | Settings → Automation |
| Per-library automation | `manual` (`new`, `auto`) | Settings → Automation |
| Library default direction | `rtl` (`ltr` selectable) | Settings → Automation |
| Session lifetime | 12 h (1–168) | Settings → Security |
| Secure cookies | off | Settings → Security |
| Metadata enrichment | off | Settings → Metadata providers |
| Mangarr URL | empty | Settings → Metadata providers |
| AniList / MangaUpdates / exact-match confirmation | on | Settings → Metadata providers |
| CWA integration | off | Settings → CWA integration |
| CWA exchange directory | `/exchange` | Settings → CWA integration |
| CWA retry / max attempts / readiness age | 15 min / 4 / 24 h | Settings → CWA integration |
| Paths | `/config`, `/panelforge/Books`, `/panelforge/Metadata`, `/work` | container mounts; API/file |

Changes are validated before saving. Atomic writes (`settings.json.tmp` →
fsync → `os.replace`) preserve the previous file on failure and survive
container recreation and application updates.

## WebUI and API

- `GET /api/settings` returns saved application settings; secrets are omitted
  (`api_key_configured` is a boolean only).
- `PUT /api/settings` accepts the same fields; full-library automation requires
  `confirm_full_library=true`.
- The WebUI forms (`/settings`, `/settings/security`) write the same file.
- Session lifetime and the Secure-cookie flag take effect without a restart:
  the session middleware reads the current saved settings on each request.

## Environment compatibility and migration

Legacy application environment variables remain readable **only to seed a
brand-new installation**, when `/config/settings.json` does not exist. The
seeded values are saved immediately. After that:

1. `/config/settings.json` is authoritative.
2. Changing `PANELFORGE_DETECTOR`, `PANELFORGE_REVIEW_POLICY`,
   `PANELFORGE_INFERENCE_BACKEND`, `PANELFORGE_SESSION_HOURS`,
   `PANELFORGE_SECURE_COOKIES`, `PANELFORGE_METADATA_ENRICH`,
   `PANELFORGE_MANGARR_URL`, `PANELFORGE_CWA_ENABLED`,
   `PANELFORGE_ALLOW_SOFTWARE_VULKAN`, path variables or similar has no effect
   on an existing installation.
3. Existing RC7 values are preserved exactly; missing fields in older files use
   the built-in defaults.
4. RC6 settings containing the old CWA installer/handoff fields disable the
   legacy path on load, as before.
5. `PANELFORGE_CONFIG` remains the config-directory override used by the
   service/CLI.

The Dockerfile, Unraid template and Compose example no longer set application
environment defaults. The container listens on internal port 8080; change only
the host port mapping.

## Secret injection

- `PANELFORGE_MANGARR_API_KEY` — optional, masked in the Unraid template or
  supplied by an external secret mechanism. Never written to settings or logs.
- `PANELFORGE_AUTH_TOKEN` — optional legacy Basic token, environment-only.
- `PANELFORGE_SETUP_TOKEN` — optional first-run setup token.

No password, API key, token or session secret is written to `settings.json`.
