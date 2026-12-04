# 0011 — Conservative multipass hybrid candidate

- Status: implemented and locally evaluated; physical-Kindle acceptance pending
- Date: 2026-12-02

## Context

The second audit accepted the exporter, source-image preservation, cover
references and coordinate precision, but found six page-level failures and
questioned the hybrid refinement. It also asked for a multi-pass model
experiment and independent dialogue coverage.

## Decision

- Require independent light-gutter/paired-frame evidence before a CV proposal
  may split a model region. Text alone or an internal line is insufficient.
- Preserve full-width/tall framed blank strips as intentional panels; low ink
  is not evidence of invalidity.
- Drop thin unframed regions and page-edge banners; merge unsupported
  full-width stacked divisions.
- Keep the model's fixed 640×640 input. Do not pass unsupported resolutions.
  Benchmark localized crops but do not union broad tiles into the panel set.
- Add a targeted second model pass for uncovered dialogue; it is diagnostic
  unless conservative geometry accepts a proposal.
- Add an independent dialogue-coverage report over actual viewports. Tiny SFX
  and page-edge banners are classified separately. A framed dialogue panel is
  never rejected merely because a balloon fills it.
- Suppress redundant viewport expansion in legacy framing when the same balloon
  is contained by several thin panels; keep one expansion on the best-context
  panel. Adaptive framing (decision 0016) intentionally does not suppress a
  crossing expansion, because doing so would exclude meaningful content.

## Evidence

- Six audit-failure pages corrected; previous hybrid 76/82 matched with 6 false
  positives, multipass 82/82 regression match, 0 FP, mean IoU 0.954.
- Previously held-out six pages: 33/33, 0 FP (not an unseen sample).
- Dialogue coverage: 0 uncovered meaningful text boxes on 98 pages.
- 2×2 localized inference: 1,174 unique candidates, 443 novel, 237 duplicates;
  many false novel candidates; not merged.
- 590 panels across 98 pages, all KFX structurally valid; all source page bytes
  preserved; 24.85 s detection (254 ms/page), 399 MiB generation peak RSS.

## Consequences

- The expanded evaluation is tuning/regression data, not a general accuracy
  claim.
- A 3.31× viewport remains on Daemons 0003.2 p12 because the balloon crosses
  three thin blank panels; duplicate expansions on the other strips are
  suppressed.
- Manual panel correction remains the next product priority.
