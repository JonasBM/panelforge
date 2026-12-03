# 0004 — Phase 1 uses manual panels, not detection

- Status: accepted for Phase 1; Phase 2 automatic path added by 0005
- Date: 2026-12-01

## Context

The project's highest-priority risk is whether a custom KFX panel region is
honoured by the unmodified Kindle. Detection quality is a separate risk.
Testing both at once makes failures ambiguous.

## Decision (Phase 1) and amendment (Phase 2)

Phase 1 shipped manual panel metadata and synthetic numbered pages so the
device test isolated the exporter. That goal was met and Phase 1 was accepted.

Phase 2 (decision 0005) adds the automatic gutter/Kumiko hybrid behind the same
`Detector` interface. Manual panels and the explicit full-page fallback remain
available. The no-silent-quadrants and explicit-failure rules still apply.

## Consequences

- The device test isolates the exporter.
- PanelForge's schema and geometry are fixed before detection is integrated.
- Phase 2 must add no silent quadrant fallback; full-page fallback remains
  explicit and reported.
