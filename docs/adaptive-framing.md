# Adaptive content-first Guided View framing

Status: implemented and locally evaluated 2026-12-03. **Not device-tested.**

## Policy

Adaptive framing is the recommended default. It treats the detected panel
rectangle as the base view and adds space only when the artwork demands it.

- No uniform page-fraction context margin.
- A balloon/caption wholly inside the panel leaves the viewport equal to the
  source.
- A balloon/caption that crosses a panel boundary expands only the crossed
  sides, by the balloon/text geometry plus 0.4% content padding. A balloon
  crossing two panels can expand both; overlapping viewports are allowed.
- Ownership suppression prevents a panel from expanding for dialogue that
  belongs to a neighbouring panel. It is applied only when one owner contains
  at least 55% of the glyph box and 50% of the balloon body, the text centre is
  inside that source, the owner's computed viewport contains the complete
  text/balloon, and the non-owner has under 12% of the glyph box and under 45%
  of the balloon body. Reading order breaks an ownership tie. Otherwise the
  generous expansion is retained.
- The window is the largest aspect-preserving rectangle that fits the page,
  with **zero** uniform margin. A full-width/wide panel reaches full display
  width; a tall panel reaches full height.
- Manual viewport overrides are never changed by re-framing.

The `legacy` policy reproduces the previous 1.2% viewport context and 3% window
margin. It remains available from `--framing legacy` and Settings for comparison
or rollback.

## Device aspect and effective magnification

The KFX window aspect must equal the viewport aspect; changing that relationship
would distort the page. The target device aspect therefore cannot determine the
crop without either distortion or padding. PanelForge reports two separate
measures instead of optimizing one opaque score:

- **viewport/source area ratio** — lower is tighter; `1.0` means no expansion.
- **source magnification** — `sqrt(source area / viewport area)`; a larger
  viewport has lower magnification.
- **screen fill** — fraction of a target-aspect display occupied by the
  aspect-preserving window, `min(r/s, s/r)`. This is bounded by the panel's
  aspect; it does not justify adding content. It is reported at the default
  target aspect `0.75` (Kindle Paperwhite portrait class).

A larger viewport is not treated as an improvement. Coverage of associated
dialogue/captions and source-tight use of the display are evaluated separately.

## Cached re-export

Framing is independent of detection. The worker uses the cached `source`
rectangles and cached model text boxes in `report.json`; it recomputes the
automatic viewport and `window`/`image` geometry without loading the detector
or running inference. Changing **Settings → Guided View framing** and then
pressing Convert (or Save & re-export in the editor) reuses cached detection.
**Settings → Apply framing to existing books** queues a confirmed bulk
re-export of all completed/needs-review books with cached metadata; redetection
is not forced and inference runs only if the detector cache is already stale. Manual overrides are skipped and remain exactly as saved.
The book page reports the framing policy recorded by the last export and warns
when it differs from the current setting.

The framing diagnostics are stored under `report["framing"]`, including the
policy, zero/legacy window margin, per-page viewport/area/screen-fill metrics,
text coverage, full-width counts and ownership suppression counts. Each text
row records its original/retained panels, owner panel and score, suppressed
panels, and whether a non-owner retained expansion because of clipped text.

## Evaluation

Use cached results and read-only source archives; do not copy copyrighted
pages into the repository:

```bash
python scripts/evaluate_framing.py ~/panelforge-test/results-editor-rc \
  --samples ~/panelforge-test/samples \
  --output ~/panelforge-test/results-framing
```

The script writes `summary.json`, `summary.md` and per-book
`framing-<policy>.json`.

For a full visual audit, `scripts/audit_framing_visual.py` applies both
policies to cached detection, exports adaptive and legacy KFX, records every
source/viewport/window/image rectangle and each expansion step, parses the
final KFX geometry back from the container, and writes per-page overlays. It
does not change the algorithm or run inference. On the five local chapters (584
panels, 815 meaningful text boxes):

| Policy | Mean area ratio | Magnification | Expanded | Text coverage | Screen fill | Full-width windows |
|---|---:|---:|---:|---:|---:|---:|
| adaptive | 1.070 | 0.964 | 334/584 | 815/815 | 0.542 | 500 |
| legacy | 1.163 | 0.912 | 584/584 | 814/815 | 0.554 | 0 |

The ownership pass suppresses 34 redundant text-panel expansions across 32
panels and 33 distinct text boxes. It leaves all 815 meaningful text boxes
covered, and the three audited crossing cases Daemons 0003.2 p12, HxH 0394 p16
and HxH 0398 p7 retain their full expansions. Daemons 0003.1 p3 panel 2 becomes
source-tight; p4 panel 2 retains only its own text 0; HxH 0394 p14 panel 5
retains only its own text 6. This is local regression/tuning evidence, not an
unseen benchmark or a physical Kindle result.

## CLI and service settings

```bash
panelforge convert input.cbz --detector multipass --framing adaptive --output out.kfx
panelforge convert input.cbz --detector multipass --framing legacy --output legacy.kfx
```

In the service, set `framing` in `/config/settings.json`, in the Settings WebUI,
or with `PANELFORGE_FRAMING=adaptive|legacy`. Existing `settings.json` files
without the key default to adaptive.

## Limitations

- A model text box that is not detected, or a caption with no detected text,
  cannot trigger content expansion. The CV-only `kumiko` detector does not
  supply text boxes, so its adaptive final framing is source-tight; select
  `legacy` if reproducing the older detector-level context/bridge is required.
- A boundary that is genuinely too tight through artwork (rather than dialogue)
  is not guessed from a blanket percentage; the visual editor remains the
  correction path.
- A very thin panel crossed by a large balloon can require a viewport more than
  4× its source area. Adaptive keeps that expansion instead of suppressing it,
  because suppressing it would exclude the crossing content; the evaluation
  reports both mean and per-page maximum ratios so this is visible rather than
  hidden in an average.
- The KFX structure itself is unchanged, but adaptive viewport/window uses need
  a new physical-Kindle Guided View test. Structural validation is not device
  evidence.
