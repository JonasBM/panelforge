from __future__ import annotations

import io

from PIL import Image

from panelforge.imaging import page_from_bytes


def _png(width=400, height=600, color=(200, 40, 40)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _jpeg(width=400, height=600, color=(40, 120, 200)) -> bytes:
    im = Image.new("RGB", (width, height), color)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92)
    return out.getvalue()


def test_png_is_preserved_losslessly():
    original = _png()
    page = page_from_bytes("p.png", original)
    assert page.reencoded is False
    assert page.encoded_format == "PNG"
    assert page.data == original
    assert (page.width, page.height) == (400, 600)


def test_plain_jpeg_is_passed_through_byte_for_byte():
    original = _jpeg()
    page = page_from_bytes("p.jpg", original)
    assert page.reencoded is False
    assert page.data == original


def test_spread_detection_is_book_relative():
    from panelforge.imaging import _spread_flags

    # A wide page in a portrait book is a spread.
    assert _spread_flags([400, 400, 900, 400], [600, 600, 600, 600]) == [
        False, False, True, False
    ]
    # A book made of landscape pages is not split.
    assert _spread_flags([1200, 1200, 1400], [600, 600, 600]) == [False, False, False]
    # A one-page book cannot infer a spread.
    assert _spread_flags([900], [600]) == [False]


def test_exif_rotation_is_applied():
    im = Image.new("RGB", (400, 600), (10, 10, 10))
    exif = im.getexif()
    exif[0x0112] = 6  # rotate 90 CW on display
    original = io.BytesIO()
    im.save(original, "JPEG", exif=exif.tobytes())
    page = page_from_bytes("rotated.jpg", original.getvalue())
    assert page.exif_transposed is True
    assert (page.width, page.height) == (600, 400)
    assert page.width > page.height


def test_avif_page_decodes_and_normalizes_to_jpeg(tmp_path):
    import io

    from PIL import Image

    from panelforge.imaging import page_from_bytes

    buffer = io.BytesIO()
    Image.new("RGB", (64, 96), (40, 80, 120)).save(buffer, "AVIF")
    page = page_from_bytes("page.avif", buffer.getvalue())
    assert page.width == 64 and page.height == 96
    assert page.original_format == "AVIF"
    assert page.encoded_format == "JPEG"
    assert page.reencoded is True
