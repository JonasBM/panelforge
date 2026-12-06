# PanelForge v0.1.0-rc.18 — CWA catalog index correction

Project version: `0.1.0rc18`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.18` |
| Source commit | `96dad3b` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.18` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Published digest | `sha256:7b2ff9e00c972d48cdb0d843f7efde96cdc3881177d0511986ad3c42e3b48136` |

This is a minimal CWA adapter correction. Detection, KFX/KDF structure, Guided
View geometry, planner behavior, metadata generation, automation and the WebUI
are unchanged.

## Production finding

The uncertain Hunter x Hunter Volume 9 record had:

- PanelForge/OPF volume `09` and authoritative index `9`;
- Calibre `series_index: 3.0`;
- a ComicVine identifier not emitted by PanelForge;
- title/author values characteristic of CWA automatic metadata enrichment.

The reproduced CWA ingestion log shows the original ingest processor applying
automatic provider metadata before returning to the adapter. The provider
supplied the wrong series index, so the adapter's correct strict validation
rejected the confirmation. The incorrect index originated in CWA metadata
enrichment, not in the PanelForge request or OPF.

## Adapter fix (1.0.2)

- One immutable-identity validation is used by first import and existing-record
  reconciliation: unique logical ID, exact KFX SHA-256, required source/volume
  identifiers and non-empty display title.
- After that validation, if only authoritative series/series index differ from
  the request, the adapter corrects those fields with the supported
  `calibredb set_metadata` CLI.
- It never directly accesses the Calibre database, never replaces the format,
  never reimports, and leaves title, authors, description, publisher, tags,
  cover and unrelated provider identifiers untouched.
- It re-reads the record and strictly validates logical identity, identifiers,
  KFX checksum, series and index before writing confirmation.
- Missing/ambiguous identity, duplicate logical records and checksum conflicts
  are never repaired; they remain uncertain/blocked.
- The correction runs inside the adapter's serialized exchange invocation and
  retries `calibredb` only on a transient database lock.

## Verification

- Full suite: **256 tests passed**; ruff clean.
- Actual CWA v4.0.8 / Calibre 9.1.0 with automatic metadata fetching and a
  deterministic provider returning the wrong index `3.0`:
  - first HxH v9 import was corrected to index `9.0` and confirmed without
    recovery;
  - CWA-enriched title/author and ComicVine identifier were preserved;
  - source/logical/volume identifiers were preserved;
  - exactly one record was created.
- Existing uncertain recovery:
  - record ID stayed unchanged across recovery;
  - repeated recovery with the index deliberately corrupted again preserved the
    same record ID and corrected the index;
  - no duplicate record was created.
- Ordinary EPUB ingestion through the adapter succeeded.
- Unit tests cover correction safety, refusal to clear unowned enriched
  fields, missing identifiers, checksum conflicts and duplicate logical records.

## Assets

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.2.py` | `7cc86bc9d3e33976e05afeb98d3e94887c9e8f00b9187a4fff69a4d876cf9661` |
| `manifest.json` | `68a932a3bb7e07ff2c31c6194180f025ff29ca8e1b4347a417eee8aa9039324a` |

## Deployment and Volume 9 recovery

1. Back up `/config`.
2. Update the PanelForge image to `v0.1.0-rc.18` (same five mappings and
   environment variables).
3. Replace the CWA adapter with `panelforge_cwa_adapter-1.0.2.py`, set:

   ```text
   CWA_INGEST_PROCESSOR_CMD=/config/panelforge-assets/panelforge_cwa_adapter-1.0.2.py
   ```

4. Run:

   ```bash
   HOME=/config /config/panelforge-assets/panelforge_cwa_adapter-1.0.2.py --self-check
   ```

5. After the adapter is ready, recover the existing uncertain Volume 9:

   ```bash
   panelforge cwa-recover --book-id 1380 --confirm
   panelforge cwa-reconcile --config-dir /config
   ```

   The adapter verifies logical ID, immutable identifiers and KFX checksum,
   corrects only series/index, preserves CWA record ID 16 and its enriched
   metadata, then confirms it.

No global CWA settings changes, direct database access, manual metadata editing,
reconversion or reimport are required.
