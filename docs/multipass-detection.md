# Multipass / conservative hybrid candidate

Date: 2026-12-02. Local evaluation only; **not device-tested**. This candidate
responds to the second independent audit. It keeps the frozen exporter and the
previous CV, YOLO26 and hybrid result directories intact.

## 1. Confirmed audit failures and fixes

| Page | Failure | Result in this candidate |
|---|---|---|
| Daemons 0003.2 p12 | lower framed blank regions and crossing dialogue omitted | three framed lower panels restored; balloon fully contained in viewport 4 |
| HxH 0391 p11 | false thin model region | unsupported thin region removed |
| HxH 0391 p20 | end-of-chapter banner before final dialogue | banner excluded; final left pane is last |
| HxH 0398 p10 | two adjacent dialogue panels merged | row split at both light boundaries into three panels |
| HxH 0398 p11 | false division of continuous artwork | unsupported full-width stacked division merged |
| HxH 0398 p18 | hybrid CV false divisions in a better YOLO region | split rejected; returns to six YOLO regions |

The six descriptors in the task text were the available audit findings. The
provided `hybrid-audit.zip` contains the previous hybrid outputs and reports but
**no FINDINGS.md or annotated page images**, so no additional page-level claims
were available from it.

## 2. Conservative refinement

A CV proposal may change a model region only with **independent boundary
evidence**:

- a light gutter spanning the proposed shared edge (white fraction ≥ 0.75 in a
  ±0.02 page band), or
- in the addition path, a matching gutter/paired frame relationship that leaves
  a plausible remainder.

The previous text-only rule is gone. Text inside a proposal is not evidence of
a panel boundary; a genuine framed dialogue panel is accepted on its frame, not
rejected because a balloon fills most of it. Internal art lines and hatching do
not pass the light-gutter test.

Additional post-passes:

- **Preserve framed blank strips.** A thin full-width (or full-height) strip
  with at least one strong long border (edge support ≥ 0.60) is an intentional
  narrative panel even when ink density is low. Ordinary slivers are removed.
- **Drop non-panels.** Thin unsupported regions and page-edge banners are
  removed. This removes the HxH 0391 p11 thin region and p20 banner.
- **Merge unsupported divisions.** Two full-width stacked regions with no light
  boundary between them are merged unless that would create an implausible
  region. This removes the HxH 0398 p11 false division.
- **No overlapping activations.** Parent overlaps are resolved by splitting at
  the candidate boundary; a final midpoint de-overlap removes residual
  numerical overlap.

Every decision is in `diagnostics.json`: `split_contained_cv`, `add_cv`,
`add_low_confidence`, `merge_false_split`, `merge_unsupported_division`,
`remove_unsupported_thin`, `remove_sliver`, and every `reject_cv_*` /
`reject_low_confidence_*` rejection, with the proposal, parent, boundary and
reason.

## 3. Dialogue coverage

`MultipassDetector` builds an independent dialogue report from the model text
boxes:

- the full white balloon/caption component around each text box;
- whether the balloon is fully inside a source panel and inside at least one
  actual Guided View viewport;
- whether it crosses a panel boundary but is still covered by a viewport;
- `small_or_sfx` for tiny text-like detections;
- `banner_or_title` for a thin page-edge strip that is not inside a panel.

A page with meaningful `uncovered` or `crossing_uncovered` dialogue is marked
`uncovered_dialogue`. No framed panel is rejected because a balloon occupies
most of its area.

On the five chapters, after the geometry fixes, dialogue coverage reports
**0 uncovered meaningful text boxes** on all 98 pages. The p12 balloon is
contained in a lower-panel viewport. The validator is not a replacement for a
human check of every balloon, but it makes the specific failure measurable.

Redundant viewport expansion is suppressed: when one balloon is contained by
several thin stacked panels, only the panel with the largest source area keeps
the expansion; the others return to their normal context margin. On p12 this
reduced the lower strips from 3.31×/4.61× to 3.31×/1.53×. The remaining 3.31×
viewport is the single expansion required to show the balloon crossing the
three blank panels; no second panel repeats it.

## 4. Multi-pass model experiment

The model has a **fixed 640×640 input** (`[1,3,640,640]`). Higher native input
sizes are rejected by ONNX Runtime, so no unsupported 800/960/1280 inference
was attempted. Localized inference uses the same weights:

- crop a region, upscale it into 640×640, run, map boxes back to page
  coordinates;
- 2×2 tiles with 10% overlap; targeted crop around uncovered dialogue;
- no blind union.

Local benchmark, 98 pages, ONNX CPU:

| Measure | Whole page | 2×2 localized |
|---|---:|---:|
| Panels/candidates | 584 | 1,174 unique |
| Duplicates within localized pass | — | 237 |
| Novel vs whole page | — | 443 |
| Seconds (benchmark process) | — | ~12.7 |

On the annotated pages, localized union recovered one HxH 0391 p8 panel but
introduced many false novel candidates on every page (for example 11 novel / 11
false on HxH 0394 p4, and 8 novel / 8 false on HxH 0398 p18). It therefore is
not merged into the panel set. The full per-page report is
`results-multipass/benchmarks/multipass/multipass-benchmark.md`.

The targeted second pass is implemented for any page that still has uncovered
dialogue. It records the crop, raw proposals and any proposal containing a
balloon; proposals are diagnostic unless a conservative geometry rule accepts
them. On this set it did not need to add a panel because the restored lower
framed panels already covered the dialogue.

## 5. Evaluation

The annotation set was expanded from 9 to 15 pages (82 expected panels) with the
six audit failures. False positives, precision, recall and F1 are now reported
explicitly.

| Result set | Matched | FP | Merge | Split | Miss | Recall | Precision | F1 | IoU |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Previous hybrid | 76/82 | 6 | 1 | 2 | 6 | 0.927 | 0.927 | 0.927 | 0.940 |
| Multipass | 82/82 | 0 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.954 |

**Do not read this as 100% general accuracy.** The six new pages are the pages
that were corrected; their annotations were derived from the same visual review.
The previously held-out six pages score 33/33 with 0 FP, but those pages were
used in the earlier iteration too. No genuinely unseen sample was available in
this iteration. The table is regression coverage, not a held-out benchmark.

Viewport evaluation on the two annotated pages with required crossing content:

- required content contained: 2/2;
- annotated-page mean area ratio: 1.238;
- one viewport over 2× (the p12 thin-panel/balloon case above);
- all 590 panels, mean area ratio 1.215, max 3.306, 3 panels over 2×.

These archived numbers use the legacy uniform-context viewport. The adaptive
default introduced on 2026-12-03 re-frames the same cached report to a mean
viewport/source area ratio of 1.098 with all 815 meaningful text boxes covered;
see [adaptive-framing.md](adaptive-framing.md).

## 6. Outputs and resource use

`~/panelforge-test/results-multipass/` — 98 pages, **590 panels**, all five KFX
structurally valid and RTL.

| Book | Pages | Panels | Detection s | ms/page |
|---|---:|---:|---:|---:|
| Daemons 0003.1 | 22 | 103 | 7.00 | 318 |
| Daemons 0003.2 | 19 | 96 | 5.51 | 290 |
| HxH 0391 | 20 | 110 | 3.45 | 173 |
| HxH 0394 | 19 | 154 | 4.52 | 238 |
| HxH 0398 | 18 | 127 | 4.37 | 243 |
| **Total** | **98** | **590** | **24.85** | **254** |

Generation process peak RSS: **399 MiB**. Model-only ONNX CPU benchmark:
**154.1 ms/page**, 335.1 MiB peak, 579 model decode panels; NCNN CPU is
156.4 ms/page with exact counts/order and max coordinate delta 2×10⁻⁶. These are local x86
numbers, not the AMD Radeon 610M.

Precision and image preservation:

- 3.1% of multipass coordinates fall on a 0.01 grid; all but four are page
  edges. YOLO26 was 97.2%.
- all 98 source page byte strings are present unchanged in the KFX; HxH 0398
  p12 remains lossless PNG.

## 7. Limitations

- **No physical Kindle test.** Guided View acceptance is still established only
  for the two Phase 1 PoC files.
- The expanded annotation set is tuning/regression data, not an unseen holdout.
- The conservative geometry can still miss a panel that has neither a light
  gutter nor a framed blank strip.
- The 3.31× viewport on Daemons 0003.2 p12 is required to show the balloon over
  three blank strips; it is not duplicated on the neighboring strips.
- The next product priority is the manual panel correction interface, so an
  operator can fix the remaining ambiguous layouts without rerunning detection.

## 8. Regression protection (2026-12-03)

The independent audit of the multipass KFX found nine further pages where the
conservative refinement had changed previously better detections. The causes
and general fixes:

- Balloon-only split candidates (Daemons p7/p14/p16, HxH0398 p1): a
  `split_contained_cv` candidate must pass balloon-coverage, minimum-size and
  low-ink checks, not merely a light boundary.
- Large continuous-art splits (Daemons p9/p16/p22, HxH0394 p15): a targeted
  split cannot recarve a large half-page region. Candidate area, min/max side
  and text support are bounded before the split is accepted.
- Merged distinct regions (HxH0391 p2/p17): low-confidence model proposals are
  again allowed to split their parent using the model's own geometry; the
  stricter CV boundary gate remains for CV additions.
- Removed narrow dialogue (HxH0398 p1): a thin mid-page region with detected
  text is retained as a narrative panel; only unsupported thin regions and
  page-edge banners are removed.

Regression result on the expanded 24-page local annotation set (129 expected
panels): **129/129 matched, 0 false positives, 0 merged/split/missed, mean IoU
0.972**. This is a tuning/regression set, not an unseen benchmark. Final local
outputs are in `~/panelforge-test/results-editor-rc/` (584 panels over 98
pages); no physical Kindle test was performed.
