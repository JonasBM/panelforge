from __future__ import annotations

import numpy as np

from panelforge.detection.hybrid import _merge_narrow_model_fragments
from panelforge.detection.kumiko import _anomalies
from panelforge.detection.viewport import viewports_for_panels
from panelforge.models import Rect


def test_wide_short_panel_is_not_a_sliver():
    # HxH 0391 p12 has a full-width 7.7%-high strip. Normalised w/h alone
    # looks like a sliver; display aspect is 8.4:1, not >10:1.
    strip = Rect(0.0, 0.388, 0.946, 0.077)
    assert "sliver" not in _anomalies([strip], page_aspect=784 / 1145)


def test_narrow_model_fragments_merge_into_one_panel():
    panels = [
        Rect(0.0, 0.634, 0.066, 0.364),
        Rect(0.074, 0.629, 0.054, 0.369),
        Rect(0.139, 0.626, 0.380, 0.374),
        Rect(0.530, 0.624, 0.391, 0.318),
    ]
    merged, decisions = _merge_narrow_model_fragments(panels, [])
    assert len(decisions) == 1
    assert len(merged) == 2
    left = next(box for box in merged if box.x <= 0.001)
    assert left.right >= 0.518


def test_narrow_panel_with_text_is_not_merged():
    panels = [
        Rect(0.0, 0.30, 0.066, 0.36),
        Rect(0.139, 0.30, 0.380, 0.36),
    ]
    text = [{"x": 0.01, "y": 0.35, "w": 0.04, "h": 0.05}]
    merged, decisions = _merge_narrow_model_fragments(panels, text)
    assert decisions == []
    assert len(merged) == 2


def test_crossing_text_expands_both_adjacent_viewports():
    panels = [Rect(0.02, 0.10, 0.42, 0.60), Rect(0.56, 0.10, 0.42, 0.60)]
    # Text box straddles the gap, as a balloon crossing a panel boundary does.
    text = [{"x": 0.42, "y": 0.25, "w": 0.16, "h": 0.10, "confidence": 0.9}]
    viewports, associations = viewports_for_panels(panels, text)
    assert [a["assigned_panels"] for a in associations] == [[1, 2]]
    for result in viewports:
        assert result.expanded
        viewport = result.viewport
        assert viewport.x <= 0.42
        assert viewport.right >= 0.58


def test_unrelated_text_does_not_expand_panel():
    panels = [Rect(0.05, 0.05, 0.30, 0.30)]
    text = [{"x": 0.80, "y": 0.80, "w": 0.05, "h": 0.05, "confidence": 0.9}]
    viewports, associations = viewports_for_panels(panels, text)
    assert associations[0]["assigned_panels"] == []
    assert not viewports[0].expanded


def test_splits_model_panel_around_supported_narrow_cv_inset():
    from PIL import Image, ImageDraw

    from panelforge.detection.hybrid import _split_contained_cv

    im = Image.new("L", (800, 1200), 255)
    draw = ImageDraw.Draw(im)
    draw.rectangle((350, 760, 545, 1180), outline=0, width=5)
    draw.rectangle((360, 770, 535, 1170), fill=210)
    gray = np.asarray(im)
    parent = Rect(0.43, 0.63, 0.56, 0.36)
    candidate = Rect(0.44, 0.64, 0.24, 0.35)
    text = [{"x": 0.46, "y": 0.70, "w": 0.05, "h": 0.05}]
    pieces, decisions = _split_contained_cv([parent], [candidate], gray, text)
    assert decisions, "expected the supported inset to split the model panel"
    assert len(pieces) >= 2
    assert any(piece.right > candidate.right for piece in pieces)


def test_balloon_candidate_is_rejected():
    from PIL import Image, ImageDraw

    from panelforge.detection.hybrid import _balloon_coverage

    im = Image.new("L", (800, 1200), 255)
    draw = ImageDraw.Draw(im)
    draw.rectangle((150, 960, 300, 1080), outline=0, width=4)
    draw.text((190, 1000), "TEXT", fill=0)
    gray = np.asarray(im)
    candidate = Rect(0.18, 0.78, 0.22, 0.15)
    text = [{"x": 0.22, "y": 0.83, "w": 0.08, "h": 0.04}]
    assert _balloon_coverage(candidate, text, gray) >= 0.45


def test_addition_splits_parent_without_overlap():
    from PIL import Image, ImageDraw

    from panelforge.detection.hybrid import _split_parent_for_addition

    im = Image.new("L", (800, 1200), 255)
    draw = ImageDraw.Draw(im)
    draw.rectangle((40, 40, 760, 1160), outline=0, width=5)
    draw.rectangle((40, 900, 760, 920), outline=0, width=3)
    gray = np.asarray(im)
    parent = Rect(0.05, 0.05, 0.90, 0.90)
    strip = Rect(0.05, 0.75, 0.90, 0.10)
    adjusted, pieces = _split_parent_for_addition(parent, strip, gray)
    assert adjusted == strip
    assert pieces
    for piece in pieces:
        assert piece.bottom <= strip.y + 1e-6 or piece.y >= strip.bottom - 1e-6


def test_light_boundary_requires_a_white_gutter():
    from panelforge.detection.hybrid import _light_boundary

    gray = np.full((400, 400), 80, dtype=np.uint8)
    assert _light_boundary(
        gray, vertical=True, coordinate=0.5, span0=0.0, span1=1.0
    ) < 0.10
    gray[:, 180:220] = 255
    gray[:, 195:205] = 0
    assert _light_boundary(
        gray, vertical=True, coordinate=0.5, span0=0.0, span1=1.0
    ) >= 0.60


def test_unsupported_full_width_division_is_merged():
    from panelforge.detection.hybrid import _merge_unsupported_stacked

    gray = np.full((400, 400), 200, dtype=np.uint8)
    gray[164:172, :] = 20  # continuous art line at the shared boundary
    first = Rect(0.02, 0.10, 0.90, 0.32)
    second = Rect(0.02, 0.42, 0.90, 0.30)
    merged, decisions = _merge_unsupported_stacked([first, second], gray)
    assert decisions
    assert len(merged) == 1
    gray[164:172, :] = 255
    merged, decisions = _merge_unsupported_stacked([first, second], gray)
    assert not decisions
    assert len(merged) == 2


def test_dialogue_report_distinguishes_balloon_and_sfx():
    from panelforge.detection.multipass import _dialogue_report

    gray = np.full((400, 400), 255, dtype=np.uint8)
    source = Rect(0.05, 0.05, 0.90, 0.90)
    viewport = Rect(0.03, 0.03, 0.94, 0.94)
    text = [
        {"x": 0.20, "y": 0.20, "w": 0.10, "h": 0.05},  # inside the panel
        {"x": 0.40, "y": 0.40, "w": 0.02, "h": 0.01},  # tiny SFX
        {"x": 0.90, "y": 0.96, "w": 0.06, "h": 0.03},  # bottom banner
    ]
    report = _dialogue_report(text, [source], [viewport], gray)
    statuses = [row["status"] for row in report["texts"]]
    assert statuses[0] == "contained"
    assert statuses[1] == "small_or_sfx"
    assert statuses[2] == "banner_or_title"
    assert report["uncovered"] == 0


def test_large_continuous_split_without_text_is_rejected():
    from PIL import Image, ImageDraw

    from panelforge.detection.hybrid import _split_contained_cv

    im = Image.new("L", (800, 1200), 240)
    draw = ImageDraw.Draw(im)
    # A white internal band in otherwise continuous artwork, with no text.
    draw.rectangle((0, 700, 800, 760), fill=255)
    draw.line((0, 700, 800, 700), fill=0, width=4)
    draw.line((0, 760, 800, 760), fill=0, width=4)
    gray = np.asarray(im)
    parent = Rect(0.05, 0.10, 0.90, 0.80)
    candidate = Rect(0.05, 0.58, 0.42, 0.30)
    pieces, decisions = _split_contained_cv([parent], [candidate], gray, [])
    assert not decisions
    assert pieces == [parent]


def test_thin_text_panel_is_retained_but_banner_is_not():
    from panelforge.detection.hybrid import _drop_unsupported_thin

    gray = np.full((1000, 800), 220, dtype=np.uint8)
    text = [{"x": 0.20, "y": 0.50, "w": 0.20, "h": 0.03}]
    middle = Rect(0.10, 0.48, 0.50, 0.04)
    banner = Rect(0.20, 0.96, 0.50, 0.03)
    kept, decisions = _drop_unsupported_thin([middle, banner], gray, text)
    assert middle in kept
    assert banner not in kept
    assert any(d["action"] == "remove_unsupported_thin" for d in decisions)
