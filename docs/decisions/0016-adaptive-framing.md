# 0016 — Adaptive content-first Guided View framing

- Status: implemented; local evaluation only, not device-tested
- Date: 2026-12-03

## Context

The model/hybrid viewport began with a uniform 1.2% page-fraction context on
every side and the KFX window left a 3% margin on every side. Those blanket
values waste display width/height even when the detected panel boundary is
reliable. A larger viewport is not automatically better: it lowers the
linear magnification of the source panel and can include neighbouring art for
no narrative reason.

The requirements are source-tight framing when boundaries are reliable,
content-required expansion when dialogue/captions/artwork would otherwise be
cut, asymmetric expansion, maximum aspect-preserving use of the device screen,
overlapping viewports when content crosses a boundary, preservation of manual
overrides, and re-framing from cached detection without model inference.

## Decision

Framing is a pure post-detection step independent of the detector.

- **Base viewport.** In `adaptive` mode the viewport starts exactly at the
  detected `source`. No context margin is added.
- **Content association.** A text box is associated with every panel whose
  source it or its detected white balloon/caption materially overlaps
  (4% of the text/balloon). A crossing balloon is therefore assigned to both
  panels, and overlapping viewports are permitted.
- **Expansion.** An associated balloon/caption expands the viewport only if it
  is not already contained by the source. The expansion is the union with the
  balloon/text, padded 0.4% only on sides that actually cross the boundary.
  Text fully inside a panel adds nothing.
- **Ownership.** A multi-panel balloon is suppressed on a non-owner only when
  one owner contains at least 55% of the glyph box and 50% of the balloon body,
  the text centre is inside that source, the owner's computed viewport contains
  the complete text/balloon, and the non-owner has under 12% of the glyph box
  and under 45% of the balloon body. Reading order breaks a close ownership
  tie. No single owner, a second plausible owner, or a meaningful clipped glyph
  fragment retains the generous expansion. This is per text/panel pair, not a
  viewport-area cap.
- **Window.** Adaptive uses `fit_window(..., margin=0)`: the largest centred
  rectangle with the viewport aspect that fits the page. A wide/full-width
  panel therefore reaches full display width; a tall panel reaches full height.
  The legacy 3% per-side margin is selectable.
- **Device aspect and utilization.** The geometry must preserve the viewport
  aspect, so the device aspect cannot change the crop without either distortion
  or adding content. The framing diagnostics report the fraction of a
  0.75-aspect target screen the aspect-preserving window fills, plus viewport
  area ratio and source magnification. Screen fill is reported alongside
  coverage; it is not maximized by enlarging the viewport arbitrarily.
- **Cached re-export.** The worker rebuilds automatic viewports from cached
  `source` rectangles and cached report text boxes, then recomputes
  `window`/`image`. No detector or model inference is called. Switching
  adaptive/legacy can therefore be applied to an existing book with a normal
  Convert.
- **Manual overrides.** Panels with `provenance.manual_override` are skipped
  entirely: their explicit viewport is the operator's decision.
- **Legacy policy.** `legacy` applies the previous 1.2% context and 3% window
  margin, so old framing can be reproduced or compared.

The CLI defaults to `--framing adaptive`; the service setting defaults to
`adaptive`. `legacy` is explicit opt-in.

## Evidence

- Automated tests cover source-tight framing, no padding for contained text,
  asymmetric crossing expansion, full-width windows, manual-viewport
  preservation, legacy framing, cached report extraction and a service
  re-export with detection monkeypatched to fail.
- Local evaluation on cached `results-editor-rc` metadata for five chapters
  (584 panels, 815 meaningful text boxes; source CBZs read-only):

  | Policy | Mean viewport/source area | Magnification | Expanded panels | Text coverage | Target screen fill | Full-width windows |
  |---|---:|---:|---:|---:|---:|---:|
  | adaptive | 1.070 | 0.964 | 334/584 | 815/815 | 0.542 | 500 |
  | legacy | 1.163 | 0.912 | 584/584 | 814/815 | 0.554 | 0 |

  Ownership suppression removes 34 redundant text-panel expansions on 32
  panels. Daemons 0003.1 p3 panel 2 becomes source-tight; p4 panel 2 keeps only
  its own text 0; HxH 0394 p14 panel 5 keeps only its own text 6. The audited
  protected cases (Daemons 0003.2 p12, HxH 0394 p16, HxH 0398 p7) retain their
  full crossing expansions.

  Adaptive removes blanket context from most panels and covers the one text box
  legacy missed. Legacy's slightly higher screen fill is a consequence of its
  uniform border changing some viewport aspects, not evidence that the larger
  viewport is better; adaptive has the higher source magnification and exact
  coverage. This is local evaluation, not a held-out or device benchmark.

- No physical Kindle test was performed. The adaptive geometry is a new use of
  the frozen publisher-panel structure and requires a device test before it can
  be called device-accepted.
