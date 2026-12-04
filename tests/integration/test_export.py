from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from panelforge.errors import PanelDataError
from panelforge.pipeline import build_panel_set, export, validate_output
from panelforge.validation import validate_kfx
from tests.conftest import make_archive


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.slow
def test_ltr_export_contains_real_panels(tmp_path, archive, panel_spec):
    before = _sha(archive)
    out = tmp_path / "out.kfx"
    outcome = export(archive, out, panels_path=panel_spec)
    assert out.is_file() and out.stat().st_size > 10_000
    assert outcome.result.panel_count == 3
    assert outcome.result.page_count == 3
    assert outcome.result.direction == "ltr"
    assert outcome.report is not None and outcome.report.ok
    assert outcome.report.pages == 3
    assert outcome.report.panels == 3
    assert outcome.report.direction == "ltr"
    assert outcome.report.publisher_panels_declared is True
    assert _sha(archive) == before


@pytest.mark.slow
def test_validation_can_return_parsed_kfx_geometry(tmp_path, archive, panel_spec):
    out = tmp_path / "geometry.kfx"
    outcome = export(archive, out, panels_path=panel_spec)
    assert outcome.report is not None and outcome.report.ok
    expected, _, _ = build_panel_set(archive, panels_path=panel_spec)
    report = validate_kfx(out, expected, include_geometry=True)
    assert report.ok
    assert len(report.geometry) == 3
    assert sum(len(page) for page in report.geometry) == 3
    first = report.geometry[1][0]
    assert set(first) >= {"ordinal", "source", "visible", "window", "image"}
    data = report.to_dict()
    assert data["geometry"][1][0]["ordinal"] == 1


@pytest.mark.slow
def test_rtl_export_has_rtl_document_direction(tmp_path, panel_spec):
    archive = make_archive(tmp_path, name="manga.cbz", direction="rtl")
    out = tmp_path / "manga.kfx"
    outcome = export(archive, out, panels_path=panel_spec)
    assert outcome.result.direction == "rtl"
    assert outcome.report is not None and outcome.report.ok
    assert outcome.report.direction == "rtl"
    # The panel ordinals are the caller's, independent of page direction.
    panel_set, _, _ = build_panel_set(archive, panels_path=panel_spec)
    assert [p.ordinal for p in panel_set.page(1).panels] == [1, 2, 3]


@pytest.mark.slow
def test_manual_export_writes_opf_metadata_and_source_cover(tmp_path, archive, panel_spec):
    from defusedxml import ElementTree as SafeET

    out = tmp_path / "sidecars.kfx"
    export(archive, out, panels_path=panel_spec)
    opf = out.with_suffix(".opf")
    cover = out.with_name(out.stem + ".cover.png")
    metadata = out.with_name(out.stem + ".metadata.json")
    assert opf.is_file() and cover.is_file() and metadata.is_file()
    root = SafeET.fromstring(opf.read_bytes())
    assert root.tag.endswith("package")
    text = opf.read_text()
    assert "Test Book" in text and "Test Author" in text
    assert "cover-image" in text
    with zipfile.ZipFile(archive) as zf:
        assert cover.read_bytes() == zf.read("p00.png")
    assert out.read_bytes()[:4] == b"CONT"


@pytest.mark.slow
def test_full_page_fallback_is_explicit(tmp_path, archive):
    out = tmp_path / "fallback.kfx"
    outcome = export(archive, out, detector_name="full-page")
    assert outcome.result.panel_count == 0
    assert any("full-page" in w for w in outcome.warnings)
    assert outcome.report is not None and outcome.report.ok


@pytest.mark.slow
def test_validate_output_compares_expected_panels(tmp_path, archive, panel_spec):
    out = tmp_path / "x.kfx"
    export(archive, out, panels_path=panel_spec)
    report = validate_output(out, panels_path=panel_spec, input_path=archive)
    assert report.ok, report.errors
    assert report.panels == 3


def test_geometry_is_consistent(tmp_path, archive, panel_spec):
    panel_set, _, _ = build_panel_set(archive, panels_path=panel_spec)
    for page in panel_set.pages:
        for panel in page.panels:
            assert panel.window is not None and panel.image is not None
            src = panel.source.aspect(page.width, page.height)
            win = panel.window.aspect(page.width, page.height)
            assert abs(src - win) / src < 1e-3
            visible = panel.visible_rect()
            assert abs(visible.x - panel.source.x) < 1e-3
            assert abs(visible.w - panel.source.w) < 1e-3


def test_spread_page_is_preserved(tmp_path):
    path = tmp_path / "spread.cbz"
    normal = Image.new("RGB", (400, 600), (250, 250, 250))
    wide = Image.new("RGB", (900, 600), (240, 240, 240))
    with zipfile.ZipFile(path, "w") as zf:
        for name, im in (("p01.png", normal), ("p02.png", wide), ("p03.png", normal)):
            buf = tmp_path / name
            im.save(buf)
            zf.write(buf, name)
    spec = tmp_path / "spread.json"
    spec.write_text(
        '{"reading_direction":"ltr","pages":[{"page":2,'
        '"panels":[{"rect":[0.1,0.1,0.3,0.3]},{"rect":[0.5,0.1,0.3,0.3]}]}]}'
    )
    panel_set, _, _ = build_panel_set(path, panels_path=spec)
    assert panel_set.page(1).is_spread is True
    assert panel_set.page(0).is_spread is False


@pytest.mark.slow
def test_bad_panels_are_rejected_before_export(tmp_path, archive):
    bad = tmp_path / "bad.json"
    bad.write_text('{"pages":[{"page":1,"panels":[{"rect":[0.9,0.9,0.5,0.5]}]}]}')
    with pytest.raises(PanelDataError):
        export(archive, tmp_path / "bad.kfx", panels_path=bad)


def _kfx_cover(path: Path):
    from panelforge.exporters.kfx import _install_calibre_stub

    _install_calibre_stub()
    from panelforge._vendor.kfxlib import YJ_Book

    book = YJ_Book(str(path))
    book.decode_book(set_approximate_pages=-1)
    return book


@pytest.mark.slow
def test_explicit_cover_page_is_embedded_and_flat_metadata_kept(tmp_path, archive, panel_spec):
    out = tmp_path / "cover.kfx"
    outcome = export(archive, out, panels_path=panel_spec, cover_page=2)
    assert outcome.result.page_count == 3  # cover does not remove the first page
    book = _kfx_cover(out)
    assert book.get_metadata_value("cover_image") is not None
    cover = book.get_cover_image_data()
    assert cover is not None
    flat = book.fragments.get("$258")
    assert flat is not None and "$424" in {str(k) for k in flat.value}
    assert book.cde_type == "PDOC"
    assert "$224" in {str(k) for k in flat.value}
    cover_fragment = book.fragments.get(ftype="$164", fid=book.get_metadata_value("cover_image"))
    assert "$214" in {str(k) for k in cover_fragment.value}
    thumb_fragment = book.fragments.get(ftype="$164", fid=cover_fragment.value["$214"])
    thumb_media = book.fragments.get(ftype="$417", fid=thumb_fragment.value["$165"])
    assert thumb_media is not None and len(thumb_media.value.tobytes()) > 1000
    assert outcome.result.exporter_version == "panelforge-kfx-v3-rc4"
    im = Image.open(__import__("io").BytesIO(cover[1])).convert("RGB")
    r, g, b = im.getpixel((im.width // 4, im.height // 4))
    assert r > b and r > g  # fixture page 2 is pink/red, page 1 is blue


@pytest.mark.slow
def test_png_source_pages_are_preserved_byte_for_byte(tmp_path, archive, panel_spec):
    import zipfile

    out = tmp_path / "lossless.kfx"
    export(archive, out, panels_path=panel_spec)
    with zipfile.ZipFile(archive) as zf:
        source = zf.read("p00.png")
    book = _kfx_cover(out)
    raws = {bytes(fragment.value) for fragment in book.fragments.get_all("$417")}
    assert source in raws


@pytest.mark.slow
def test_pdoc_identifiers_are_stable_and_cover_thumbnail_is_embedded(tmp_path, archive, panel_spec):
    outputs = []
    for index in (1, 2):
        out = tmp_path / f"stable-{index}.kfx"
        export(archive, out, panels_path=panel_spec)
        outputs.append(out)
    books = [_kfx_cover(path) for path in outputs]
    asins = [str(book.fragments.get("$258").value["$224"]) for book in books]
    assert asins[0] == asins[1]
    for book in books:
        assert book.cde_type == "PDOC"
        cover = book.fragments.get(ftype="$164", fid=book.get_metadata_value("cover_image"))
        assert "$214" in {str(k) for k in cover.value}
        thumb = book.fragments.get(ftype="$164", fid=cover.value["$214"])
        media = book.fragments.get(ftype="$417", fid=thumb.value["$165"])
        assert media is not None and len(media.value.tobytes()) > 1000
