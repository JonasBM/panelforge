# Detection quality after the physical-Kindle feedback

Date: 2026-12-02. This supersedes the 2026-12-01 Phase 2 quality report.
Automatic KFX is still **not device-accepted**: the revised files must pass the
physical test described in
`~/panelforge-test/results-phase2b/KINDLE_TEST.md`.

## 1. What was reported

Physical Guided View worked, but automatic panel segmentation frequently merged
distinct panels and no incorrectly segmented page was flagged for review. The
reported pages were:

- HxH 0394 page 4 — bottom tall + two stacked left panels merged (and the top
  area merged too);
- HxH 0394 page 5 — tall right panel + three stacked left panels merged;
- HxH 0394 page 6 — bottom-right vertical dialogue panel isolated correctly;
  this is the positive regression;
- Daemons 0003.1 page 3 — the two top panels merged and the two middle panels
  merged, while a count-only metric still reported five regions.

Covers were also reported missing.

## 2. Root causes (source-code and image evidence)

1. **A merged gutter result bypassed Kumiko.** The old pipeline ran Kumiko only
   when the gutter pass returned fewer than two panels. Once the X-Y cut found
   two or more full-width rows, side-by-side panels inside those rows were
   accepted without further analysis. This is exactly the reported false
   success: more than one region, but merged regions.
2. **The x-y cut only accepts full-span gutters.** A speech balloon or a
   sound effect crossing a gutter breaks the 92%-white/margin-connected test.
   The frame lines between adjacent manga panels are also often only 1–2 px of
   white at the working resolution, so side-by-side panels were left merged.
3. **Downscaling to 1000 px destroyed thin gutters.** The gutter analyser used a
   maximum dimension of 1000 px; a 1-px white gap at 784 px (HxH 0394 p4)
   disappeared during resizing. Region refinement now analyses at up to 2000 px.
4. **No region-level refinement and no merge-aware review.** Review only flagged
   structural anomalies (dominant box, overlap, low coverage). A page with
   several valid but merged regions was not suspicious.
5. **Reading order interleaved T-junctions.** A tall right panel could pull
   lower panels in another column into its row, producing an order such as
   right-tall, left-lower, left-upper. The revised RTL order uses a recursive
   X-Y cut over the panel rectangles.

For covers, `_strip_pdoc_cover_asin` removed `$424` from the flat metadata
`$258`. `$424` is the cover-image reference, not an ASIN; removing it is a
direct cause of a missing library cover reference. The ASIN removal now targets
only `$224`. See §8.

## 3. Revised backend

`panelforge convert --detector kumiko` remains CPU-only conventional CV:

1. **Text/credits classifier** (unchanged): text-dominated pages become
   full-page.
2. **Conservative recursive gutter pass** (`detection/gutters.py`): the
   existing full-span X-Y cut remains the primary, stable segmentation.
3. **Region refinement** (`detection/refine.py`): each gutter/Kumiko candidate
   is examined for missed panel boundaries. It accepts:
   - paired near-parallel dark frame lines with a white band between them;
   - an interrupted white gutter crossed by a compact balloon/sound-effect
     bridge;
   - a single visible frame line bounding an interrupted white gutter (the
     Daemons page 3 pattern);
   - only when both resulting pieces are plausibly sized (≥2% page area and
     ≥6% page on the short side).
   A framed-panel gate prevents refinement from splitting borderless Western
   splash illustrations along art edges. A Kumiko hint box that spans a weak
   vertical cut prevents a top-row divider from being extended through a
   full-width panel below it.
4. **Kumiko is always run as a second candidate and as refinement evidence.**
   The conservative gutter result is used when it has no usable missed split.
   Kumiko-refined boxes replace it when the gutter result still contains a
   valid unused separator and Kumiko found more panels. Kumiko's own
   over-splitting is retained only as a candidate, not accepted by count alone.
5. **Safety/review policy:** zero/one-panel results become full-page; tiny
   fragments are removed or merged; overlap/coverage anomalies remain review
   flags; `possible_merged_panel` is emitted only when a *valid-sized* split
   was left unused. This is the false-success signal the previous report
   lacked.
6. **Reading order:** RTL uses a recursive X-Y cut (rows top-to-bottom,
   columns right-to-left) and falls back to the prior row algorithm if no
   rectangular gap exists. LTR keeps the row algorithm.
7. **Viewport context:** each detected source rectangle gets a 1.2%-per-side
   viewport expansion for the zoom image. If a vertical gutter between two
   panels is interrupted by ink (balloon/sound effect), both adjacent
   viewports are expanded across that gutter by up to 18% of the page, so the
   complete crossing dialogue remains visible. The tap region remains the
   detected panel. **This blanket 18% policy is retained only for the CV
   `kumiko` path.** The model/hybrid path uses the content-aware balloon
   policy in [hybrid-detection.md](hybrid-detection.md). Both are unverified on
   a physical device.
8. **Spreads:** unchanged book-relative spread detection.

No model, YOLO, Magi, PyTorch, CUDA, ROCm or external service is used.

## 4. Before/after on the confirmed pages

Manual local annotations are in
`~/panelforge-test/eval/annotations.json` (copyrighted images stay outside the
repository). Reproduce with:

```bash
python scripts/evaluate_annotations.py \
  ~/panelforge-test/eval/annotations.json \
  ~/panelforge-test/results ~/panelforge-test/results-phase2b
```

| Metric | Old | Revised |
|---|---:|---:|
| Expected panels | 27 | 27 |
| Matched (IoU ≥ 0.5) | 9 | 27 |
| Merged detections | 8 | 0 |
| Split detections | 0 | 0 |
| Missed expected panels | 18 | 0 |
| Mean IoU (matched) | 0.755 | 0.946 |
| Reading-order accuracy | 1.00 | 1.00 |

Per page:

| Page | Expected | Old detected/matched/merged | Revised detected/matched/merged |
|---|---:|---|---|
| HxH 0394 p4 | 8 | 4 / 3 / 2 | 8 / 8 / 0 |
| HxH 0394 p5 | 6 | 2 / 1 / 2 | 6 / 6 / 0 |
| HxH 0394 p6 | 8 | 4 / 2 / 2 | 8 / 8 / 0 |
| Daemons 0003.1 p3 | 5 | 5 / 3 / 2 | 5 / 5 / 0 |

The metric is not a general accuracy claim: it is a local regression set for
the reported pages. It does show that count alone is not treated as success.

## 5. Full sample run (revised detector)

Processed from `~/panelforge-test/samples/` with `--direction rtl` into
`~/panelforge-test/results-phase2b/`. Values are detect + export + validation
through `scripts/evaluate_samples.py`; every KFX passed structural validation.

| Chapter | Pages | Panels (old → revised) | Review pages | KFX |
|---|---:|---|---|---|
| Daemons 0003.1 | 22 | 99 → 103 | 3, 4, 7, 11 | valid |
| Daemons 0003.2 | 19 | 88 → 97 | 8, 10, 12, 16, 17, 18 | valid |
| HxH 0391 | 20 | 55 → 64 | 2, 3, 4, 10, 11, 12, 15 | valid |
| HxH 0394 | 19 | 80 → 143 | 2, 6, 7, 13, 15, 17 | valid |
| HxH 0398 | 18 | 68 → 134 | 5, 6, 9, 11, 12, 13, 14, 17, 18 | valid |

The higher counts on dense HxH pages reflect recovered side-by-side panels,
not an automatic count target. Review pages are where evidence was ambiguous
or a full-page/anomaly fallback was used.

Resource measurement on the development host pinned to two CPUs:

- Daemons 0003.1 detection: **15.5 s / ~313 MiB peak RSS** (22 pages).
- HxH 0394 detection + KFX export + validation: **9.2 s / ~313 MiB peak RSS**
  (19 pages, 143 panels).

The revised refinement increases detection time versus the old ~3–12 s range;
it remains well inside 2 CPU / 4 GiB. Re-measure in the deployed container.

## 6. Western-fixture regression

Pepper & Carrot Episode 10 (CC-BY 4.0, local only, fetched with
`scripts/fetch_peppercarrot.py`) remains at **15 panels across 6 pages**,
matching the pre-feedback result exactly. Page 1 stays four horizontal panels;
the frame gate prevents borderless splash art from being split by white gaps
between figures. The synthetic Western/Manga PoCs remain at 10 automatic
panels each. This is the evidence that the refinement was not tuned only to
manga at the cost of the Western layouts.

## 7. Review classification and remaining limitations

- `possible_merged_panel` means the selected panel set contains a separator
  that would produce two valid panels but was not applied (for example, a
  border statistic failed on a truncated outer frame). It is no longer emitted
  merely because a page has anomalies.
- Full-page pages and `merged_narrow`/`overlap`/`coverage` fallbacks remain
  review-flagged.
- Remaining weak classes: diagonal/borderless action layouts, spreads whose
  central art crosses the gutter, tiny legitimate inset panels, and a balloon
  that extends more than the 1.2% viewport context into a neighbour.
- HxH 0391 remains the stress chapter; several pages are intentionally
  full-page/review.
- Automatic KFX is **not device-tested**. The revised viewport geometry and
  cover metadata require the physical test before acceptance.

## 8. Covers

- The flat metadata `$424` cover reference is retained for PDOC books; only
  the ASIN (`$224`) is removed.
- ComicInfo `<Pages><Page Image="N" Type="FrontCover"/></Pages>` selects the
  cover; otherwise source page 1 is the fallback.
- `panelforge convert/export --cover-page N` overrides it (1-based).
- The full reading sequence and page count are unchanged.
- A `$214` cover thumbnail resource is not authored. kfxlib can update an
  existing thumbnail, but creating a new local resource after decoding broke
  the serialized symbol/entity map in local testing. The library thumbnail
  must therefore be verified on the device; a metadata field alone is not
  proof. See `~/panelforge-test/results-phase2b/KINDLE_TEST.md`.

## 9. Acceptance status

- The four reported pages now match manual annotations with recall 1.0, no
  merged/split/missed panels and mean IoU 0.946.
- All five revised KFX files are structurally valid and all five preserve the
  original page count.
- Pepper & Carrot and the synthetic fixtures did not regress in panel count.
- Automatic KFX (including cover behaviour and expanded viewports) still has
  to pass the physical Kindle test. Phase 2 remains **not accepted** until
  then.


## 10. Model/hybrid direction (2026-12-02, local only)

An independent page-by-page review of the five YOLO26 KFX files found that the
specialist model was substantially better than CV but still missed narrow or
inset panels, occasionally split a panel, and used the blanket viewport
expansion above. The response is a **hybrid detector** (`--detector hybrid`)
that keeps YOLO26 ONNX CPU as the primary proposal source and applies targeted
CV corrections; it does not replace the model set with a general union.

Local results on the nine-page annotation set:

| Metric | YOLO26 | Hybrid |
|---|---:|---:|
| Matched / expected | 44/47 | **47/47** |
| Merged / split / missed | 1 / 0 / 3 | **0 / 0 / 0** |
| Mean IoU | 0.885 | **0.920** |
| Crossing balloon contained | 0/1 | **1/1** |
| Mean viewport area ratio | 1.219 | **1.206** |

The five final KFX files are in `~/panelforge-test/results-hybrid/` (589
panels). All 98 source page byte strings are preserved unchanged, including
the HxH 0398 p12 PNG. Coordinates are full precision; only 3.0% fall on a
0.01 grid, effectively page edges. These are local build/execution and
automated-test results. Hybrid KFX is **not device-tested**; Phase 2 remains
not accepted. See [hybrid-detection.md](hybrid-detection.md) and
[decisions/0010-hybrid-detection.md](decisions/0010-hybrid-detection.md).


## 11. Second-audit multipass candidate (2026-12-02, local only)

The second audit confirmed the exporter, image preservation, cover references
and coordinate precision, but found six remaining page failures. The multipass
candidate addresses them with conservative boundary evidence (light gutter
required before a CV split), framed blank-strip preservation, banner/thin
removal, unsupported-division merging and independent dialogue coverage.

- Corrected: Daemons 0003.2 p12 lower panels/dialogue; HxH 0391 p11 thin
  region and p20 banner; HxH 0398 p10 merged row, p11 false division, p18 false
  hybrid divisions.
- Regression set: previous hybrid 76/82 matched, 6 FP; multipass 82/82, 0 FP,
  mean IoU 0.954. The six corrected pages are tuning data, not an unseen
  holdout. Previously held-out pages: 33/33, 0 FP.
- Multi-pass: fixed 640 input; 2x2 localized inference produced 1,174 unique
  candidates, 443 novel and 237 duplicates, with many false novel candidates.
  It is benchmarked but not merged into the panel set.
- Dialogue: 0 uncovered meaningful balloons on 98 pages; one 3.31x viewport is
  required for a balloon crossing three blank panels, with duplicate expansions
  suppressed.

See [multipass-detection.md](multipass-detection.md) and decision 0011.

## RC4 FMA Vol. 06 content/review evaluation (2026-12-03)

Local RTL run with the multipass ONNX CPU detector and adaptive framing:

- 190 pages, **908 panels**, detector `panelforge-multipass-v3-recovery`;
- 11 mandatory-review pages, 53 advisory, 126 no-flag pages;
- **789/789 substantive text boxes complete, 0 omitted**;
- 16 full-page pages (covers/title/credits/bonus pages); full-page display
  preserves their visible content;
- the missed top-right dialogue panel on page 187 is recovered (4 → 5 panels);
- mean viewport/source area ratio 1.051, mean magnification 0.979, 408 expanded
  panels, 15 redundant text-panel expansions suppressed by ownership.

The previous five-chapter regression remains **129/129 matched, 0 false
positives, 0 merged/split/missed, mean IoU 0.972**. It is tuning/regression
data, not an unseen benchmark. See
[release-0.1.0-rc.4.md](release-0.1.0-rc.4.md).
