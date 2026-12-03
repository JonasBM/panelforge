from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

PANEL_SPEC = {
    "reading_direction": "ltr",
    "pages": [
        {
            "page": 2,
            "panels": [
                {"id": "p2-a", "ordinal": 1, "rect": [0.05, 0.05, 0.45, 0.30]},
                {"id": "p2-b", "ordinal": 2, "rect": [0.55, 0.05, 0.40, 0.60]},
                {"id": "p2-c", "ordinal": 3, "rect": [0.05, 0.40, 0.40, 0.55]},
            ],
        },
        {"page": 3, "panels": []},
    ],
}


def _page(width: int, height: int, color: tuple[int, int, int]) -> Image.Image:
    im = Image.new("RGB", (width, height), (245, 245, 240))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, width - 1, height - 1], outline=(20, 20, 20), width=4)
    d.rectangle([0, 0, width // 2, height // 2], fill=color)
    return im


def make_archive(
    tmp_path: Path,
    *,
    name: str = "test.cbz",
    direction: str = "ltr",
    pages: int = 3,
    width: int = 400,
    height: int = 600,
    comicinfo: bool = True,
) -> Path:
    path = tmp_path / name
    colors = [(220, 230, 250), (255, 225, 225), (225, 245, 230), (240, 240, 200)]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        if comicinfo:
            manga = "No" if direction == "ltr" else "YesAndRightToLeft"
            zf.writestr(
                "ComicInfo.xml",
                f"""<?xml version="1.0" encoding="utf-8"?>
<ComicInfo><Title>Test Book</Title><Writer>Test Author</Writer>
<Publisher>Test Press</Publisher><LanguageISO>en</LanguageISO>
<Manga>{manga}</Manga><PageCount>{pages}</PageCount></ComicInfo>""",
            )
        for i in range(pages):
            im = _page(width, height, colors[i % len(colors)])
            buf = tmp_path / f"_p{i:02d}.png"
            im.save(buf)
            zf.write(buf, f"p{i:02d}.png")
            buf.unlink()
        zf.writestr("notes.txt", "not a page")
    return path


def write_spec(tmp_path: Path, spec: dict | None = None, name: str = "panels.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(spec or PANEL_SPEC), encoding="utf-8")
    return path


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    return make_archive(tmp_path)


@pytest.fixture
def panel_spec(tmp_path: Path) -> Path:
    return write_spec(tmp_path)
