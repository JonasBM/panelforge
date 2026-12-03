from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from panelforge.detection.refine import merge_small_fragments, refine_boxes
from panelforge.models import Rect


def _page(width: int = 900, height: int = 1200) -> Image.Image:
    return Image.new("L", (width, height), 255)


def _panel(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    draw.rectangle(box, fill=205, outline=0, width=7)
    for y in range(y0 + 30, y1 - 20, 35):
        draw.line([(x0 + 20, y), (x1 - 20, y - 8)], fill=0, width=3)
    for x in range(x0 + 40, x1 - 30, 60):
        draw.line([(x, y0 + 20), (x - 10, y1 - 20)], fill=40, width=2)


def _boxes(rects) -> list[tuple[float, float, float, float]]:
    return [(round(r.x, 3), round(r.y, 3), round(r.w, 3), round(r.h, 3)) for r in rects]


def test_refines_side_by_side_panels_with_thin_white_gutter():
    im = _page()
    draw = ImageDraw.Draw(im)
    _panel(draw, (60, 60, 440, 500))
    _panel(draw, (444, 60, 840, 500))
    refined, blocked = refine_boxes(
        np.asarray(im), [Rect(60 / 900, 60 / 1200, 780 / 900, 440 / 1200)]
    )
    assert len(refined) == 2
    assert blocked == 0
    assert refined[0].right <= refined[1].x + 0.01


def test_refines_bridged_gutter_interrupted_by_balloon():
    im = _page()
    draw = ImageDraw.Draw(im)
    _panel(draw, (60, 60, 440, 600))
    _panel(draw, (456, 60, 840, 600))
    draw.ellipse((348, 200, 548, 400), fill=255, outline=0, width=8)
    refined, _ = refine_boxes(
        np.asarray(im), [Rect(60 / 900, 60 / 1200, 780 / 900, 540 / 1200)]
    )
    assert len(refined) == 2
    assert refined[0].right <= refined[1].x + 0.01


def test_refines_tall_right_panel_and_stacked_left_panels():
    im = _page()
    draw = ImageDraw.Draw(im)
    for y0, y1 in ((40, 220), (230, 410), (420, 600)):
        _panel(draw, (40, y0, 430, y1))
    _panel(draw, (450, 40, 860, 600))
    refined, _ = refine_boxes(
        np.asarray(im), [Rect(40 / 900, 40 / 1200, 820 / 900, 560 / 1200)]
    )
    assert len(refined) == 4
    right = [r for r in refined if r.x > 0.45]
    left = [r for r in refined if r.x < 0.45]
    assert len(right) == 1 and len(left) == 3
    assert right[0].h > max(r.h for r in left) * 2.5


def test_refines_t_junction_bottom_row():
    im = _page()
    draw = ImageDraw.Draw(im)
    _panel(draw, (40, 40, 430, 280))
    _panel(draw, (40, 292, 430, 560))
    _panel(draw, (442, 40, 860, 560))
    refined, _ = refine_boxes(
        np.asarray(im), [Rect(40 / 900, 40 / 1200, 820 / 900, 520 / 1200)]
    )
    assert len(refined) == 3


def test_single_panel_with_internal_art_is_not_split():
    im = _page()
    draw = ImageDraw.Draw(im)
    _panel(draw, (60, 60, 840, 560))
    draw.rectangle((380, 100, 420, 520), fill=190, outline=0, width=3)
    refined, _ = refine_boxes(
        np.asarray(im), [Rect(60 / 900, 60 / 1200, 780 / 900, 500 / 1200)]
    )
    assert len(refined) == 1


def test_merge_small_fragment_into_adjacent_panel():
    panels = [Rect(0.05, 0.05, 0.80, 0.50), Rect(0.05, 0.56, 0.05, 0.02)]
    merged, count = merge_small_fragments(panels)
    assert len(merged) == 1
    assert count == 1
    assert merged[0].area > panels[0].area


def test_borderless_splash_is_not_split():
    im = _page()
    draw = ImageDraw.Draw(im)
    # Two figures on a white background, no panel frames.
    draw.ellipse((100, 150, 380, 900), fill=170)
    draw.ellipse((520, 150, 800, 900), fill=170)
    draw.ellipse((380, 300, 520, 700), fill=255)
    refined, blocked = refine_boxes(
        np.asarray(im), [Rect(0.02, 0.02, 0.96, 0.96)]
    )
    assert len(refined) == 1
    assert blocked == 0
