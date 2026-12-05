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
  `PANELFORGE_MANGARR_API_KEY`.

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

## Environment

There are no application-behaviour environment variables. Settings come from
the built-in defaults or `/config/settings.json`; the WebUI/API is the only way
to change them. `PANELFORGE_CONFIG` remains the config-directory override used
by the service/CLI.

The Dockerfile, Unraid template and Compose example set no application
defaults. The container listens on internal port 8080; change only the host port
mapping.

## Secret injection

- `PANELFORGE_MANGARR_API_KEY` — optional, masked in the Unraid template or
  supplied by an external secret mechanism. Never written to settings or logs.

No password, API key, token or session secret is written to `settings.json`.
