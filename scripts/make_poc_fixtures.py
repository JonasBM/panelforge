#!/usr/bin/env python3
"""Generate the original synthetic pages and two Phase-1 PoC books.

The art is deliberately plain: every panel carries its reading-order number in
large type. If the Kindle follows the printed numbers, it is following the
publisher-defined regions; a quadrant-based virtual-panel view would produce a
different sequence and would not zoom to the exact rectangles.

Outputs (under artifacts/poc/ by default):

* PoC-Western.cbz / PoC-Manga.cbz
* PoC-Western.panels.json / PoC-Manga.panels.json
* build/<direction>/pages/*.png (intermediate, useful for review)

No copyrighted material is used. Run from anywhere:

    python scripts/make_poc_fixtures.py
"""

from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1264, 1680
SPREAD_W, SPREAD_H = 2528, 1680
BG = (246, 243, 232)
INK = (20, 20, 24)
RED = (196, 44, 44)
BLUE = (40, 72, 150)
GREEN = (38, 122, 76)

Color = tuple[int, int, int]


def font(size: int):
    for path in (
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def new_page(w: int = W, h: int = H) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    im = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(im)
    draw.rectangle([0, 0, w - 1, h - 1], outline=INK, width=6)
    return im, draw


def draw_panel(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    number: int,
    label: str,
    color: Color,
    fill: Color,
    *,
    num_size: int = 120,
    label_size: int = 42,
) -> None:
    x0, y0, x1, y1 = box
    draw.rectangle(box, fill=fill, outline=color, width=14)
    draw.rectangle([x0 + 18, y0 + 18, x0 + 120, y0 + 44], fill=color)
    text = str(number)
    f = font(num_size)
    bb = draw.textbbox((0, 0), text, font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    draw.text((cx - tw / 2 - bb[0], cy - th / 2 - bb[1]), text, font=f, fill=color)
    lf = font(label_size)
    lb = draw.textbbox((0, 0), label, font=lf)
    draw.text((cx - (lb[2] - lb[0]) / 2 - lb[0], y1 - 66), label, font=lf, fill=color)


# Panel definitions: (name, box, colour, fill). Boxes are pixel coordinates.
P02 = {
    "A": ((70, 80, 760, 760), BLUE, (226, 236, 255), "top-left wide"),
    "B": ((800, 80, 1194, 900), RED, (255, 230, 230), "top-right tall"),
    "C": ((70, 800, 430, 1160), GREEN, (226, 246, 234), "lower-left small"),
    "D": ((70, 1200, 1194, 1600), INK, (240, 240, 240), "wide bottom"),
}
P03 = {
    "L": ((70, 70, 400, 1610), INK, (240, 240, 240), "left tall"),
    "M": ((430, 70, 790, 820), BLUE, (226, 236, 255), "middle top"),
    "N": ((430, 860, 790, 1610), GREEN, (226, 246, 234), "middle bottom"),
    "R": ((820, 70, 1194, 1610), RED, (255, 230, 230), "right tall"),
}
P05 = {
    "bg": ((90, 100, 1174, 1100), BLUE, (222, 232, 250), "background"),
    "inset": ((620, 760, 1130, 1440), RED, (255, 226, 226), "overlapping inset"),
    "irregular": ((90, 1120, 560, 1580), GREEN, (226, 246, 234), "irregular"),
}
P06 = {
    "LT": ((80, 90, 1180, 800), BLUE, (226, 236, 255), "left top"),
    "LB": ((80, 850, 1180, 1590), GREEN, (226, 246, 234), "left bottom"),
    "R": ((1350, 90, 2450, 1590), RED, (255, 230, 230), "right page"),
}
P07 = {
    "P": ((150, 200, 1114, 1480), RED, (255, 235, 235), "final panel"),
}

ORDERS = {
    "ltr": {
        2: ["A", "B", "C", "D"],
        3: ["L", "M", "N", "R"],
        5: ["bg", "inset", "irregular"],
        6: ["LT", "LB", "R"],
        7: ["P"],
    },
    "rtl": {
        2: ["B", "A", "D", "C"],
        3: ["R", "M", "N", "L"],
        5: ["inset", "bg", "irregular"],
        6: ["R", "LT", "LB"],
        7: ["P"],
    },
}
LAYOUTS = {2: P02, 3: P03, 5: P05, 6: P06, 7: P07}
SIZES = {1: (W, H), 2: (W, H), 3: (W, H), 4: (W, H), 5: (W, H), 6: (SPREAD_W, SPREAD_H), 7: (W, H)}


def rects(direction: str, page: int) -> list[tuple[str, tuple[float, float, float, float]]]:
    layout, order = LAYOUTS[page], ORDERS[direction][page]
    pw, ph = SIZES[page]
    out = []
    for name in order:
        (x0, y0, x1, y1), _color, _fill, _label = layout[name]
        out.append((name, (x0 / pw, y0 / ph, (x1 - x0) / pw, (y1 - y0) / ph)))
    return out


def make_pages(direction: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    im, d = new_page()
    d.text((110, 280), "PANELFORGE", font=font(118), fill=INK)
    d.text((110, 430), "GUIDED VIEW PoC", font=font(74), fill=RED)
    d.text((110, 570), "Synthetic test book", font=font(58), fill=INK)
    d.text((110, 680), f"{direction.upper()} reading direction", font=font(52), fill=BLUE)
    d.text((110, 780), "Every panel is numbered in", font=font(40), fill=INK)
    d.text((110, 835), "the intended reading order.", font=font(40), fill=INK)
    d.text((110, 920), "The Kindle should zoom to", font=font(40), fill=INK)
    d.text((110, 975), "each box in that order.", font=font(40), fill=INK)
    d.rectangle([110, 1080, 1154, 1540], outline=BLUE, width=12)
    d.text((190, 1230), "FULL PAGE", font=font(92), fill=BLUE)
    d.text((190, 1350), "no panels on this page", font=font(52), fill=BLUE)
    im.save(out_dir / "p01.png")

    for page in (2, 3, 5):
        im, d = new_page()
        layout = LAYOUTS[page]
        for ordinal, name in enumerate(ORDERS[direction][page], start=1):
            box, color, fill, label = layout[name]
            draw_panel(d, box, ordinal, label, color, fill)
        im.save(out_dir / f"p{page:02d}.png")

    im, d = new_page()
    d.rectangle([60, 60, 1204, 1620], fill=(214, 226, 240), outline=INK, width=10)
    d.ellipse([300, 400, 964, 1064], fill=(250, 214, 120), outline=RED, width=12)
    d.text((420, 640), "FULL", font=font(148), fill=INK)
    d.text((420, 810), "PAGE", font=font(148), fill=INK)
    d.text((300, 1200), "no guided panels", font=font(62), fill=BLUE)
    im.save(out_dir / "p04.png")

    im, d = new_page(SPREAD_W, SPREAD_H)
    d.rectangle([0, 0, SPREAD_W - 1, SPREAD_H - 1], outline=INK, width=8)
    d.line([SPREAD_W // 2, 0, SPREAD_W // 2, SPREAD_H], fill=(120, 120, 120), width=6)
    for ordinal, name in enumerate(ORDERS[direction][6], start=1):
        box, color, fill, label = P06[name]
        draw_panel(d, box, ordinal, label, color, fill, num_size=110)
    d.text((1200, 110), "DOUBLE-PAGE SPREAD", font=font(60), fill=INK)
    im.save(out_dir / "p06.png")

    im, d = new_page()
    for ordinal, name in enumerate(ORDERS[direction][7], start=1):
        box, color, fill, label = P07[name]
        draw_panel(d, box, ordinal, label, color, fill)
    d.text((200, 1520), "END OF TEST BOOK", font=font(54), fill=INK)
    im.save(out_dir / "p07.png")


def comicinfo(direction: str) -> str:
    title = "PanelForge PoC Western" if direction == "ltr" else "PanelForge PoC Manga"
    manga = "No" if direction == "ltr" else "YesAndRightToLeft"
    return f'''<?xml version="1.0" encoding="utf-8"?>
<ComicInfo xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <Title>{title}</Title>
  <Series>PanelForge PoC</Series>
  <Number>1</Number>
  <Writer>PanelForge</Writer>
  <Publisher>PanelForge</Publisher>
  <LanguageISO>en</LanguageISO>
  <Manga>{manga}</Manga>
  <PageCount>7</PageCount>
  <Summary>Synthetic numbered panels for native Kindle Guided View validation.</Summary>
</ComicInfo>
'''


def panel_spec(direction: str) -> dict:
    pages = []
    for page in (2, 3, 5, 6, 7):
        panels = []
        for ordinal, (name, (x, y, w, h)) in enumerate(rects(direction, page), start=1):
            panels.append(
                {
                    "id": f"p{page:02d}-{name}",
                    "ordinal": ordinal,
                    "rect": [round(x, 6), round(y, 6), round(w, 6), round(h, 6)],
                    "label": LAYOUTS[page][name][3],
                }
            )
        pages.append({"page": page, "panels": panels})
    return {"reading_direction": direction, "pages": pages}


def build_archive(direction: str, pages_dir: Path, out_cbz: Path) -> None:
    with zipfile.ZipFile(out_cbz, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ComicInfo.xml", comicinfo(direction))
        for i in range(1, 8):
            zf.write(pages_dir / f"p{i:02d}.png", f"p{i:02d}.png")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "artifacts" / "poc")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)

    for direction, name in (("ltr", "PoC-Western"), ("rtl", "PoC-Manga")):
        pages_dir = out / "build" / direction / "pages"
        make_pages(direction, pages_dir)
        cbz = out / f"{name}.cbz"
        build_archive(direction, pages_dir, cbz)
        spec = out / f"{name}.panels.json"
        spec.write_text(json.dumps(panel_spec(direction), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {cbz}")
        print(f"wrote {spec}")


if __name__ == "__main__":
    main()
