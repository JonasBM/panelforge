# PanelForge v0.1.0-rc.13 — virtual-volume publication fixes

Project version: `0.1.0rc13`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.13` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.13` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `621f16a` |
| Published digest | `sha256:f519f45c45307d6b1e142ed1e24753348460fc8e416b28db5a78083e8fda6d86` |

## 1. Virtual-volume metadata

- The virtual worker now uses the same `_resolve_metadata`/`resolve_metadata`
  pipeline as physical books, through a shared metadata-core helper. There is
  no second metadata system.
- Volume-level identity comes from the planner's canonical item: title, series,
  volume, edition and language are authoritative; chapter-level metadata cannot
  override them.
- Provider enrichment adds author, language, description, dates, genres and
  Mangarr/AniList/MangaUpdates identifiers when available.
- `BookMetadata`/OPF now carry edition metadata (`PANELFORGE-EDITION` and
  `panelforge:edition`) when supplied.
- The generated OPF contains title, creator, language, `calibre:series_index`,
  provider identifiers, `PANELFORGE-VOLUME`, `PANELFORGE-LOGICAL`, cover
  manifest reference and the actual source cover.

## 2. Virtual-volume cache

- The virtual book's own cached detection is validated against ordered source
  membership/composite SHA-256, page count/order and detector identity.
- Metadata and export-only framing changes do not invalidate it.
- Manual panel/viewport overrides continue to be applied from the virtual
  metadata directory.
- If the virtual cache is invalid, the reason is reported and the worker falls
  back to valid chapter caches, then detection only if necessary.
- Review policy changes do not rerun detection.

## 3. Publication status and CWA eligibility

- Review-blocked publications are recorded as `review_blocked`, with no output
  path/checksum; the worker no longer emits a misleading "published" event.
- Successful validation emits `detection_complete`; successful commit emits
  `published`; failures use the normal failed-job path.
- CWA handoff runs only for a committed, validated output. Handoff results are
  recorded as `cwa_handoff` or `cwa_handoff_failed` events; blocked publications
  never submit.
- The virtual and physical paths share one CWA handoff helper.

## 4. CWA adapter robustness

- `calibredb list` JSON parsing now decodes from the first array and tolerates
  surrounding Calibre status/upgrade lines, fixing the first-import failure on
  an empty library.

## 5. Verification

- **219 tests passed**
- ruff clean
- Actual built-container test with a two-chapter virtual volume, canonical
  volume 38, seeded provider metadata and the official CWA v4.0.8/Calibre 9.1.0
  image:
  - warning-policy first publish produced correct OPF metadata;
  - injected blocking review caused `needs_review`, empty output path/checksum,
    `review_blocked`, no exchange files and no CWA submission;
  - changing to `warn` re-exported without redetection and published;
  - CWA imported the virtual book with author `Yoshihiro Togashi`, language
    `en`, series `Hunter x Hunter`, index `38`, logical and provider
    identifiers, and a correct cover;
  - stored KFX bytes were identical;
  - a repeated handoff stayed confirmed with one CWA record;
  - the CWA adapter was installed as `abc`, with the metadata reader plugin.
- Final image built and exercised; release publication is recorded in the
  release entry after checks pass.
- Version and `latest` share digest
  `sha256:f519f45c45307d6b1e142ed1e24753348460fc8e416b28db5a78083e8fda6d86`
  after build-test passed.

## 6. CWA assets

The metadata reader is unchanged; the adapter includes the Calibre JSON parsing
fix.

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.0.py` | `4e765ac292dbccafd2d14c36ddc1a58462c1a6d9f5e9e8956fb7e2104eb56525` |

## 7. Not changed

Detection algorithms/panel heuristics, planner organization logic, CWA
architecture, Docker mappings/variables, authentication and source archives.
