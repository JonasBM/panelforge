# Physical Kindle validation (user-reported)

- Date: 2026-12-01
- Device: Kindle Paperwhite Signature Edition, 12th generation (2024)
- Firmware: 5.20.2.0.1, original non-jailbroken firmware
- Transfer: direct USB/MTP to the `documents` directory
- Reported by: the user, via the project coordinator (ChatGPT)
- Evidence in this repository: the reported result; no device log, screenshot
  or serial dump was supplied.

## Result

**Both Phase 1 proof-of-concept files passed the physical acceptance tests:**

- `artifacts/poc/PoC-Western.kfx` (LTR)
- `artifacts/poc/PoC-Manga.kfx` (RTL)

The user reports that the following were validated:

- native custom Guided View, using the publisher-defined regions;
- actual panel boundaries (not quadrants or half-page virtual panels);
- panel-by-panel navigation in the numbered order;
- left-to-right and right-to-left reading order;
- full-page reading on pages without panels;
- double-page spread display.

Phase 1 is accepted on that basis.

## What this establishes

- The exact KFX structures and metadata that passed **are device-compatible**
  for those two books on this firmware. This includes:
  - `yj_publisher_panels` in `book_metadata` and `content_features`;
  - `CanonicalFormat` 2.0;
  - region → `zoom_target` → window → image fragments;
  - the page templates without `virtual_panel`;
  - LTR/RTL `document_data` direction;
  - the 2528×1680 landscape spread page.
- The exporter is now a validated implementation and is frozen for regression
  purposes. See [decisions/0002-kfx-export-path.md](decisions/0002-kfx-export-path.md).

## Revised automatic KFX — reported device feedback (2026-12-02)

A second physical test of automatic Phase 2 KFX was performed by the user and
reported via the coordinator. Native Guided View activated and some panels were
correct, but automatic segmentation merged panels (HxH 0394 pages 4/5,
Daemons 0003.1 page 3); review classification did not flag them, and library
covers were reported missing. Page 6's bottom-right vertical panel was a
positive result.

Those files are therefore **not accepted**. The detector, review policy and
cover metadata have been revised (see `detection-quality.md`). The revised KFX
is at `~/panelforge-test/results-phase2b/` with instructions in
`~/panelforge-test/results-phase2b/KINDLE_TEST.md`. It has **not** been on a
device yet.

The revised exporter keeps the Phase 1 fragment chain and panel formula, but
now uses an expanded zoom viewport (CV: source + 1.2% page context per side, expanded up to 18% across an interrupted vertical gutter; model/hybrid: content-aware balloon union) and
retains the `$424` cover reference. Those changes require a new physical test;
they are not covered by the Phase 1 result.

## What this does not establish

- That automatically detected panels (including the revised 2026-12-02 build)
  produce the same device experience. Their KFX is structurally validated but
  has not been accepted on a Kindle.
- That the optional specialist model (ONNX/NCNN CPU or Vulkan) produces a
  device-accepted Guided View book. It has only been compared locally against
  the annotated pages; no model KFX has been on the target Kindle.
- That library covers/thumbnails are correct for sideloaded KFX. The cover
  metadata reference is retained and tested structurally, but a `$214`
  thumbnail resource is not authored; this must be checked on the device.
- Behaviour on other Kindle models or firmware versions.
- That Calibre-Web-Automated or another transfer path preserves the metadata.
  The validated path is direct USB/MTP.
- Anything about DRM or commercial ebooks; only unencrypted PDOC KFX is
  produced and tested.

## Preservation rule

Do not change the KFX exporter's structural choices (`CanonicalFormat` 2.0,
publisher-panel flags, fragment chain, page templates without `virtual_panel`,
window/image geometry) without a demonstrated requirement and a new physical
device test. The regression test `tests/integration/test_poc_fixtures.py`
asserts the accepted structural contract. Bokai remains an independent
cross-check, not a runtime dependency.
