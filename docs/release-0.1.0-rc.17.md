# PanelForge v0.1.0-rc.17 — Library layout and static cache fix

Project version: `0.1.0rc17`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.17` |
| Source commit | `c498b77` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.17` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Published digest | `sha256:311a0b94788c3f065beba1e01aac4cfa60f32da990afecf0b727c24c9ab7452a` |

This is a UI correction release. Detection, KFX/KDF structure, Guided View
geometry, planner behavior, metadata, automation and CWA functionality are
unchanged.

## Root cause

The RC16 image contained the current stylesheet: `/static/style.css` returned
HTTP 200 with the expected content and ETag. It was linked from every page at
the unchanged URL `/static/style.css` with no content version or explicit cache
policy. An existing browser or reverse-proxy cache could therefore reuse an
older release's CSS after upgrade. The production symptom was consistent with
missing/old CSS: the new cover markup rendered at natural image size, the skip
link and mobile navigation toggle were visible, and new summary/action classes
had no styling. Fresh acceptance browser contexts never exercised that stale
cache path.

## Fix

### Static asset versioning

- CSS, application JavaScript, editor JavaScript, icons and favicon URLs now
  carry a content-derived `?v=<hash>` query.
- The hash is computed from the packaged static files, so upgrading to a build
  with changed assets changes every referenced URL and bypasses stale cache
  entries.
- The app shell and auth shell both use the versioned URLs.

### Library simplification

- Removed series cover thumbnails from the series index.
- Removed the grid/list toggle.
- The series index is now a single compact, searchable, sortable table:
  Series, Organization preference, Publications, Ready, Blocked, Converted,
  Delivered.
- Series rows are clickable; the series name remains a normal accessible link.
- Covers remain in publication details only.
- No decorative series artwork or redundant layout controls.
- Mobile keeps the compact table with contained horizontal scrolling and
  collapsible filters.

## Verification

- Full suite: **253 tests passed**; ruff clean.
- Browser acceptance will be repeated against the built image for all changed
  pages and both desktop/mobile sizes.
- Static cache upgrade test: a persistent browser profile is warmed with the
  RC16 stylesheet at the old unversioned URL, then the RC17 page is loaded from
  the same origin; the page must request the new versioned URL and apply the
  current layout.
- Covers are verified with an actual published cover image, not only
  placeholders.
- Screenshots: `/tmp/pf-ux-shots-rc17/` (built image) and
  `/tmp/pf-ux-shots-rc17-published/` (published image).
- The published image also passed the full browser suite, actual-cover check
  and persistent-cache upgrade test.

## Assets

No CWA asset changes; the corrected RC16 adapter remains:

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.1.py` | `8862700b84356a62a1f5170a3ea48e1dc00822e4ca3b9c731425f5c0fdbf8f55` |
| `manifest.json` | `8ab5a12e0aab07792c4cda6a750fab6032f8e45d435bd861007f3f4608bc501c` |

## Deployment

Update only the PanelForge image. No new mappings, environment variables or CWA
asset changes. Existing databases, caches, overrides and publication outputs
are preserved.
