# 0003 — Three-rectangle panel geometry

- Status: accepted; viewport extension added 2026-12-02 (not yet device-tested)
- Date: 2026-12-01, revised 2026-12-02

## Context

A panel has a source region, a magnified viewport and the page-image crop.
Conflating them produces distorted zoom views or a view of the wrong region.
Manual and automatic panels both need a predictable contract.

## Decision

Store `source`, optional `viewport`, `window` and `image` separately.

- `source`: panel on the page, page fractions, top-left origin; tap region.
- `viewport`: optional visible region, a superset of `source`. Automatic
  detection expands by 1.2% of the page per side (clipped) so dialogue crossing
  the panel border stays visible; an interrupted vertical gutter expands it by
  up to 18% on that side. When absent, `viewport == source`. The model/hybrid
  path replaces the blanket expansion with content-aware balloon/caption
  union; see decision 0010.
- `window`: centred, largest rectangle with the **viewport** aspect that fits
  with a 3% margin per side; page fractions.
- `image`: the page image inside the window, window fractions; may extend
  outside 0..1. Computed from the viewport as `(-x/w, -y/h, 1/w, 1/h)`.

The validator requires `visible(image) == viewport`, `window.aspect ==
viewport.aspect` and `source ⊆ viewport` within 1.5e-3. A manually supplied
window/image that violates this is rejected, not silently corrected.

The 2026-12-02 viewport expansion changes the device-visible zoom region
relative to Phase 1. The Phase 1 fragment chain and formula are unchanged, but
this new use requires a physical device test.

## Consequences

- No distortion from anisotropic scaling.
- Re-exporting after changing the margin does not require re-detection; only
  the window changes, and the image formula is independent of the window.
- If a source image is rotated/cropped after detection, coordinates must be
  transformed; the exporter does not guess.
