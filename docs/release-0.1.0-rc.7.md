# PanelForge v0.1.0-rc.7 — automation and CWA review candidate

Project version: `0.1.0rc7`. Status: **published as a GitHub pre-release and
public GHCR image; not deployed to Unraid and automatic conversion remains
disabled by default.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.7` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.7` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `4db2f9d` |
| Published digest | `sha256:7df3c551ec9bd0e3ad3ca7217416f61106685c552bed00dc09204b930ac2e6fb` |

## 1. Storage consolidation

- New parent mount: `/panelforge`; defaults `Books/` and `Metadata/`.
- Removed separate `/output` and `/metadata` requirements.
- Existing RC6 settings that still expose `/output`/`/metadata` continue to use
  them; the loader switches only when those legacy paths are absent and the new
  parent exists.
- One optional `/exchange` mount replaces RC6's CWA config and handoff mounts.
  Total container mappings remain five.
- `docker/entrypoint.py`, Unraid template, Dockerfile, compose and documentation
  updated.

### Migration from RC6

1. Back up `/config` and the current output/metadata trees.
2. In the Unraid WebUI, replace the separate output/metadata mappings with one
   `/panelforge` mapping. If the old host directories are separate, move them
   into `<host parent>/Books` and `<host parent>/Metadata` on the same share
   (`mv` rather than a cross-share copy where possible).
3. Add the optional `/exchange` mapping pointing at the `panelforge` child of
   CWA's existing `/cwa-book-ingest` host mapping.
4. Start RC7. Old settings are honored while the old paths remain mounted; when
   only the consolidated parent is visible, the loader switches to
   `/panelforge/Books` and `/panelforge/Metadata` without changing relative
   output/metadata paths.
5. Reconfigure CWA assets; RC6 plugin-installer settings are ignored and CWA
   handoff is disabled on load until readiness passes.

No permanent duplicate copies are required when the old and new trees are on
the same share.

## 2. Logical identity and virtual volumes

- Stable logical identity derives from series, edition, language, publication
  type, volume/chapter and chapter kind.
- Migration v5 adds `logical_books`, `book_sources` and
  `source_suppressions`.
- Existing source-derived KFX identity is preserved; OPF adds
  `PANELFORGE-LOGICAL` without changing KFX/Guided View bytes.
- Volume-first planning, per-series chapter-first policy, overlap suppression,
  ambiguous/unknown handling, extras/specials, multiple volume candidates and
  incomplete virtual volumes are previewed without queueing.
- `GET /api/plan` and `/plan` are read-only; queueing requires selected logical
  ids and confirmation.
- Virtual-volume worker inputs are ordered archives; no intermediate CBZ is
  written. Valid chapter panel caches are reused and page indices/panel ids are
  offset; detection runs over concatenated pages only when a cache is missing.
- The preview and worker are covered by synthetic tests.

## 3. AVIF

- `.avif` is accepted when Pillow 13 reports AVIF support.
- Actual AVIF decoding, panel detection and KFX export are tested; AVIF pages
  normalize to RGB JPEG while JPEG/PNG pass-through behavior is unchanged.

## 4. CWA exchange

- RC6 plugin installer, CWA config mapping and receipt plugin are removed.
- PanelForge writes only `/exchange` (`.panelforge/` requests, sidecars,
  confirmations/errors; incoming KFX).
- CWA sees `/cwa-book-ingest/panelforge`; no CWA config/library/database access.
- One independent metadata-reader plugin ZIP and one administrator-owned
  `CWA_INGEST_PROCESSOR_CMD` adapter are built by
  `scripts/build_cwa_assets.py`. Current asset SHA-256:
  metadata reader `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43`;
  adapter `5e7088312765d8b2143c0dd5b9cddcb6ff68e7f6e9849755bb08712328be5897`.
  Both assets and `manifest.json` are attached to the GitHub release.
- Handoff copies are made by writing a `.part` file, flushing it, verifying the
  SHA-256 and renaming it atomically. No hardlink is used.
- The adapter delegates ordinary ebooks to the original CWA processor, validates
  managed requests, checks Calibre through read-only CLI operations, and writes
  durable confirmations/errors. It never writes the Calibre library.
- Adapter readiness is required before PanelForge handoff. The readiness file
  records adapter/plugin versions and `checked_at`; it is rejected when stale
  (default 24 h), missing, future-dated or version-mismatched. It is never
  treated as permanent proof of compatibility.
- Identity uses `PANELFORGE-LOGICAL` with source-derived `PANELFORGE` fallback.
- Changed KFX revisions, multiple identifier matches and unrelated title/author
  matches stop automatic import as uncertain.
- Uncertain imports are never resubmitted by PanelForge reconciliation, and the
  adapter refuses to delegate again while its attempt state is uncertain or in
  conflict. CWA may retry the file, but no second import occurs.
- CWA duplicate handling remains `new_record`; only Auto-Convert's KFX ignored
  setting is required.

### Acceptance evidence (official CWA v4.0.8 / Calibre 9.1.0)

Tested in isolated containers with the official image:
correct title/author/series/index/identifiers, byte-identical source cover,
byte-identical KFX stored and OPDS-downloaded, repeated publication one record,
lost confirmation recovered without duplicate, changed revision conflict,
missing reader plugin prevented filename-only import, ordinary EPUB delegated,
live inotify nested path, startup sweep, polling fallback, unrelated
title/author collision, concurrent submissions of the same logical book (both
confirmed the same CWA record, one library record), concurrent ordinary EPUB
and PanelForge ingestion (both imported), termination after successful library
import but before confirmation (record present, no confirmation; a new request
recovered the confirmation with no duplicate), metadata-reader failure during
actual ingestion after successful preflight (uncertain, no filename-only
metadata), multiple existing records with the same logical identifier using
real Calibre (uncertain, no import), ordinary PDF ingestion (delegated,
converted and recorded by CWA), and uncertain requests not delegated again by
either the adapter or PanelForge reconciliation. OPDS title search works; OPDS
logical-id search does not, so the adapter uses read-only `calibredb list`.

The adapter and plugin were installed as the CWA runtime user (`abc`, carrying
the configured PUID/PGID) with `HOME=/config`; the plugin persisted in
`/config/.config/calibre/plugins` across container recreation. PanelForge has no
access to CWA configuration or its library.

## 5. Verification

- **190 tests passed** (full pytest suite)
- ruff clean
- final local Docker image built; non-root doctor and manual-panel conversion
  passed with the consolidated `/panelforge/Books` path
- version and `latest` images share digest
  `sha256:7df3c551ec9bd0e3ad3ca7217416f61106685c552bed00dc09204b930ac2e6fb`
- real CWA/Calibre acceptance in isolated containers
- no production deployment, no bulk conversion, no CWA configuration change

## 6. Remaining limitations

- No CWA fork/custom image; assets are administrator-installed.
- OPDS cannot search the immutable logical identifier.
- Changed-content revisions are explicit conflicts.
- Mangarr completeness is unknown when its detail API cannot establish it.
- EPUB email delivery remains subsequent work.
- Physical-Kindle testing remains separate.
