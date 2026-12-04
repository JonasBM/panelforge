# 0003 — Three-rectangle panel geometry

- Status: accepted; viewport extension added 2026-12-02; adaptive framing added
  2026-12-03 (not yet device-tested)
- Date: 2026-12-01, revised 2026-12-02 and 2026-12-03

## Context

A panel has a source region, a magnified viewport and the page-image crop.
Conflating them produces distorted zoom views or a view of the wrong region.
Manual and automatic panels both need a predictable contract.

## Decision

Store `source`, optional `viewport`, `window` and `image` separately.

- `source`: panel on the page, page fractions, top-left origin; tap region.
- `viewport`: optional visible region, a superset of `source`. The default
  automatic framing is **adaptive**: it starts exactly at `source` and expands
  only on a side where an associated balloon/caption crosses the boundary. A
  text/caption wholly inside the panel adds no padding. The original uniform
  1.2% context margin remains selectable as the `legacy` policy for cached
  comparisons. The CV detector's own interrupted-gutter bridge evidence still
  exists in detection diagnostics, but the final framing pass is source/text
  based; `legacy` reconstructs the uniform context, not the historical 18%
  bridge. When absent, `viewport == source`. See decision 0016.
- `window`: centred, largest rectangle with the **viewport** aspect. Adaptive
  framing uses zero uniform margin, so a wide/full-width panel window reaches
  the display width. The legacy policy keeps the previous 3% per-side margin;
  page fractions.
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
- Re-exporting after changing the framing policy or margin does not require
  re-detection; the viewport is rebuilt from `source` plus cached text boxes,
  only the window/image changes, and the image formula is independent of the
  window. Manual viewport overrides are not modified.
- If a source image is rotated/cropped after detection, coordinates must be
  transformed; the exporter does not guess.
