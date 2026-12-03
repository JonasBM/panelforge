from __future__ import annotations

import io

from PIL import Image, ImageDraw

from panelforge.detection.gutters import analyze
from panelforge.detection.ordering import sort_reading_order
from panelforge.models import Rect


def _grid_page() -> bytes:
    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for box in [(40, 40, 280, 400), (320, 40, 560, 400), (40, 440, 560, 860)]:
        d.rectangle(box, fill=(225, 230, 240), outline=(0, 0, 0), width=4)
        d.line([box[0] + 30, box[1] + 40, box[2] - 30, box[3] - 40], fill=(30, 30, 30), width=3)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _text_page() -> bytes:
    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    y = 20
    for row in range(30):
        x = 20
        while x < 560:
            d.rectangle([x, y, x + 9, y + 5], fill=(0, 0, 0))
            x += 14
        y += 12
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _full_page() -> bytes:
    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle([40, 40, 560, 860], fill=(180, 210, 235), outline=(0, 0, 0), width=6)
    d.ellipse([180, 260, 420, 620], fill=(240, 200, 100), outline=(40, 40, 40), width=4)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def test_gutter_grid_finds_three_panels():
    result = analyze(_grid_page())
    assert result.text_page is False
    assert len(result.panels) == 3
    rects = sorted(result.panels, key=lambda r: (round(r.y, 2), r.x))
    assert rects[0].x < 0.1 and rects[0].y < 0.1
    assert rects[1].x > 0.45
    assert rects[2].y > 0.45 and rects[2].w > 0.8


def test_text_page_is_not_sliced():
    result = analyze(_text_page())
    assert result.text_page is True
    assert result.panels == []


def test_full_page_is_one_leaf_then_caller_falls_back():
    result = analyze(_full_page())
    assert result.text_page is False
    assert len(result.panels) == 1


def test_single_panel_on_blank_page_is_flagged_for_review():
    from panelforge.detection.kumiko import _postprocess

    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle([100, 150, 500, 750], outline=(0, 0, 0), width=3)
    out = io.BytesIO()
    im.save(out, "PNG")
    result = _postprocess(
        [Rect(0.17, 0.17, 0.66, 0.66)], out.getvalue(),
        method="gutter", raw_panels=1, seconds=0.0,
    )
    assert result.kind == "full_page"
    assert "full_page_low_ink" in result.reasons


def test_reading_order_ltr_grid():
    rects = [
        Rect(0.04, 0.05, 0.33, 0.22),   # top left
        Rect(0.38, 0.05, 0.57, 0.22),   # top right
        Rect(0.04, 0.27, 0.90, 0.30),   # wide middle
        Rect(0.04, 0.57, 0.41, 0.18),   # lower left
        Rect(0.45, 0.57, 0.50, 0.40),   # lower right tall
        Rect(0.04, 0.75, 0.41, 0.22),   # bottom left
    ]
    order = sort_reading_order(rects, "ltr")
    assert order == [rects[0], rects[1], rects[2], rects[3], rects[4], rects[5]]


def test_reading_order_rtl_tall_side_panel():
    left = Rect(0.05, 0.04, 0.27, 0.92)
    middle_top = Rect(0.33, 0.04, 0.31, 0.46)
    middle_bottom = Rect(0.33, 0.50, 0.31, 0.46)
    right = Rect(0.64, 0.04, 0.31, 0.92)
    order = sort_reading_order([left, middle_top, middle_bottom, right], "rtl")
    assert order == [right, middle_top, middle_bottom, left]


def test_reading_order_rtl_t_junction_does_not_interleave_rows():
    top_right = Rect(0.446, 0.0, 0.554, 0.403)
    top_left_upper = Rect(0.066, 0.0, 0.380, 0.238)
    top_left_lower = Rect(0.066, 0.238, 0.380, 0.166)
    middle = Rect(0.066, 0.406, 0.934, 0.151)
    bottom_right = Rect(0.649, 0.560, 0.351, 0.400)
    bottom_left_upper = Rect(0.066, 0.560, 0.583, 0.186)
    bottom_left_lower_right = Rect(0.342, 0.748, 0.307, 0.211)
    bottom_left_lower_left = Rect(0.066, 0.748, 0.276, 0.211)
    panels = [
        top_right, top_left_upper, top_left_lower, middle,
        bottom_right, bottom_left_upper, bottom_left_lower_right,
        bottom_left_lower_left,
    ]
    order = sort_reading_order(panels, "rtl")
    assert order == [
        top_right, top_left_upper, top_left_lower, middle,
        bottom_right, bottom_left_upper, bottom_left_lower_right,
        bottom_left_lower_left,
    ]
