# 0013 — PDOC cover thumbnail and stable identifiers

- Status: implemented; physical Kindle result recorded
- Date: 2026-12-03

## Context

Physical testing on the Kindle Paperwhite Signature Edition 12th generation,
firmware 5.20.2.0.1, showed:

- EBOK thumbnail failed; EBOK Guided View passed.
- PDOC thumbnail passed; PDOC Guided View passed.

The pre-fix PDOC output had no `$214` thumbnail resource and stripped `$224`
from flat metadata while `$490` retained an ASIN/content_id.

## Decision

- Produce `cdeType=PDOC`.
- Retain ASIN/content_id consistently in both flat `$258` and title metadata.
- Derive a stable 32-character ASIN from the source SHA-256; do not use the
  temporary test identifiers.
- Generate a `$214` thumbnail resource from the selected cover page and let
  kfxlib refresh it from the preserved cover bytes.
- Keep `$424` and the original cover image reference.
- For sources without a dedicated cover, page 1 is used for the cover and
  thumbnail and remains in the normal reading sequence.
- Exporter identity: `panelforge-kfx-v3-rc4` (cover structure remains v2; the
  identity was advanced so RC4 framing outputs require a normal cached
  re-export). Existing outputs with another
  exporter version are exposed as `exporter_outdated` and shown as
  **re-export required**.
- Manual overrides/cached panel metadata remain valid; re-export uses the
  cached panels and does not rerun detection.

## Evidence

- Controlled files: `~/panelforge-test/cover-test/` (EBOK/PDOC), both 20 pages,
  112 panels, RTL, structural validation OK.
- PDOC candidate had `$214` thumbnail 351×512 and retained ASIN; physical test
  passed thumbnail and Guided View.
- Automated tests assert PDOC, `$224`, `$214`, thumbnail media, exporter version,
  stable ASIN across repeated exports, and source image preservation.

## Consequences

- Existing outputs need a normal re-export (no redetection) to gain the cover
  thumbnail.
- Cover-page bytes are unchanged; only the derived thumbnail resource is added.
