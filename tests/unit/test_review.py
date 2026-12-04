from __future__ import annotations

from panelforge.detection.review import classify_review


def test_missing_content_is_blocking_when_panels_exist():
    assert classify_review(["uncovered_dialogue"], has_panels=True) == "review"
    assert classify_review(["possible_missed_panels"], has_panels=True) == "review"
    assert classify_review(["merged"], has_panels=True) == "review"


def test_full_page_zero_panel_text_is_advisory_not_blocking():
    assert classify_review(
        ["uncovered_dialogue", "possible_missed_panels"], has_panels=False
    ) == "advisory"
    assert classify_review(["full_page"], has_panels=False) == "advisory"
    assert classify_review(["text_page"], has_panels=False) == "advisory"
    assert classify_review(["merged", "hole"], has_panels=False) == "advisory"


def test_refinement_diagnostics_are_advisory():
    for reason in (
        "deoverlap", "hybrid_cv_rejected", "hybrid_unresolved_proposal",
        "hybrid_added_low_confidence", "hybrid_split_missing_panel",
        "removed_anomaly", "model_no_panels",
    ):
        assert classify_review([reason], has_panels=True) == "advisory"


def test_no_reasons_is_none():
    assert classify_review([], has_panels=True) == "none"
    assert classify_review(["small_or_sfx"], has_panels=True) == "none"


def test_framing_reconciliation_clears_covered_uncovered_dialogue():
    from panelforge.detection.review import reconcile_after_framing
    from panelforge.models import PageInfo, Panel, PanelSet, PanelSource, Rect

    page = PageInfo(
        index=0, source_name="p1", width=100, height=150,
        review_required=True, review_severity="review",
        review_reasons=["uncovered_dialogue"],
        panels=[Panel(
            "p", 1, Rect(0.1, 0.1, 0.5, 0.5),
            provenance=PanelSource(manual_override=False),
        )],
    )
    panel_set = PanelSet(book={"reading_direction": "ltr"}, pages=[page])
    reconcile_after_framing(
        panel_set, {"pages": [{"page": 1, "text_omitted": []}]}
    )
    assert page.review_reasons == []
    assert page.review_required is False
