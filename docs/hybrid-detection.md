# Hybrid YOLO26 + conventional CV detection

Date: 2026-12-02. Local evaluation only; **not device-tested**. This iteration
does not change the frozen exporter structure, the CPU baseline, or the
conventional `kumiko` default.

## 1. Why a hybrid

The five YOLO26 KFX files were decoded and reviewed page by page. YOLO26 was
substantially better than conventional CV, but it missed narrow/inset panels,
occasionally split one panel, and its viewport expansion was a blanket 18%.
The hybrid keeps YOLO26 as the primary proposal source and uses conventional CV
only for targeted corrections. It never replaces the model set with a general
union of model and CV boxes.

Evidence labels used below:

- **local execution** — this repository, five local chapters, ONNX CPU.
- **automated test** — `pytest` and the evaluation scripts.
- **unverified assumption** — anything involving a physical Kindle.

## 2. Algorithm (`detection/hybrid.py`)

1. **Model proposals.** The ONNX CPU baseline decodes raw panel and text
   proposals at full precision. Raw proposals (score ≥ 0.05, top 300), text
   boxes, NMS-suppressed boxes, duplicate-suppressed boxes and confidence
   settings are retained in `diagnostics.json`.
2. **Post-processing.** Confidence 0.25 and IoU 0.5 with the same duplicate /
   container suppression as standalone YOLO. The model set is kept, not
   replaced.
3. **Narrow-fragment merge.** Adjacent same-height model fragments with no
   text, whose union is at most 65% of the page width, are merged when they are
   one panel split at an internal art line (for example Daemons 0003.1 p11 and
   HxH 0394 p8).
4. **CV evidence.** The conservative gutter result is refined with model boxes
   as hints, then small fragments are merged. CV proposals can:
   - fill a genuine missing narrow/inset panel;
   - split a model panel around a text-supported contained inset;
   - repair a false model split only when a CV panel contains two or more
     fragments and the union geometry and panel border support agree.
5. **Balloon and cross-panel rejection.** A CV or low-confidence proposal whose
   area is at least 45% covered by detected text balloons/captions is rejected.
   A proposal that materially overlaps two existing panels is rejected as a
   gutter/balloon artifact. A proposal overlapping one panel is resolved by
   splitting that parent at the proposal boundary, so activation rectangles do
   not overlap.
6. **De-overlap.** A final midpoint de-overlap guarantees no residual
   overlapping activation rectangles; the page is marked `deoverlap`.
7. **Ordering and viewports.** RTL recursive X-Y-cut ordering is unchanged.
   Viewports are content-aware (section 3).

Every decision is recorded with its rectangle and the reason:
`add_cv`, `add_low_confidence`, `split_contained_cv`, `merge_false_split`,
`reject_cv_balloon`, `reject_cv_crosses_panels`, `reject_cv_contained`,
`reject_cv_no_support`, `reject_cv_unsupported_location`, `remove_empty`,
`remove_sliver`. The diagnostics also retain the raw model proposals and
NMS/duplicate suppression, so a missed detection can be attributed to the
model head, confidence, NMS, post-processing, or the CV refinement stage rather
than to the final box only.

## 3. Content-aware viewport

The old blanket 18% expansion is removed for the model/hybrid path. From
2026-12-03 the default is **adaptive content-first framing** (decision 0016):
the viewport starts exactly at the source and expands only where an associated
balloon/caption crosses the boundary, asymmetrically and with 0.4% only on the
crossed sides. The window uses zero uniform margin, so wide panels reach full
display width. The previous source + 1.2% context is retained as the explicit
`legacy` policy. In either policy:

- the full white balloon/caption component around each text box is associated
  when the text or balloon overlaps the panel (≥ 4%);
- text that crosses a gutter is assigned to both adjacent panels, so both
  viewports contain the complete balloon;
- aspect is preserved and the window uses the same viewport aspect. The KFX
  encoding path and image formula are unchanged.

Local cached evaluation of the five chapters (584 panels) is in
[adaptive-framing.md](adaptive-framing.md): adaptive mean viewport/source area
ratio 1.098 and 815/815 text coverage versus 1.163 and 814/815 for legacy.

Local result on Daemons 0003.1 page 12: the crossing balloon is contained by
the first panel's viewport (previous YOLO output: not contained). Mean viewport
area ratio on the annotated pages is 1.206, maximum 1.67; no viewport exceeds
2×. Daemons 0003.1 page 3 mean ratio is 1.16 (previous 1.56, maximum 1.99).

## 4. Precision and image preservation

- Model/hybrid coordinates are no longer rounded to two decimals. On the five
  chapters, 3.0% of coordinates are exact 0.01 multiples; all but one of those
  are the page edges `0.0`/`1.0`. YOLO26 output was 89–100% quantised.
- JPEG pages are passed through byte-for-byte. PNG pages are kept lossless as
  PNG; the KFX external resource uses the `png` format. All 98 source page
  byte strings are present unchanged in the generated KFX, including
  HxH 0398 page 12 (PNG, 1,321,034 bytes). See
  `benchmarks/image-passthrough.json`.

## 5. Local evaluation

Nine pages with independent local annotations (four device-feedback pages plus
Daemons p11/p12 and HxH0391 p1/p8/p12; `held_out` and `tuning` are labelled in
the annotation file). Annotations and copyrighted images remain outside the
repository.

| Metric | YOLO26 | Hybrid |
|---|---:|---:|
| Expected panels | 47 | 47 |
| Matched (IoU ≥ 0.5) | 44 | **47** |
| Merged / split / missed | 1 / 0 / 3 | **0 / 0 / 0** |
| Mean IoU | 0.885 | **0.920** |
| Reading order | 0.67 on HxH0391 p8; 1.00 elsewhere | **1.00 on all nine pages** |
| Crossing-balloon content contained | 0/1 | **1/1** |
| Mean viewport area ratio | 1.219 | **1.206** |
| Viewports > 2× | 0 | 0 |

The four device-feedback pages alone match 27/27 in both detectors; the hybrid
advantage is on the added narrow/inset and crossing-balloon pages. This is a
small local annotation set, not a held-out corpus; do not treat it as a general
accuracy estimate.

## 6. Output counts

`~/panelforge-test/results-hybrid/` (ONNX CPU, `--direction rtl`, full precision,
lossless pages):

| Book | Pages | Panels | Review pages |
|---|---:|---:|---|
| Daemons 0003.1 | 22 | 97 | 4, 10, 11 |
| Daemons 0003.2 | 19 | 94 | 5, 12, 17, 18 |
| HxH 0391 | 20 | 115 | 2, 4, 5, 8, 13, 15, 17 |
| HxH 0394 | 19 | 152 | 3, 8, 13, 16, 18 |
| HxH 0398 | 18 | 131 | 3, 5, 10, 13, 14, 18 |
| **Total** | **98** | **589** | 25 page flags |

Previous YOLO26 total: 570 panels. The difference is targeted additions,
splits and repairs, not a blanket union.

## 7. Review flags

A page is flagged when it needs a human look, not merely because a benign
transform occurred. The reasons are written to `panels.json` page metadata and
`detection-report.json`:

- `hybrid_added_cv`, `hybrid_added_low_confidence` — a panel was recovered;
- `hybrid_split_missing_panel`, `hybrid_merged_false_split` — a boundary was
  changed;
- `hybrid_removed_empty`, `hybrid_removed_sliver` — a model region was dropped;
- `hybrid_unresolved_proposal` — a high-confidence proposal remains unused;
- `hybrid_cv_rejected` — a CV proposal was rejected (balloon, cross-panel,
  unsupported);
- `merged`, `overlap`, `hole`, `coverage`, `deoverlap`, `full_page` — inherited
  page-level quality signals.

`deoverlap` alone is not a review reason; it records a benign boundary trim.
Review flags identify changed or unresolved detections, but cannot prove that
an unannotated page is correct. Local visual audit of every flagged page is
still required.

## 8. Resource benchmark

Model-only (current code, full precision), 98 pages:

| Backend | Panels | ms/page | Peak RSS |
|---|---:|---:|---:|
| ONNX CPU | 576 | 158.2 | 334.6 MiB |
| NCNN CPU | 576 | 160.7 | 386.9 MiB (benchmark process) |

NCNN CPU parity with ONNX is exact: counts and order equal on all 98 pages,
mean IoU 1.000, maximum coordinate delta 2×10⁻⁶. The Vulkan numbers in
`docs/inference.md` were measured before full precision and are not a parity
claim for this revision.

Hybrid detection (model + CV) takes 25.0 s for 98 pages, 255 ms/page; the
generation process peak RSS was 377.1 MiB. The model is 60% of the wall time
on these pages; CV refinement and diagnostics account for the rest. These are
local x86 numbers; the AMD Radeon 610M benchmark is still pending on Unraid.

## 9. Reproduction

```bash
source .venv/bin/activate
# detection + KFX + reports for one book
panelforge convert input.cbz --detector hybrid --inference-backend onnx-cpu \
  --output out.kfx --previews previews/ --report detection-report.json
# annotated evaluation (local files)
python scripts/evaluate_annotations.py \
  ~/panelforge-test/eval/annotations-hybrid.json \
  ~/panelforge-test/results-yolo26 ~/panelforge-test/results-hybrid
python scripts/evaluate_viewports.py \
  ~/panelforge-test/eval/annotations-hybrid.json \
  ~/panelforge-test/results-yolo26 ~/panelforge-test/results-hybrid
```

## 10. Limitations

- **No physical Kindle test.** Guided View acceptance remains established only
  for the two Phase 1 PoC files. A structurally valid hybrid KFX is not device
  proof.
- The annotation set is small and partly used for tuning: six held-out pages
  and three tuning pages (Daemons p11/p12 and HxH0391 p12).
- The hybrid remains conservative: it can still miss a panel that neither the
  model nor CV proposes, and review flags are heuristics.
- Actual AMD iGPU/Vulkan performance and the service path are unchanged and
  still pending device/deployment validation.
