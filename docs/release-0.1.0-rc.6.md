# PanelForge v0.1.0-rc.6 — persistent CWA integration

Project version: `0.1.0rc6`. Status: **published as a GitHub pre-release and
public GHCR image; not deployed to the production Unraid/CWA instance and not
device-tested.**

| Field | Value |
|---|---|
| Repository | `https://github.com/JonasBM/panelforge` |
| GitHub release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.6` |
| Release tag | `v0.1.0-rc.6` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.6` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest; advanced after build-test passed) |
| Commit SHA tag | `ghcr.io/jonasbm/panelforge:sha-50b2fa5` |
| Source commit | `50b2fa5` |
| Published digest | `sha256:4ecfb4bb2e9f7dcb59963106065a922ecc73a0066497b72662ac54ab4b53ae79` |
| Previous recommended release | `v0.1.0-rc.5` |
| Container port | `8080` |
| Health endpoint | `GET /health` (public) |

## 1. Persistent PanelForge → CWA handoff

The optional integration is now implemented and disabled by default:

- PanelForge writes the published KFX atomically into CWA's normal ingest
  directory.
- The OPF, actual source cover and SHA-256 identity are kept in a shared
  sidecar store.
- A Calibre metadata-reader plugin reads the sidecar by KFX checksum before
  CWA's normal `calibredb add`. CWA sees correct title, authors, series,
  series index, identifiers and source cover before duplicate handling.
- A second Calibre plugin records a receipt with the CWA book id.
- SQLite migration v4 adds an idempotent `cwa_handoff` outbox
  (`pending`, `submitted`, `confirmed`, `failed`) with attempts and retries.
- No external `calibredb` writer, CWA database access or KFX rewrite is used.
- Ordinary non-PanelForge KFX imports keep Calibre's filename-derived metadata.

### Required CWA settings

In CWA's WebUI:

1. Add `KFX` to **Auto-Convert ignored formats**.
2. Set duplicate handling to `ignore`.
3. Do not add KFX to auto-ingest ignored formats.

KFX is imported as-is; CWA's metadata enforcement does not support KFX and does
not affect it.

### Plugin installation

The two plugin ZIPs are packaged in the PanelForge image and written through
the mounted CWA Calibre config by **Settings → CWA Calibre plugin → Install /
repair CWA plugin**. PanelForge merges the supported Calibre plugin registry
and preserves existing entries. No `calibre-customize`, pip install, shell
script or runtime package installation is used.

The required PanelForge path mappings and Unraid variables are documented in
[cwa-integration.md](cwa-integration.md).

## 2. Validation against real CWA/Calibre

Development integration used the upstream
`crocodilestick/calibre-web-automated:latest` image:

- CWA `v4.0.8`, image digest
  `sha256:5e00373854247750cc3e4479b492ae09293ff5e06ed10177f226634d97888679`;
- Calibre `9.1.0`;
- isolated `/config`, `/cwa-book-ingest` and `/calibre-library`.

Observed:

- KFX title `Fullmetal Alchemist - Vol. 06`, author `ARAKAWA Hiromu`, series
  `Fullmetal Alchemist`, index `6.0`, exact PANELFORGE/AniList/MangaUpdates
  identifiers.
- Source cover byte-identical to the generated cover
  (`c0586da31f20b15f21a8b35d85f5f37d0203ee3b95363b4c0428ba6d6743e6bf`).
- Library KFX byte-identical to the generated KFX
  (`f5397d01df4894666083c0ce2cf356140017e22b7fe104e81953a2840e3876b0`).
- Repeating publication produced one CWA record.
- A non-PanelForge KFX retained filename title/author and no PanelForge
  identifiers.
- Receipt plugin recorded a fresh import book id; the PanelForge outbox
  reconciliation marks it confirmed.

No fake `calibredb` or fake CWA runtime was used for these acceptance checks.
The local unit suite uses synthetic bytes for outbox/state coverage.

## 3. Metadata provenance fix

Absent ComicInfo no longer reports `metadata_source=comicinfo`. The merge now
uses the actual ComicInfo presence flag and has a regression test for a merge
with no ComicInfo.

## 4. Compatibility

- Migration v4 adds `cwa_handoff`; it is additive and does not alter RC5
  tables. Migrations v1→v4 are covered by tests, including an RC4 v2 database
  upgrade.
- Detection, framing and Guided View geometry are unchanged. Hybrid/multipass
  identities and the frozen KFX exporter are unchanged from RC5.
- Existing RC4/RC5 manifests remain readable and cached detection remains
  reusable.
- `opentelemetry-api` is pinned to `1.45.3` to keep FastAPI 0.165 telemetry
  disabled; the unpinned 1.46 release caused a health-endpoint 500 in a local
  preflight build.
- CWA integration is optional/disabled by default; normal ebook imports are
  unaffected.
- The manual `calibredb` fallback remains external and is not used by the
  service.

## 5. Optional EPUB investigation

A real fixed-layout EPUB generated from original pages with the same OPF
metadata is the smallest supported CWA email route; KFX remains in PanelForge
output for USB. No placeholder/empty books are created. If one CWA record must
hold both formats, a future step is to import the real EPUB, receive the CWA
book id, then use CWA's supported `.cwa.json` `add_format` action for KFX. This
is investigated but not implemented in RC6.

## 6. Tests

- **180 tests passed**
- `ruff check src tests scripts`: clean
- RC4 v2 → v4 and RC5-shaped state migration tests
- CWA outbox, plugin registry merge, sidecar/ingest, worker submission,
  receipt reconciliation and API confirmation tests
- Real upstream CWA/Calibre development test as described above
- Published image reports `panelforge 0.1.0rc6`, `opentelemetry-api 1.45.3` and
  both CWA plugin assets; version, `latest` and commit tags share the published
  digest

## 7. Remaining blockers

- Deploy the path mappings and run the explicit plugin install through the
  Unraid WebUI; not done in this milestone.
- Verify CWA's KFX-ignore and duplicate `ignore` settings in the production
  WebUI; PanelForge cannot read `cwa.db`.
- A KFX re-export with different bytes is not an automatic update while CWA
  duplicate handling is `ignore`; identical repeated publication is
  idempotent.
- Optional EPUB delivery is not implemented.
- No production CWA library write, bulk conversion or physical-Kindle test was
  performed.
