# Fullmetal Alchemist Vol. 06 metadata pilot

Date: 2026-12-04. Local only; no release, deployment or device test.

## Inputs

- Source: local read-only `Fullmetal Alchemist - Vol. 06.cbz` (no ComicInfo).
- Cached RC4 detection: 190 pages, 908 panels, RTL,
  `panelforge-multipass-v3-recovery`.
- No detection was run.

## Result

Command:

```bash
python scripts/fma_metadata_pilot.py \
  --source "$FMA_CBZ" \
  --panels ~/panelforge-test/results-rc4-fma/panels.json \
  --output ~/panelforge-test/results-rc5-fma-metadata \
  --enrich --export-kfx
```

- Filename parse: series `Fullmetal Alchemist`, volume `06`, chapter empty,
  author empty from filename.
- Enrichment used AniList 30025 and MangaUpdates 19001585632:
  author `ARAKAWA Hiromu`, description/year/genres and identifiers filled.
- Cover: actual source member `Fullmetal Alchemist (v06) p000
  [Grunbeld].jpg`, source SHA-256
  `c0586da31f20b15f21a8b35d85f5f37d0203ee3b95363b4c0428ba6d6743e6bf`.
- KFX: structural validation OK, 190 pages, 908 panels, RTL; source SHA-256
  unchanged.
- Sidecars: `.opf`, `.cover.jpg`, `.metadata.json`; OPF parses and references
  the actual cover. No ComicInfo sidecar because the source has none.

The pilot output remains under
`~/panelforge-test/results-rc5-fma-metadata/` and is not committed.

## Calibre

`calibredb` is not installed in this local validation environment, so a real
Calibre import was not executed here. The command sequence was exercised with a
temporary fake `calibredb` executable (list/add/set_metadata/add_format); the
supported public-CLI path is:

```bash
calibredb add --empty --library-path "$LIBRARY"
calibredb set_metadata "$BOOK_ID" "$OPF" --library-path "$LIBRARY"
calibredb add_format "$BOOK_ID" "$KFX" --library-path "$LIBRARY"
```

A real Calibre 9.1.0 validation package is prepared at
`~/panelforge-test/calibre-pilot/`. It includes the pilot KFX/OPF/cover/
metadata, a checksum manifest, the idempotent importer, an isolated-library
validator, and synthetic Vol. 07 / Ch. 001.5 collision fixtures. The validator
checks import metadata, source cover, KFX byte equality, series-template
export, repeat imports, interrupted retries and provider-ID collision behavior.

The package has only been exercised locally against a fake Calibre CLI; the
real CWA container run is pending. See
[calibre-cwa.md](calibre-cwa.md) for the exact transfer/console commands and
the production-integration blockers. No Calibre/CWA runtime was installed or
deployed, and no production library was touched.
