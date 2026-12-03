# Installing PanelForge (beta)

PanelForge is distributed as one Linux AMD64 container. The beta release is
`v0.1.0-rc.1`; do not treat it as a final stable release. Source libraries are
always mounted read-only.

## Unraid

Community Applications submission has **not** been made; PanelForge will not
appear in Apps yet. Install the generic template manually through the Unraid
WebUI (Docker → Add Container → template URL) or use the Docker command below.

1. Use `https://raw.githubusercontent.com/JonasBM/panelforge/main/unraid/panelforge.xml`
   as the beta template.
2. Set `PANELFORGE_AUTH_TOKEN` to a long random value.
3. Map:
   - `/config` → persistent appdata
   - `/input/manga` → your source library (read-only)
   - `/output` → persistent KFX destination
   - `/metadata` → persistent panel/preview/override data
   - `/work` → persistent or cache-backed scratch space
4. Keep PUID=99, PGID=100 unless your share permissions require otherwise.
5. Do not enable privileged mode. Vulkan is optional and off by default; map
   `/dev/dri/renderD128` only if you deliberately want NCNN Vulkan.
6. On first start, only discovery runs. Open the WebUI, review settings, then
   convert books manually or enable an automation policy.

The generic template is `unraid/panelforge.xml`; the repository profile is
`ca_profile.xml`; the icon placeholder is `unraid/panelforge-icon.png`.
No personal library paths are included in the public template.

## Docker

```bash
docker run -d --name panelforge \
  --restart unless-stopped --cpus=2 --memory=4g \
  -p 8080:8080 \
  -e PANELFORGE_AUTH_TOKEN='<long-random-token>' \
  -e PANELFORGE_DETECTOR=multipass \
  -e PANELFORGE_REVIEW_POLICY=require \
  -v /path/to/config:/config \
  -v /path/to/library:/input/manga:ro \
  -v /path/to/output:/output \
  -v /path/to/metadata:/metadata \
  -v /path/to/work:/work \
  ghcr.io/jonasbm/panelforge:v0.1.0-rc.1
```

The container runs as PUID/PGID 99/100 by default when started as root; when
started with `--user`, those values are left alone. Mounts must be writable by
that identity. The source mount is read-only.

Open `http://<host>:8080/`, authenticate with any username and the token as the
password. Without a token the UI is read-only.

## Reverse proxy

Terminate TLS at a private reverse proxy and preserve the public `Host` header.
Set `PANELFORGE_FORWARDED_ALLOW_IPS` to the proxy address/subnet if it is not
localhost. Do not expose the container directly to the public internet.

## First run and review policy

- Default detector: Multipass.
- Default inference: ONNX CPU.
- Default automation: manual; discovery does not convert books.
- Default review policy: `require`; a book with unresolved pages gets metadata,
  previews and diagnostics, but no KFX until pages are approved.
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

Logs must not contain the auth token.

## Upgrade, rollback, backup

- Upgrade by pinning a new image tag and recreating the container; keep
  `/config`, `/output`, `/metadata` and `/work` mounted.
- Existing outputs with an older exporter are shown as **re-export required**.
  A normal convert re-exports them from cached panels; no detection is rerun.
- Roll back by pinning the previous image tag. Restore a matching `/config`
  backup if the database schema changed.
- Back up `/config`, `/metadata` and `/output`; the source library is read-only.
  `panelforge backup <path> --config-dir /config` backs up SQLite state.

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