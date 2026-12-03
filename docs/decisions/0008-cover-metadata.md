# 0008 — Cover selection and PDOC metadata

- Status: implemented and structurally tested; device verification pending
- Date: 2026-12-02

## Context

Physical testing reported missing library covers for automatically generated
KFX. The exporter previously removed `$424` from the flat metadata (`$258`)
along with the PDOC ASIN. `$424` is the cover-image reference; removing it
breaks the cover association. The source CBZs have no dedicated cover art, and
the first page is the only sensible fallback.

## Decision

- Keep `$258.$424`; remove only `$224` (ASIN) for PDOC.
- Read ComicInfo `<Pages><Page Image="N" Type="FrontCover"/></Pages>` (0-based
  image index) as the cover.
- Fall back to source page 1; `panelforge convert/export --cover-page N`
  overrides with a 1-based source page.
- Never reorder or remove pages for the cover: `cover_image` points at the
  selected page resource while page 1 remains the first reading page.
- Do not author a new `$214` thumbnail resource post-decode. kfxlib can update
  an existing thumbnail, but creating a local resource after decoding broke
  the serialized symbol/entity map in local testing. The library thumbnail
  must be verified on the device; metadata alone is not proof.

## Consequences

- The cover reference is present in both title metadata and flat metadata.
- Existing books need re-export to gain `$424`; this is part of the next
  revision, not an automatic migration.
- Device acceptance must check library thumbnails separately from Guided View.
