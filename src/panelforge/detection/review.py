"""Review-severity classification shared by detectors and the service.

The detector records every diagnostic reason, but not every diagnostic is a
reason to withhold a book. Missing/merged/overlapping narrative content is
blocking; internal refinement decisions and full-page classifications are
advisory. A zero-panel page is still a safe full-page view, so text coverage
outside panels is advisory there rather than blocking.
"""

from __future__ import annotations

from collections.abc import Iterable

SEVERITY_NONE = "none"
SEVERITY_ADVISORY = "advisory"
SEVERITY_REVIEW = "review"

BLOCKING_REASONS = {
    "coverage",
    "crash",
    "hole",
    "merged",
    "model_error",
    "overlap",
}
# These are blocking only when a page has detected panels. With no panels the
# entire page is shown and no narrative content is omitted.
PANEL_BLOCKING_REASONS = {
    "possible_missed_panels",
    "uncovered_dialogue",
}
ADVISORY_REASONS = {
    "deoverlap",
    "full_page",
    "hybrid_added_cv",
    "hybrid_added_low_confidence",
    "hybrid_cv_rejected",
    "hybrid_merged_false_split",
    "hybrid_merged_unsupported_division",
    "hybrid_removed_sliver",
    "hybrid_split_missing_panel",
    "hybrid_unresolved_proposal",
    "merged_narrow",
    "model_no_panels",
    "removed_anomaly",
    "text_page",
}
IGNORED_REASONS = {"banner_or_title", "small_or_sfx"}


def normalize_reason(value: str) -> str:
    return str(value).strip().lower().replace(" ", "_")


def classify_review(
    reasons: Iterable[str] | None,
    *,
    has_panels: bool,
) -> str:
    """Return ``none``, ``advisory`` or ``review`` for a page/book."""
    normalized = {
        normalize_reason(reason)
        for reason in (reasons or [])
        if str(reason).strip()
    }
    normalized -= IGNORED_REASONS
    if not normalized:
        return SEVERITY_NONE
    # With no detected panels the page is delivered as an intentional full-page
    # view, so merged/overlap/hole diagnostics cannot omit narrative content.
    blocking = (
        normalized & (BLOCKING_REASONS | PANEL_BLOCKING_REASONS)
        if has_panels
        else set()
    )
    if blocking:
        return SEVERITY_REVIEW
    if normalized & ADVISORY_REASONS:
        return SEVERITY_ADVISORY
    # An unknown reason is treated conservatively as advisory rather than
    # silently suppressing it.
    return SEVERITY_ADVISORY


def reconcile_after_framing(panel_set, framing_report) -> None:
    """Clear text-missing flags that the final viewports actually cover.

    The detector's dialogue report is computed before the final adaptive
    ownership/framing pass. If that pass reports zero omitted substantive text
    boxes for a page, ``uncovered_dialogue`` is no longer a content-completeness
    failure and must not force mandatory review.
    """
    omitted = {
        int(row.get("page", 0)): row.get("text_omitted", [])
        for row in (framing_report or {}).get("pages", [])
    }
    for page in panel_set.pages:
        if page.index + 1 not in omitted:
            continue
        if omitted[page.index + 1]:
            continue
        reasons = [
            reason for reason in page.review_reasons
            if reason != "uncovered_dialogue"
        ]
        if len(reasons) != len(page.review_reasons):
            page.review_reasons = reasons
            severity = classify_review(reasons, has_panels=bool(page.panels))
            page.review_severity = severity
            page.review_required = severity == "review"


def apply_review_severities(panel_set) -> None:
    """Recompute page flags from the stored reason list.

    This makes cached ``panels.json`` files written before severity
    classification consistent without rerunning detection. Approved manual
    overrides must be applied *after* this function.
    """
    for page in panel_set.pages:
        severity = classify_review(
            page.review_reasons, has_panels=bool(page.panels)
        )
        page.review_severity = severity
        page.review_required = severity == SEVERITY_REVIEW
