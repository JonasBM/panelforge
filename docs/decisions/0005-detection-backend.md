# 0005 — Automatic detection: gutter-first hybrid with Kumiko fallback

- Status: revised 2026-12-02 after physical feedback; Phase 2 not accepted
- Date: 2026-12-01, revised 2026-12-02

## Context

The brief requires CPU-only conventional computer vision, no model/Magi/YOLO/
PyTorch/CUDA and a review/full-page policy that never substitutes quadrants.
The official Kumiko executes quickly, but on licensed real pages it merged
panels (P01), over-split panels (P02/P05) and produced false panels on a
credits page. Execution is not adequacy.

## Decision

Run a recursive X-Y cut on page-background white first. Only white connected to
the page margin counts; white enclosed by a panel border is panel interior.
Use the resulting rectangular leaves when at least two exist.

The 2026-12-01 physical test showed that a multi-region gutter result can still
contain merged panels. The 2026-12-02 revision therefore runs a region-level
refinement over both the gutter leaves and Kumiko boxes:

- paired frame lines with a white band, including balloon/sound-effect
  interruptions;
- a single visible frame line bounding an interrupted white gutter;
- a framed-panel gate to avoid splitting borderless Western splash art;
- Kumiko hint boxes to stop a top-row divider being extended through a
  full-width panel below it.

Kumiko is always run as a second candidate and refinement evidence. Its
refined boxes replace the gutter set only when the gutter result still contains
a valid unused split and Kumiko found more panels. Count alone is never a
success criterion.

Before detection, classify text/credits pages (high white fraction and many
small dark components) as full-page. Drop blank margin leaves. Zero/one-panel
results become full-page pages, never a fake multi-panel success. Remove
tiny/slivers, clip overlaps, and fall back to full-page/review on a dominant
merged box or insufficient coverage. Sort panels deterministically by rows and
LTR/RTL. Treat a wide page as a spread only when it is significantly wider than
the book's median page in a portrait book.

## Evidence

- Pepper & Carrot E10 (CC-BY, real pages): gutter-first gave 4/3/3/3/2 panels
  and 0 on the credits page, matching the visible bands; Kumiko alone merged or
  over-split the same pages.
- Six known panels in Kumiko's clean-grid template were recovered exactly, with
  correct LTR/RTL order.
- Synthetic manga: RTL order correct; overlapping page 5 flagged/full-page.
- See `docs/detection-quality.md`.

## Consequences

- Two conventional CV paths must be maintained and tested.
- The detector remains replaceable behind `Detector.detect`.
- Real-manga accuracy outside the annotated regression set, borderless
  webcomics and automatic-KFX device behaviour remain unverified. Do not call
  Phase 2 complete until the revised automatic chapters pass on the Kindle.
- The annotated reported pages now match 27/27 panels with no merges; the
  Western fixture count is unchanged.
