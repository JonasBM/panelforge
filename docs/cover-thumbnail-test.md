# Kindle cover-thumbnail test — HxH 0391

Date: 2026-12-03. Controlled local files; no detection rerun. Physical test
result (Paperwhite Signature 12th gen, firmware 5.20.2.0.1): PDOC thumbnail
and Guided View passed; EBOK thumbnail failed, EBOK Guided View passed.

## Pre-fix metadata (diagnostic)

The previous production HxH0391 KFX was `cdeType=PDOC`. Its page-1 cover resource is
`e5` (784×1145, `resource/rsrc6`), referenced by flat `$258.$424` and title
metadata `cover_image`. The cover resource has **no `$214` thumbnail
resource**. The current exporter strips flat `$258.$224` ASIN; `$490` still
contains a generated ASIN/content_id. kfxlib only updates an existing `$214`
thumbnail; it does not create one.

## Test files

`~/panelforge-test/cover-test/`:

- `Hunter x Hunter 0391 - EBOK Test.kfx` — 20 pages / 112 panels / RTL
- `Hunter x Hunter 0391 - PDOC Test.kfx` — 20 pages / 112 panels / RTL
- `metadata-differences.json` — full parsed metadata
- `README.md` — reproduction and interpretation

Both files:

- keep page order, page bytes, cover reference and Guided View geometry;
- retain `$258.$224` ASIN and `$490` ASIN/content_id;
- add `$214` → thumbnail resource `eT1` (351×512 JPEG, 119,568 bytes).

Difference:

| Field | EBOK Test | PDOC Test |
|---|---|---|
| cdeType | EBOK | PDOC |
| Title | Hunter x Hunter 0391 - EBOK Test | Hunter x Hunter 0391 - PDOC Test |
| ASIN/content_id | B0PF0391EB | PF0391PDOCTEST00000000000000001 |
| book_id | t0topV6UhskxzNn4tim7jpk | rTJJinK2mpN45g8SK8ZFzOV |

Both passed `panelforge validate` structural validation. The physical test
selected the PDOC configuration.

## Production fix (after device confirmation)

The production exporter now:

- uses `cdeType=PDOC`;
- retains `$258.$224`/`$490` ASIN and content_id consistently;
- derives a stable 32-character ASIN from the source checksum (not the test
  identifiers);
- adds a `$214` thumbnail resource generated from the selected cover page;
- preserves `$424`, the cover page and every source image/page.

The cover-test exporter identity was `panelforge-kfx-v2-cover`; RC4 advances the current identity to `panelforge-kfx-v3-rc4`. Existing books with an
older exporter version are shown as **re-export required** in the UI/API.
