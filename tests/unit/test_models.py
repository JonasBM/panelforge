from __future__ import annotations

import json

import pytest

from panelforge.errors import PanelDataError
from panelforge.models import (
    PageDescriptor,
    PanelSet,
    Rect,
    fit_window,
    image_for_source,
    normalize_direction,
)
from panelforge.models.panels import Panel

PAGES = [
    PageDescriptor("p01.png", 400, 600),
    PageDescriptor("p02.png", 400, 600),
    PageDescriptor("p03.png", 800, 600, is_spread=True),
]


def spec():
    return {
        "reading_direction": "rtl",
        "pages": [
            {
                "page": 2,
                "panels": [
                    {"rect": [0.05, 0.05, 0.4, 0.3], "ordinal": 1},
                    {"rect": [0.55, 0.05, 0.4, 0.3], "ordinal": 2},
                ],
            }
        ],
    }


def test_direction_spellings():
    assert normalize_direction("RTL") == "rtl"
    assert normalize_direction("right-to-left") == "rtl"
    assert normalize_direction("ltr") == "ltr"
    with pytest.raises(PanelDataError):
        normalize_direction("sideways")


def test_fit_window_preserves_aspect_and_is_inside_page():
    source = Rect(0.1, 0.2, 0.4, 0.2)
    window = fit_window(source, 400, 600, margin=0.03)
    assert window.is_normalized()
    assert window.aspect(400, 600) == pytest.approx(source.aspect(400, 600), rel=1e-6)
    assert window.w == pytest.approx(0.94)
    assert window.h < 0.94


def test_image_inverts_to_source():
    source = Rect(0.13, 0.07, 0.21, 0.44)
    image = image_for_source(source)
    visible = Panel("x", 1, source, image=image).visible_rect()
    assert visible.x == pytest.approx(source.x)
    assert visible.y == pytest.approx(source.y)
    assert visible.w == pytest.approx(source.w)
    assert visible.h == pytest.approx(source.h)


def test_manual_spec_builds_geometry_and_metadata():
    ps = PanelSet.from_manual_spec(spec(), PAGES, title="T", author="A", language="ja")
    assert ps.reading_direction == "rtl"
    assert len(ps.pages) == 3
    assert ps.panel_count() == 2
    page = ps.page(1)
    assert [p.ordinal for p in page.panels] == [1, 2]
    for panel in page.panels:
        assert panel.window is not None
        assert panel.image is not None
        assert panel.visible_rect().x == pytest.approx(panel.source.x)
    ps.validate()
    data = json.loads(ps.to_json())
    assert data["schema"] == "panelforge.panels"
    assert data["version"] == 1
    assert data["book"]["reading_direction"] == "rtl"


def test_page_out_of_range_rejected():
    bad = {"pages": [{"page": 9, "panels": []}]}
    with pytest.raises(PanelDataError, match="archive has 3 pages"):
        PanelSet.from_manual_spec(bad, PAGES)


def test_out_of_bounds_rejected():
    bad = {
        "pages": [{"page": 2, "panels": [{"rect": [0.9, 0.9, 0.5, 0.5]}]}]
    }
    with pytest.raises(PanelDataError, match="not inside the page"):
        PanelSet.from_manual_spec(bad, PAGES)


def test_duplicate_ordinals_rejected():
    bad = {
        "pages": [
            {
                "page": 2,
                "panels": [
                    {"rect": [0.05, 0.05, 0.2, 0.2], "ordinal": 1},
                    {"rect": [0.3, 0.05, 0.2, 0.2], "ordinal": 1},
                ],
            }
        ]
    }
    with pytest.raises(PanelDataError):
        PanelSet.from_manual_spec(bad, PAGES)


def test_distorted_window_rejected():
    bad = {
        "pages": [
            {
                "page": 2,
                "panels": [
                    {
                        "rect": [0.1, 0.1, 0.4, 0.2],
                        "window": [0.0, 0.0, 0.9, 0.9],
                    }
                ],
            }
        ]
    }
    with pytest.raises(PanelDataError, match="distorted"):
        PanelSet.from_manual_spec(bad, PAGES)


def test_full_schema_round_trip():
    ps = PanelSet.from_manual_spec(spec(), PAGES, title="T")
    loaded = PanelSet.from_dict(json.loads(ps.to_json()))
    loaded.validate()
    assert loaded.panel_count() == ps.panel_count()
    assert loaded.pages[1].panels[0].source == ps.pages[1].panels[0].source


def test_viewport_expands_zoom_without_changing_source():
    source = Rect(0.20, 0.30, 0.30, 0.20)
    viewport = Rect(0.18, 0.28, 0.34, 0.26)
    panel = Panel("v", 1, source, viewport=viewport)
    panel.ensure_geometry(400, 600)
    assert panel.source == source
    assert panel.visible_rect().x == pytest.approx(viewport.x)
    assert panel.visible_rect().y == pytest.approx(viewport.y)
    assert panel.visible_rect().w == pytest.approx(viewport.w)
    assert panel.visible_rect().h == pytest.approx(viewport.h)
    win_aspect = panel.window.aspect(400, 600)
    viewport_aspect = viewport.aspect(400, 600)
    assert win_aspect == pytest.approx(viewport_aspect, rel=1e-6)


def test_viewport_must_contain_source():
    panel = Panel(
        "bad", 1, Rect(0.1, 0.1, 0.4, 0.4), viewport=Rect(0.2, 0.2, 0.5, 0.5)
    )
    with pytest.raises(PanelDataError, match="does not contain"):
        panel.ensure_geometry(400, 600)


def test_viewport_round_trips_in_json():
    ps = PanelSet.from_manual_spec(spec(), PAGES)
    ps.pages[1].panels[0].viewport = Rect(0.04, 0.04, 0.42, 0.32)
    ps.pages[1].panels[0].window = None
    ps.pages[1].panels[0].image = None
    ps.reconcile(PAGES)
    data = json.loads(ps.to_json())
    raw = data["pages"][1]["panels"][0]["viewport"]
    assert raw["x"] == pytest.approx(0.04)
    loaded = PanelSet.from_dict(data)
    assert loaded.pages[1].panels[0].viewport.x == pytest.approx(0.04)
