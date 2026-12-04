# 0010 — Hybrid YOLO26 + conventional CV detection and content-aware viewports

- Status: implemented and locally evaluated; physical-Kindle acceptance pending
- Date: 2026-12-02

## Context

Independent review of the five YOLO26 KFX files found that the model was
substantially better than conventional CV but still missed narrow/inset
panels, occasionally split one panel, and used a blanket 18% viewport expansion
that did not reliably contain dialogue crossing a panel boundary. The KFX
exporter is frozen and the conventional `kumiko` detector remains the default.

## Decision

- Add `--detector hybrid`: YOLO26 ONNX CPU proposals are primary; conventional
  CV is used only for targeted additions, splits, merges and rejection.
- Do not replace the model set with a general model/CV union. Every change has
  a recorded decision and diagnostic.
- Reject balloon-only and cross-panel CV proposals. Resolve single-parent
  overlaps by splitting the parent at the candidate boundary, then de-overlap
  the final activation rectangles.
- Keep full coordinate precision; do not quantise boxes to a 1% page grid.
- Replace blanket viewport expansion for the model/hybrid path with a
  content-aware viewport: source + 1.2% context, unioned with the full white
  balloon/caption component around associated text boxes, plus 0.4% padding.
  Text crossing a gutter is associated with both panels. **Superseded for the
  default by decision 0016 (2026-12-03):** adaptive framing is source-tight and
  expands only crossed sides; the 1.2% form is now the explicit `legacy`
  policy.
- Preserve source page bytes: JPEG pass-through and lossless PNG resources in
  KFX.
- Retain standalone `model` (YOLO only) and `kumiko` (CV) detectors for
  comparison; do not silently change their semantics.

## Evidence

- Local execution on five chapters, 98 pages: hybrid 589 panels vs YOLO 570.
- Local annotated evaluation (6 held-out, 3 tuning pages): hybrid 47/47
  matched, 0 merged/split/missed, mean IoU 0.920; YOLO 44/47, 1 merged, 3
  missed, mean IoU 0.885.
- Required crossing balloon on Daemons 0003.1 p12: contained 0/1 (YOLO) →
  1/1 (hybrid); no viewport > 2×.
- All 98 source page byte strings are present unchanged in the KFX.
- 3.0% of hybrid coordinates fall on a 0.01 grid, all but one at page edges;
  YOLO was 97.2%.

## Consequences

- Hybrid output is **not device-tested**. Structural validation and local
  visual audits are not Kindle acceptance.
- The hybrid is more conservative than a union: it can still miss a panel that
  neither detector proposes.
- The annotation set is small and partly used for tuning; report it as local
  regression evidence, not a general accuracy claim.
- The model-only Vulkan parity figures measured before this change do not
  apply to the full-precision path; ONNX/NCNN CPU parity was re-measured and is
  exact to 2×10⁻⁶.
