from __future__ import annotations

import pytest

from panelforge.detection.framing import (
    frame_panel_set,
    geometry_margin,
    text_boxes_from_report,
)
from panelforge.detection.viewport import adaptive_viewports_for_panels
from panelforge.models import PageInfo, Panel, PanelSet, PanelSource, Rect


def _page(*panels: Panel, width: int = 600, height: int = 900) -> PageInfo:
    info = PageInfo(
        index=0,
        source_name="p01.png",
        width=width,
        height=height,
        reading_direction="ltr",
        panels=list(panels),
    )
    for panel in info.panels:
        panel.ensure_geometry(width, height)
    return info


def _panel(pid: str, ordinal: int, rect: Rect) -> Panel:
    return Panel(
        id=pid,
        ordinal=ordinal,
        source=rect,
        provenance=PanelSource(
            detector="multipass", detector_version="test", method="test",
            confidence=1.0, manual_override=False,
        ),
    )


def test_adaptive_viewport_is_source_tight_without_text():
    source = Rect(0.1, 0.2, 0.4, 0.3)
    viewports, associations = adaptive_viewports_for_panels([source], [])
    assert viewports[0].viewport == source
    assert not viewports[0].expanded
    assert associations == []


def test_text_inside_panel_adds_no_padding():
    source = Rect(0.1, 0.2, 0.5, 0.5)
    text = [{"x": 0.25, "y": 0.35, "w": 0.12, "h": 0.06}]
    viewports, associations = adaptive_viewports_for_panels([source], text)
    assert associations[0]["assigned_panels"] == [1]
    assert viewports[0].viewport == source
    assert not viewports[0].expanded


def test_crossing_balloon_expands_only_toward_the_crossing():
    panels = [Rect(0.02, 0.10, 0.42, 0.60), Rect(0.56, 0.10, 0.42, 0.60)]
    text = [{"x": 0.42, "y": 0.25, "w": 0.16, "h": 0.10}]
    viewports, associations = adaptive_viewports_for_panels(panels, text)
    assert [row["assigned_panels"] for row in associations] == [[1, 2]]
    left, right = viewports
    assert left.viewport.x == panels[0].x
    assert left.viewport.right > panels[0].right
    assert right.viewport.right == panels[1].right
    assert right.viewport.x < panels[1].x
    # The crossing is horizontal; no vertical context padding is introduced.
    assert left.viewport.y == panels[0].y
    assert right.viewport.y == panels[1].y


def test_owned_dialogue_suppresses_redundant_nonowner_expansion():
    # Panel 1 (right) owns almost all glyphs and balloon body. Panel 2 sees
    # only a boundary sliver, so expanding it cannot reveal meaningful text.
    panels = [Rect(0.50, 0.10, 0.40, 0.30), Rect(0.10, 0.10, 0.40, 0.30)]
    text = [{"x": 0.495, "y": 0.15, "w": 0.20, "h": 0.10}]
    balloons = [Rect(0.49, 0.14, 0.22, 0.12)]
    viewports, diagnostics = adaptive_viewports_for_panels(
        panels, text, balloons=balloons
    )
    assert diagnostics[0]["owner_panel"] == 1
    assert diagnostics[0]["suppressed_panels"] == [2]
    assert viewports[0].expanded
    assert viewports[0].text_ids == [0]
    assert viewports[1].viewport == panels[1]
    assert viewports[1].text_ids == []
    assert viewports[1].suppressed_text_ids == [0]


def test_clipped_text_in_nonowner_keeps_generous_expansion():
    panels = [Rect(0.50, 0.10, 0.45, 0.30), Rect(0.10, 0.10, 0.44, 0.30)]
    text = [{"x": 0.49, "y": 0.15, "w": 0.25, "h": 0.10}]
    balloons = [Rect(0.48, 0.14, 0.27, 0.12)]
    viewports, diagnostics = adaptive_viewports_for_panels(
        panels, text, balloons=balloons
    )
    assert diagnostics[0]["owner_panel"] == 1
    assert diagnostics[0]["suppressed_panels"] == []
    assert diagnostics[0]["retained_for_clipping"] == [2]
    assert viewports[1].expanded
    assert viewports[1].suppressed_text_ids == []


def test_ambiguous_balloon_ownership_retains_both_expansions():
    panels = [Rect(0.02, 0.10, 0.45, 0.60), Rect(0.53, 0.10, 0.45, 0.60)]
    text = [{"x": 0.44, "y": 0.25, "w": 0.12, "h": 0.10}]
    balloons = [Rect(0.40, 0.23, 0.20, 0.14)]
    viewports, diagnostics = adaptive_viewports_for_panels(
        panels, text, balloons=balloons
    )
    assert diagnostics[0]["owner_panel"] is None
    assert diagnostics[0]["ownership"] == "ambiguous_retained"
    assert all(viewport.expanded for viewport in viewports)
    assert all(not viewport.suppressed_text_ids for viewport in viewports)


def test_adaptive_window_fills_width_for_full_width_panel():
    page = _page(_panel("a", 1, Rect(0.0, 0.10, 1.0, 0.20)))
    panel_set = PanelSet(book={"reading_direction": "ltr"}, pages=[page])
    report = frame_panel_set(panel_set, policy="adaptive")
    panel = page.panels[0]
    assert panel.viewport is None or panel.viewport == panel.source
    assert panel.window is not None
    assert panel.window.x == 0.0
    assert panel.window.w == 1.0
    assert report["window_margin"] == 0.0
    assert report["full_width_sources"] == 1
    assert report["full_width_source_windows"] == 1


def test_manual_viewport_is_preserved_unchanged():
    manual_viewport = Rect(0.03, 0.04, 0.38, 0.30)
    manual = Panel(
        id="manual", ordinal=1, source=Rect(0.05, 0.05, 0.34, 0.28),
        viewport=manual_viewport,
        provenance=PanelSource(
            detector="manual", detector_version="1", method="manual",
            confidence=1.0, manual_override=True,
        ),
    )
    page = _page(manual)
    before_window = manual.window
    panel_set = PanelSet(book={"reading_direction": "ltr"}, pages=[page])
    report = frame_panel_set(panel_set, policy="adaptive")
    assert manual.viewport == manual_viewport
    assert manual.window == before_window
    assert report["manual_panels"] == 1


def test_content_completeness_flags_text_outside_every_panel():
    page = _page(_panel("a", 1, Rect(0.05, 0.10, 0.30, 0.30)))
    report_data = {
        "stats": {"pages": [{"page": 1, "model_diagnostics": {"text_boxes": [
            {"x": 0.70, "y": 0.70, "w": 0.10, "h": 0.05},
        ]}}]}
    }
    panel_set = PanelSet(book={"reading_direction": "ltr"}, pages=[page])
    framing = frame_panel_set(panel_set, report=report_data, policy="adaptive")
    assert framing["text_substantive"] == 1
    assert framing["text_omitted"] == 1
    assert framing["pages"][0]["text_omitted"] == [0]


def test_no_panel_page_counts_as_full_page_coverage():
    page = PageInfo(
        index=0, source_name="p01.png", width=600, height=900,
        reading_direction="ltr", panels=[],
    )
    report_data = {
        "stats": {"pages": [{"page": 1, "model_diagnostics": {"text_boxes": [
            {"x": 0.70, "y": 0.70, "w": 0.10, "h": 0.05},
        ]}}]}
    }
    panel_set = PanelSet(book={"reading_direction": "ltr"}, pages=[page])
    framing = frame_panel_set(panel_set, report=report_data, policy="adaptive")
    assert framing["text_substantive"] == 1
    assert framing["text_omitted"] == 0


def test_legacy_policy_restores_uniform_context_and_margin():
    page = _page(_panel("a", 1, Rect(0.10, 0.20, 0.40, 0.30)))
    panel_set = PanelSet(book={"reading_direction": "ltr"}, pages=[page])
    frame_panel_set(panel_set, policy="legacy")
    panel = page.panels[0]
    assert panel.viewport is not None
    assert panel.viewport.x == pytest.approx(0.10 - 0.012)
    assert panel.window is not None
    assert panel.window.w == pytest.approx(0.94)
    assert geometry_margin("adaptive") == 0.0
    assert geometry_margin("legacy") == 0.03


def test_text_boxes_are_read_from_cached_hybrid_report():
    report = {
        "stats": {
            "pages": [
                {
                    "page": 1,
                    "hybrid_diagnostics": {
                        "model_text_boxes": [
                            {"x": 0.1, "y": 0.2, "w": 0.1, "h": 0.05}
                        ]
                    },
                },
                {
                    "page": 2,
                    "model_diagnostics": {
                        "text_boxes": [
                            {"x": 0.3, "y": 0.4, "w": 0.1, "h": 0.05}
                        ]
                    },
                },
            ]
        }
    }
    boxes = text_boxes_from_report(report)
    assert len(boxes[0]) == 1
    assert len(boxes[1]) == 1
