# Metadata and cover export

Date: 2026-12-04. Local implementation only.

## Output files

Every successfully published KFX is accompanied by:

```text
/panelforge/Books/<library>/<book>.kfx
/panelforge/Books/<library>/<book>.opf
/panelforge/Books/<library>/<book>.cover.jpg|png|gif
```

The cover is the actual selected archive page (ComicInfo FrontCover,
`--cover-page`, or page 1), copied byte-for-byte for JPEG/PNG/GIF. Other source
formats get a deterministic PNG sidecar transcode; KFX page bytes are never
changed.

The metadata directory keeps `metadata.json`, exact `ComicInfo.xml` when
present, and audit copies under `sidecars/`. `manifest.json` version 2 records
OPF/cover paths and SHA-256 values; reconciliation restores missing sidecars
from the audit copy or marks the book for review without deleting the KFX.

## OPF contract

The OPF is a deterministic OPF 2.0 package with:

- stable source-derived UUID and `dc:identifier`;
- title, creators, language, publisher, description, date and subjects;
- Mangarr, AniList, MangaUpdates and source SHA-256 identifiers;
- `calibre:series` and `calibre:series_index`; numeric volume wins, otherwise
  numeric chapter; decimals are preserved and special/range entries omit a
  numeric index;
- exact `PANELFORGE-CHAPTER`/`PANELFORGE-VOLUME` identifiers and
  `panelforge:chapter`/`panelforge:volume` custom metadata for Calibre unable
  to represent special values;
- a cover manifest item and guide reference.

XML is constructed with ElementTree and re-parsed with defusedxml before
publication. No provider cover is downloaded.

## KFX invariants

The KFX exporter and Guided View structure are unchanged: PDOC content type,
stable source-checksum ASIN, `$214` thumbnail, panel region/zoom geometry and
original page resource bytes remain intact. Only the existing metadata fields
(title/author/publisher/language/description) may reflect merged values.

## Audit archive

The one-click audit ZIP now includes `metadata/metadata.json`,
`metadata/ComicInfo.xml` when present, OPF/cover sidecars from
`metadata/sidecars/` and the published output KFX. It never includes the source
CBZ.
