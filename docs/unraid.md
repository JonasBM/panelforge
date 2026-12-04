# Unraid installation and configuration

## Status

The service image and Unraid template are implemented and locally tested; the
template has **not** been deployed to the production Unraid server by this
project. ChatGPT/user coordinate actual deployment and physical Kindle testing.
Phase 2 automatic KFX is structurally validated but not yet device-accepted.

The template uses the configured owner `JonasBM` (lower-case GHCR path) and the published beta image.
the image/template.

## Template

```text
ghcr.io/<owner>/panelforge:<version>
```

Install through the Unraid **WebUI** (Docker → Add Container, paste/import the
template, set paths and variables, Apply). Do not use host `docker`/`docker
compose` or local builds on Unraid.

Template defaults:

| Setting | Value |
|---|---|
| WebUI port | container `8080`, host configurable |
| `/config` | `/mnt/user/appdata/panelforge` RW |
| `/input/manga` | `/mnt/user/manga` RO |
| `/output` | `/mnt/user/panelforge/books` RW |
| `/metadata` | `/mnt/user/panelforge/metadata` RW |
| `/work` | `/mnt/user/appdata/panelforge/work` RW |
| PUID/PGID | `99`/`100` (verify against share permissions) |
| TZ | `America/Sao_Paulo` |
| Authentication | First-run `/setup` with token from `/config/setup-token`; Argon2id admin account. Legacy `PANELFORGE_AUTH_TOKEN` optional. |
| Detector | `PANELFORGE_DETECTOR=multipass` (recommended), `kumiko`, `model`, `hybrid` |
| Secure cookies | `PANELFORGE_SECURE_COOKIES=true` behind HTTPS |
| Review policy | `PANELFORGE_REVIEW_POLICY=require` (default), `warn`, or `full-page` |
| Guided View framing | `PANELFORGE_FRAMING=adaptive` (default, source-tight content-first) or `legacy` |
| Inference backend | `PANELFORGE_INFERENCE_BACKEND=onnx-cpu` (default), `ncnn-cpu`, `ncnn-vulkan`, `auto` |
| Software Vulkan | `PANELFORGE_ALLOW_SOFTWARE_VULKAN=false` by default |
| Metadata enrichment | `PANELFORGE_METADATA_ENRICH=false` by default; set true and configure Mangarr URL/API key |
| Mangarr API key | masked `PANELFORGE_MANGARR_API_KEY`; never stored by PanelForge, protect Unraid config backups |
| CWA handoff | `PANELFORGE_CWA_ENABLED=false`; requires optional path mappings |
| CWA paths | `PANELFORGE_CWA_INGEST_DIR`, `PANELFORGE_CWA_HANDOFF_DIR`, `PANELFORGE_CWA_CALIBRE_CONFIG_DIR`; CWA plugin path `PANELFORGE_CWA_PLUGIN_DIR` |
| CPU/memory | `--cpus=2 --memory=4g` (ExtraParams) |

The WebUI URL is `http://[IP]:[PORT:8080]/`. If 8080 is in use, choose another
host port and keep `PANELFORGE_PORT` at the container port (or change both).

No new Unraid shares are required. The output/metadata/work directories are
created by the deployment; appdata is cache-preferred and /mnt/user is
array-only. Do not assume cache-preferred data is physically on SSD; the
application uses ordinary filesystem operations and does not depend on storage
tiering.

## First run

1. Start the container and open the WebUI.
2. Check the library path and default direction (`rtl` for the manga library).
3. On first start, read `/config/setup-token` and complete `/setup` to create the administrator. No token is stored in the template.
4. Run a scan. Books appear as `discovered`; **no conversion occurs by
   default**.
5. Enable automation deliberately in Settings. `new` processes only files first
   seen after enabling; `auto` processes the existing library and requires the
   confirmation checkbox. The API requires `confirm_full_library=true`.
6. Monitor the queue and review pages. Generated KFX can be downloaded directly
   from the UI/API and transferred to the Kindle by USB/MTP.

## PUID/PGID and permissions

The entrypoint creates and chowns `/config`, `/output`, `/metadata` and `/work`
to PUID/PGID, then drops privileges. It never chowns `/input`; the source
library must be readable by PUID/PGID and is mounted read-only. If you start the
container with `--user`, the entrypoint leaves the unprivileged UID alone.

Do not let PanelForge change ownership or permissions of the source library.

## Optional AMD iGPU / model inference

PanelForge defaults to the CPU CV detector. A candidate specialist model is
bundled under `/models`; to exercise the optional NCNN Vulkan backend:

1. In the Unraid Docker WebUI, add a **Device** mapping for
   `/dev/dri/renderD128` to the container. Do not use privileged mode, ROCm,
   `/dev/kfd`, or a host software install.
2. Ensure PUID/PGID can access the render node (add the render group through
   the WebUI if needed; group IDs vary by host).
3. Set `PANELFORGE_DETECTOR=model` (or `hybrid`) and
   `PANELFORGE_INFERENCE_BACKEND=ncnn-vulkan` in the container variables, or
   use the container console to run:
   `panelforge inference-benchmark /input/manga --backends onnx-cpu,ncnn-vulkan --output /work/inference-benchmark`.
4. Open **System** and verify that the Radeon 610M is reported as a hardware
   Vulkan device and the selected backend is `ncnn-vulkan`. Lavapipe is
   classified as software and is not auto-selected.
5. Without a mapped/readable render node, the backend falls back to ONNX CPU.
   The default template leaves the device unmapped.

The optional model does not change the storage contract: model files are
inside the image and benchmark/report output goes under `/work`.

## Integrations

- **Mangarr:** PanelForge reads `/mnt/user/manga` read-only. Optional
  metadata matching uses Mangarr's authenticated public `/api/v1` API only;
  configure the URL in Settings and the API key as a masked environment
  variable (`PANELFORGE_MANGARR_API_KEY`) in the Unraid container WebUI. The
  key survives container recreation, is never stored by PanelForge, and must
  not contain credentials in the URL. Never access Mangarr's database.
- **Calibre-Web-Automated:** optional persistent KFX handoff is implemented
  through CWA's own ingest service and a Calibre metadata-reader plugin. It is
  disabled by default. In the Unraid WebUI add PanelForge path mappings for the
  CWA ingest folder, CWA `.config/calibre` and a CWA `panelforge-cwa` sidecar
  folder, then use **Settings → CWA Calibre plugin → Install / repair** and
  enable the integration. In CWA Settings add `KFX` to Auto-Convert ignored
  formats and set duplicate handling to `ignore`. PanelForge never writes the
  CWA library or database and does not run an external `calibredb` writer. See
  [cwa-integration.md](cwa-integration.md). The earlier manual
  `~/panelforge-test/calibre-pilot/` package remains a fallback test only.

  PanelForge path mappings for this integration (host examples):

  | Host | Container | Mode |
  |---|---|---|
  | CWA ingest folder | `/cwa-book-ingest` | RW |
  | `<CWA appdata>/.config/calibre` | `/cwa-calibre-config` | RW |
  | `<CWA appdata>/panelforge-cwa` | `/cwa-handoff` | RW |

  CWA already sees the handoff directory as `/config/panelforge-cwa` through
  its existing `/config` mount. Add `KFX` to CWA Auto-Convert ignored formats,
  set duplicate handling to `ignore`, then use PanelForge Settings to install
  the Calibre plugins and enable the handoff.
- **KCC:** independent; PanelForge does not use its temp directory or modify its
  outputs. The containers can coexist.
- Do not add `kcc-cloud` or `kckfxgen` as PanelForge dependencies.

## Resource guidance

Measured with two CPU cores and a non-root user (revised detector):

- 22-page Daemons 0003.1 detection: ~15.5 s, ~313 MiB peak RSS.
- 19-page HxH 0394 detection + KFX export + validation: ~9.2 s, ~313 MiB peak.
- The separate worker process keeps health/UI responsive during conversion.

The refinement step is intentionally slower than the first Phase 2 build; it is
still inside the 2-CPU/4-GiB envelope. Re-measure in the deployed container.

The proposed CPU affinity (`0,1,2,3,8,9,10,11`) is not set by the default
template because pinning can conflict with other containers. Set it in the
Unraid UI only after benchmarking. Keep concurrency at one worker unless the
runtime is redesigned. No GPU, privileged mode or Docker socket is needed.

## Backup and recovery

- Back up `/config` (especially `panelforge.db` and `settings.json`) with the
  Unraid appdata backup or `panelforge backup`.
- `/metadata` holds durable panels/manifests; `/output` holds books. Preserve
  both.
- If the database is lost, `panelforge reindex --config-dir /config`
  rebuilds the index from sources and manifests; it does not convert or delete.
- A missing source never deletes a generated book; it is marked for review.
- If the container is replaced, keep the mounts; migrations and interrupted-job
  recovery run on startup.

## Troubleshooting

| Symptom | Check |
|---|---|
| UI read-only / 403 | complete `/setup` or log in; read `/config/setup-token` on first run |
| No books | library mounted at `/input/manga`; file age > `min_file_age_seconds`; scan events |
| Book stays discovered | automation disabled/manual; use Convert |
| Vulkan requested, CPU used | render node not mapped/readable, or doctor fallback reason |
| Model missing | `/models` in image; check doctor/model metadata |
| Worker not alive | container logs, `/health`, restart |
| `source_missing`/`outdated` | source changed/removed; output preserved; review |
| Output missing | review page; restore from backup; reindex |
| Permission denied | PUID/PGID vs share permissions; `/input` read-only |
| Disk full | output/work space; last output preserved |
| WebUI not reachable | port mapping and firewall; `PANELFORGE_PORT` |
