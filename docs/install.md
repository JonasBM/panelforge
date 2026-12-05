# Installing PanelForge (beta)

PanelForge is distributed as one Linux AMD64 container. The beta release is
`v0.1.0-rc.9`; do not treat it as a final stable release. Source libraries are
always mounted read-only.

## Unraid

Community Applications submission has **not** been made; PanelForge will not
appear in Apps yet. Install the generic template manually through the Unraid
WebUI (Docker → Add Container → template URL) or use the Docker command below.

1. Use `https://raw.githubusercontent.com/JonasBM/panelforge/main/unraid/panelforge.xml`
   as the beta template.
2. On first start, open the WebUI; the administrator creation page is shown automatically. No setup token is required or created.
3. Map:
   - `/config` → persistent appdata
   - `/input/manga` → your source library (read-only)
   - `/panelforge` → persistent parent containing `Books/` and `Metadata/`
   - `/exchange` → optional restricted CWA exchange (only when CWA handoff is enabled)
   - `/work` → persistent or cache-backed scratch space
4. Keep PUID=99, PGID=100 unless your share permissions require otherwise.
5. Do not enable privileged mode. Vulkan is optional and off by default; map
   `/dev/dri/renderD128` only if you deliberately want NCNN Vulkan.
6. On first start, the setup screen shows **Enforce strong passwords** enabled
   by default (12 characters minimum); administrators can change this under
   **Settings → Security**. Only discovery runs otherwise. Open the WebUI, review settings, then
   convert books manually or enable an automation policy.

The generic template is `unraid/panelforge.xml`; the repository profile is
`ca_profile.xml`; the icon placeholder is `unraid/panelforge-icon.png`.
No personal library paths are included in the public template.

## Docker

```bash
docker run -d --name panelforge \
  --restart unless-stopped --cpus=2 --memory=4g \
  -p 8080:8080 \
  -e PUID=99 -e PGID=100 \
  -e TZ=America/Sao_Paulo \
  -v /path/to/config:/config \
  -v /path/to/library:/input/manga:ro \
  -v /path/to/panelforge:/panelforge \
  -v /path/to/work:/work \
  ghcr.io/jonasbm/panelforge:latest
```

Detector, review policy, inference backend, metadata, CWA integration,
automation and session policy are configured in the WebUI and saved in
`/config/settings.json`; they are not container environment variables.

The container runs as PUID/PGID 99/100 by default when started as root; when
started with `--user`, those values are left alone. Mounts must be writable by
that identity. The source mount is read-only. On first start, open the WebUI
and create the administrator account; passwords are stored only as Argon2id
hashes. If the administrator password is lost, run
`panelforge reset-password` from the container console. Existing installations
may still set `PANELFORGE_AUTH_TOKEN` explicitly for legacy HTTP Basic
compatibility.

Open `http://<host>:8080/`, complete `/setup` if this is a new installation, and
log in with the administrator account. The session cookie is HttpOnly and
SameSite=Lax; set the lifetime and the Secure flag under
**Settings → Security** (defaults: 12 hours, Secure off).

## Docker Compose

The repository includes a generic [`docker-compose.yml`](../docker-compose.yml)
using `ghcr.io/jonasbm/panelforge:latest`, PUID/PGID 99/100, generic bind mounts
and no authentication token. Pin a version-specific tag in the `image:` line for
reproducible deployments. Complete `/setup` after the first start.

## Reverse proxy

Terminate TLS at a private reverse proxy and preserve the public `Host` header.
Set `PANELFORGE_FORWARDED_ALLOW_IPS` to the proxy address/subnet if it is not
localhost. Do not expose the container directly to the public internet.

## First run and review policy

- Default detector: Multipass.
- Default inference: ONNX CPU.
- Default framing: adaptive content-first (`adaptive`). Legacy uniform 1.2%
  framing is selectable under **Settings → Guided View framing**; changing it
  and re-exporting reuses cached detection and preserves manual viewport
  overrides. **Settings → Apply framing to existing books** queues a confirmed
  cached re-export for converted books. See
  [adaptive-framing.md](adaptive-framing.md).
- Default automation: manual; discovery does not convert books.
- Default review policy: `require`; a book with unresolved pages gets metadata,
  previews and diagnostics, but no KFX until pages are approved. Only
  `review`-severity pages are mandatory; internal refinement flags are
  `advisory`. Per-book and per-series policies can override the global setting.
- The book page offers a severity-filtered page gallery, a one-click audit ZIP
  (metadata, previews and KFX, never the source CBZ) and a per-book policy
  selector. Settings → Series policies and aliases manages series-wide policy
  and canonical names.
- Optional metadata enrichment is disabled by default. Enable it under
  Settings → Metadata providers and supply the Mangarr URL. The Mangarr API key
  is environment-only (`PANELFORGE_MANGARR_API_KEY`), never stored in
  `settings.json` or returned by the API. On Unraid use the masked container
  variable so it survives recreation; never put credentials in the URL. See
  [metadata.md](metadata.md) and [calibre-cwa.md](calibre-cwa.md).
- Optional CWA KFX handoff is disabled by default. It uses a restricted
  `/exchange` mount and CWA's `CWA_INGEST_PROCESSOR_CMD` adapter; the Calibre
  metadata-reader plugin is an independent asset installed by the CWA
  administrator. PanelForge never accesses CWA configuration or databases.
  See [cwa-integration.md](cwa-integration.md).
- Open **Review → Edit panels**, inspect the flagged pages, and approve the page
  or whole book. Then **Save & re-export**; cached panels and manual corrections
  are reused without rerunning detection.
- `warn` publishes with warnings; `full-page` explicitly falls back unresolved
  pages to intentional full-page views.

## Health and logs

`GET /health` is public and returns application status plus the effective
`process.uid`/`process.gid`. Expected startup includes:

```
panelforge: running as UID 99 GID 100
worker process started pid=…
worker started
Application startup complete
Uvicorn running on http://0.0.0.0:8080
```

Logs must not contain passwords, hashes, session secrets or legacy tokens.

## Image tags and rollback

- `ghcr.io/jonasbm/panelforge:latest` follows the latest tested release intended
  for normal use. Development commits never advance it.
- Version-specific tags (for example `v0.1.0-rc.7`) are immutable deployment
  pins for reproducible installs and rollback.
- Commit tags (`sha-...`) are also published for traceability.
- Pin a version-specific tag in production; use `latest` only when you intend
  to follow upgrades.
- Roll back by changing the image tag to the previous tested release and
  recreating the container; restore the matching `/config` backup if the
  database changed.

## Upgrade, rollback, backup

- Upgrade by pinning a new image tag and recreating the container; keep
  `/config`, `/panelforge` and `/work` mounted.
- Existing outputs with an older exporter are shown as **re-export required**.
  A normal convert re-exports them from cached panels; no detection is rerun.
- Roll back by pinning the previous image tag. Restore a matching `/config`
  backup if the database schema changed.
- Back up `/config` and `/panelforge`; the source library is read-only.
  `panelforge backup <path> --config-dir /config` backs up SQLite state.

## Password reset

Use the local console with an interactive hidden prompt:

```bash
docker exec -it panelforge panelforge reset-password --config-dir /config
```

There is no email reset service. See [auth.md](auth.md).

## Support

- Issues: `https://github.com/JonasBM/panelforge/issues`
- Project: `https://github.com/JonasBM/panelforge`
- Beta status: not yet a final stable release; no guarantee of backwards
  compatibility for panel metadata or KFX output between pre-releases.

## Known limitations

- Physical validation exists for PDOC Guided View and library cover thumbnails
  on one Kindle Paperwhite Signature Edition 12th generation / firmware
  5.20.2.0.1; EBOK thumbnails failed in that test.
- Detection is imperfect and review-gated by default.
- Guided View preview in the editor is simulated geometry, not device rendering.
- No chapter aggregation, collection management or Kindle sync in this release.
- Vulkan/AMD performance remains environment-dependent; ONNX CPU is the
  baseline.
EOF