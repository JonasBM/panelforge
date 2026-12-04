from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from panelforge.cbz import open_archive
from panelforge.cli import main
from panelforge.detection.kumiko import KumikoDetector
from panelforge.errors import EXIT_OK
from panelforge.imaging import load_pages
from panelforge.pipeline import detect_panels, export


def _grid() -> bytes:
    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for box in [(40, 40, 280, 400), (320, 40, 560, 400), (40, 440, 560, 860)]:
        d.rectangle(box, fill=(225, 230, 240), outline=(0, 0, 0), width=4)
        d.line([box[0] + 30, box[1] + 40, box[2] - 30, box[3] - 40], fill=(30, 30, 30), width=3)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _credits() -> bytes:
    im = Image.new("RGB", (600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    y = 20
    for _row in range(30):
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


def _archive(tmp_path: Path) -> Path:
    path = tmp_path / "auto.cbz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ComicInfo.xml",
                    "<ComicInfo><Title>Auto Test</Title><Manga>No</Manga></ComicInfo>")
        zf.writestr("p01.png", _credits())
        zf.writestr("p02.png", _grid())
        zf.writestr("p03.png", _full_page())
    return path


@pytest.mark.slow
def test_auto_detect_and_export(tmp_path):
    cbz = _archive(tmp_path)
    outcome = detect_panels(cbz, detector_name="kumiko", direction="ltr")
    pages = outcome.panel_set.pages
    assert len(pages) == 3
    assert pages[0].panels == [] and pages[0].review_required is False
    assert pages[0].review_reasons == ["text_page"]
    assert len(pages[1].panels) == 3
    assert pages[2].panels == []
    assert outcome.stats.get("full_page_pages") == [1, 3]

    out = tmp_path / "auto.kfx"
    exported = export(cbz, out, detector_name="kumiko", direction="ltr")
    assert exported.result.panel_count == 3
    assert exported.report is not None and exported.report.ok
    assert out.is_file()


@pytest.mark.slow
def test_detector_reports_page_level_progress(tmp_path):
    cbz = _archive(tmp_path)
    pages = load_pages(open_archive(cbz))
    events = []
    KumikoDetector().detect(
        pages, direction="ltr", metadata={"title": "progress"},
        progress=lambda index, total, message: events.append(
            (index, total, message)
        ),
    )
    assert [event[0] for event in events] == [1, 2, 3]
    assert all(event[1] == 3 for event in events)
    assert "detecting page 2/3" in events[1][2]


@pytest.mark.slow
def test_adaptive_framing_is_source_tight_and_legacy_keeps_context(tmp_path):
    cbz = _archive(tmp_path)
    adaptive = detect_panels(
        cbz, detector_name="kumiko", direction="ltr", framing="adaptive"
    )
    page = adaptive.panel_set.pages[1]
    assert page.panels
    assert all(panel.viewport in {None, panel.source} for panel in page.panels)
    assert adaptive.stats["framing"]["policy"] == "adaptive"
    assert adaptive.stats["framing"]["window_margin"] == 0.0

    legacy = detect_panels(
        cbz, detector_name="kumiko", direction="ltr", framing="legacy"
    )
    legacy_page = legacy.panel_set.pages[1]
    assert legacy_page.panels
    assert all(panel.viewport is not None for panel in legacy_page.panels)
    assert legacy.stats["framing"]["policy"] == "legacy"


@pytest.mark.slow
def test_detect_cli_previews_and_report(tmp_path, capsys):
    cbz = _archive(tmp_path)
    output = tmp_path / "panels.json"
    previews = tmp_path / "previews"
    report = tmp_path / "report.json"
    code = main([
        "detect", str(cbz), "--detector", "kumiko", "--output", str(output),
        "--previews", str(previews), "--report", str(report), "--json",
    ])
    assert code == EXIT_OK
    assert output.is_file() and report.is_file()
    assert len(list(previews.glob("*.png"))) == 3
    import json

    data = json.loads(output.read_text())
    assert sum(len(p["panels"]) for p in data["pages"]) == 3
