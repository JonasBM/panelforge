# PanelForge v0.1.0-rc.16 — CWA shared identity validation

Project version: `0.1.0rc16`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.16` |
| Source commit | `169b461` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.16` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Published digest | `sha256:78e87c4cf24636d7f5564f292b255c70cab6d9a1a7be8da97c3cfce07c7c058d` |

This is a small corrective release for the CWA adapter shipped with RC15. It
does not change detection, KFX/KDF structure, Guided View geometry, UI scope or
Docker configuration.

## Root defect

The RC15 adapter (`1.0.0`) compared the post-import title exactly with the
original request title. CWA automatic metadata fetching may legitimately
enrich title and author after import, so a valid first import could be rejected
and require recovery. The existing-record path only checked KFX checksum, so it
did not enforce the same series, index and identifier rules as first import.

## Fix

Adapter version `1.0.1` introduces one shared imported-identity validator used
by both first-import and existing-record paths. It requires:

- exactly one unique `PANELFORGE-LOGICAL` record;
- matching KFX SHA-256;
- matching publication identity/source/logical/volume identifiers;
- all required immutable identifiers from the request/OPF;
- matching series and series index;
- a non-empty display title.

Title, authors, description, publisher and cover are treated as display
metadata and may be legitimately enriched by CWA. Pre-import request/OPF
integrity checks remain strict and unchanged: request paths/checksums, OPF
title/authors/series/index, and required identifiers must still match the
request before delegation.

## Verification

- Full suite: **252 tests passed**; ruff clean.
- Unit tests cover title/author enrichment acceptance, wrong series, wrong
  series index, missing immutable identifier, KFX checksum conflict and
  multiple logical records.
- Actual official CWA v4.0.8 / Calibre 9.1.0 first-import test with CWA
  automatic metadata fetching enabled and a deterministic Google provider:
  - first import was confirmed without recovery;
  - CWA changed the title to `Provider Enriched Title` and the author to
    `Enriched, Author`;
  - series and index remained correct;
  - source/logical/volume identifiers remained intact;
  - exactly one Calibre record was created.
- Actual existing-record negative tests:
  - wrong series blocked as uncertain;
  - wrong series index blocked as uncertain;
  - missing `panelforge-sha256` blocked as uncertain;
  - different KFX SHA-256 blocked as uncertain;
  - no confirmation was written for any blocked case.
- The published RC15 image/browser/UI checks are unaffected.

## Assets

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.1.py` | `8862700b84356a62a1f5170a3ea48e1dc00822e4ca3b9c731425f5c0fdbf8f55` |
| `manifest.json` | `8ab5a12e0aab07792c4cda6a750fab6032f8e45d435bd861007f3f4608bc501c` |

The metadata-reader plugin remains `1.0.0`. The adapter version is now `1.0.1`;
RC15 adapter readiness files with version `1.0.0` are rejected until the new
asset is installed and `--self-check` is run.

## Deployment

1. Back up `/config`.
2. Update the PanelForge image to `v0.1.0-rc.16` (same five mappings; no new
   environment variables).
3. On the CWA side, replace the adapter with
   `panelforge_cwa_adapter-1.0.1.py` and set:

   ```text
   CWA_INGEST_PROCESSOR_CMD=/config/panelforge-assets/panelforge_cwa_adapter-1.0.1.py
   ```

4. Run the readiness check as the CWA runtime user:

   ```bash
   HOME=/config /config/panelforge-assets/panelforge_cwa_adapter-1.0.1.py --self-check
   ```

5. Verify Settings → CWA integration reports adapter ready and version `1.0.1`.
6. No separate CWA metadata-reader update is required.

Existing published outputs, detection caches, manual corrections and CWA
records are preserved. Reconciliation and explicit uncertain recovery remain
available through `panelforge cwa-reconcile` and
`panelforge cwa-recover --book-id N --confirm`.

## Not changed

Detection, KFX/KDF structure, Guided View geometry, UI, Docker mappings,
authentication and source archives.
