from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, features

from panelforge.cbz import open_archive
from panelforge.imaging import load_pages
from panelforge.pipeline import detect_panels, export


def _avif_page() -> bytes:
    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for box in [(40, 40, 280, 400), (320, 40, 560, 400), (40, 440, 560, 860)]:
        d.rectangle(box, fill=(225, 230, 240), outline=(0, 0, 0), width=4)
    out = io.BytesIO()
    im.save(out, "AVIF")
    return out.getvalue()


@pytest.mark.slow
def test_avif_pages_decode_detect_and_export(tmp_path: Path):
    if not features.check("avif"):
        pytest.skip("Pillow was built without AVIF support")
    cbz = tmp_path / "avif.cbz"
    with zipfile.ZipFile(cbz, "w") as zf:
        zf.writestr("ComicInfo.xml", "<ComicInfo><Title>AVIF Test</Title><Manga>No</Manga></ComicInfo>")
        zf.writestr("p01.avif", _avif_page())
    pages = load_pages(open_archive(cbz))
    assert len(pages) == 1
    assert pages[0].original_format == "AVIF"
    assert pages[0].encoded_format == "JPEG"
    outcome = detect_panels(cbz, detector_name="kumiko", direction="ltr")
    assert len(outcome.panel_set.pages) == 1
    out = tmp_path / "avif.kfx"
    exported = export(cbz, out, detector_name="kumiko", direction="ltr")
    assert exported.report is not None and exported.report.ok
    assert out.is_file()
