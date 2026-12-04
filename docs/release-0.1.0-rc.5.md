# PanelForge v0.1.0-rc.5 — metadata release candidate

Project version: `0.1.0rc5`. Status: **published as a GitHub pre-release and
public GHCR image; not deployed to Unraid and not device-tested.**

| Field | Value |
|---|---|
| Repository | `https://github.com/JonasBM/panelforge` |
| GitHub release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.5` |
| Release tag | `v0.1.0-rc.5` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.5` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest; advanced after build-test passed) |
| Source commit | `9d0a847` |
| Published digest | `sha256:fd2b5bd5944661c2ed4b8ba427de38a3a73db6ace04ea1c32dafe2840065777c` |
| Previous recommended release | `v0.1.0-rc.4` |
| Commit SHA tag | `ghcr.io/jonasbm/panelforge:sha-9d0a847` |
| Container port | `8080` |
| Health endpoint | `GET /health` (public) |

## 1. Metadata preservation and export

- Extended ComicInfo parsing with bibliographic fields and retained the exact
  raw XML bytes and SHA-256.
- Replaced the scanner's chapter-only filename regex with a shared parser.
  `Fullmetal Alchemist - Vol. 06` becomes series `Fullmetal Alchemist`, volume
  `06`; a leading `Vol. 06` is never treated as a series or author.
- Preserved exact series/volume/chapter values separately from numeric sort
  values, including decimals, ranges and special entries.
- Merged metadata is stored in `book_metadata` and `metadata.json` with
  per-field provenance.
- Optional Mangarr access uses only its authenticated public `/api/v1` API.
  AniList and MangaUpdates enrichment fill missing bibliography and use a
  persistent series cache. Ambiguous matches are not applied automatically.
- Authors are never derived from a filename, folder, series title or AniList
  staff. MangaUpdates authors require a confirmed series match.

## 2. OPF, cover and manifest v2

Each successfully published KFX is accompanied by:

```text
<book>.opf
<book>.cover.jpg|png|gif
```

The cover is the actual selected source page, not a provider image. JPEG/PNG/
GIF bytes are copied exactly; other source formats get a deterministic PNG
sidecar. OPF includes DC metadata, creators, language, publisher, description,
date, subjects, source/provider identifiers, Calibre series/index, exact
`PANELFORGE-CHAPTER`/`PANELFORGE-VOLUME` values and cover manifest/guide
references.

Publication manifest v2 records OPF/cover/metadata hashes. Reconciliation
restores missing sidecars from the metadata audit copy or marks the book for
review without deleting the KFX. Audit ZIPs include metadata, raw ComicInfo
when present, sidecars, previews and the KFX; they never include the source CBZ.

## 3. Calibre and CWA boundary

Calibre ingestion remains an external operator handoff:

```text
calibredb add --empty
calibredb set_metadata BOOK_ID book.opf
calibredb add_format BOOK_ID book.kfx
```

No `ebook-convert` call, Calibre runtime or CWA database access is added to
PanelForge. An isolated Calibre 9.1.0 pilot package was prepared locally under
`~/panelforge-test/calibre-pilot/`; it is not committed and not included in the
Docker image.

**Real Calibre integration validation remains pending.** In particular, the
actual CWA Calibre 9.1.0 import/export run, OPF cover application and live
library-mutation model have not been executed. CWA ingest auto-converts and
does not accept OPF sidecars, so it is not the no-reconversion path. Do not
assume uncoordinated `calibredb` writes to a live CWA library are safe.

## 4. Compatibility

### Database

Migration v3 adds `book_metadata` and `series_links`; it is additive and does
not drop or alter existing RC4 tables. Verified against a real local RC4 v2
database: `schema_migrations` advanced 2 → 3, existing libraries/books/jobs/
settings and review state were preserved, and the new tables were empty until
the first metadata write.

### Detection caches and exporter

- Hybrid and multipass detector identities are unchanged from RC4:
  `panelforge-hybrid-v3-recovery` and
  `panelforge-multipass-v3-recovery`.
- Exporter identity remains `panelforge-kfx-v3-rc4`; Guided View geometry and
  the frozen KFX structure are unchanged.
- RC4 manifest v1 is still readable; metadata fields are optional. Cached
  detection remains reusable, and re-export does not rerun detection.
- Manual overrides remain checksum-bound and are re-applied after cached or
  fresh detection.

### Defaults

- Metadata enrichment remains optional and disabled by default
  (`PANELFORGE_METADATA_ENRICH=false`).
- Mangarr is disabled unless configured.
- Automatic conversion remains disabled by default: the service starts in
  discovery-only/manual automation mode with `review_policy=require`.
- AniList/MangaUpdates calls occur only when enrichment is enabled.

## 5. Unraid template changes

The generic template now includes:

| Variable | Default | Masked |
|---|---|---|
| `PANELFORGE_METADATA_ENRICH` | `false` | no |
| `PANELFORGE_MANGARR_URL` | empty | no |
| `PANELFORGE_MANGARR_API_KEY` | empty | yes |

The API key is environment-only from PanelForge's perspective: it is never
written to `settings.json`, the cache, database, logs, reports or API
responses. It is stored in the Unraid template so it survives container
recreation; protect Unraid configuration backups. A URL with embedded
credentials is rejected, and URL redaction removes userinfo and secret-looking
query values.

## 6. Exclusions and security

- Source archives remain read-only and byte-identical.
- No copyrighted manga, CBZ, pilot KFX, extracted pages, credentials or local
  test artifacts are tracked in the repository.
- `.dockerignore` excludes `artifacts`, `docs`, `scripts`, `tests`, `*.kfx`,
  `*.kpf`, `*.cbz` and `*.zip`; the image contains application sources, bundled
  model/licence artifacts and static assets only.
- No privileged mode, Docker socket, ROCm, CUDA or added capabilities.
- Calibre/CWA remains external; no runtime installation or private database
  access.

## 7. Verification

- Full suite: **173 tests passed**.
- `ruff check src tests scripts`: clean.
- RC4 v2 → v3 migration test: passed.
- RC4 v1 manifest/cache reuse test: passed.
- Local fake-`calibredb` handoff checks: passed; real Calibre/CWA validation
  remains pending.
- Docker build and publish: passed; `v0.1.0-rc.5`, `latest` and `sha-9d0a847` share the published digest above.
- Physical Kindle test: not performed in this milestone.

## 8. Known limitations

- Automatic KFX remains review-gated by default.
- Real Calibre 9.1.0 import/export, cover handling and CWA production
  integration are pending.
- CWA ingest is not a no-reconversion path.
- No chapter aggregation or automatic CWA ingest.
- Phase 2 automatic KFX has not been device-tested in this release.
- Full-page pages with internal comic panels remain full-page views.
