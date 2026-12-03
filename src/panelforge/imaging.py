"""Page image loading and KFX-safe encoding.

Original page bytes are preserved when they are already a plain, upright JPEG.
Anything else (PNG, WebP, CMYK, EXIF-rotated) is decoded and re-encoded once
as a high-quality RGB JPEG. Pages are never resized: panel coordinates are
normalised to the page image and must stay valid.
"""

from __future__ import annotations

import io
import statistics
import warnings
from collections.abc import Iterable
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from .cbz import MAX_ENTRY_BYTES, BookArchive
from .errors import InputError
from .models import PageDescriptor

JPEG_QUALITY = 95
SPREAD_ASPECT_RATIO = 1.35
SPREAD_WIDTH_FACTOR = 1.6
SPREAD_MIN_ASPECT = 1.25
PORTRAIT_MEDIAN_ASPECT = 1.10
MAX_PIXELS = 120_000_000

# Pillow's decompression-bomb guard is global. Keep it explicit and finite.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


@dataclass
class PageImage:
    source_name: str
    data: bytes
    width: int
    height: int
    is_spread: bool
    reencoded: bool
    exif_transposed: bool
    original_format: str
    encoded_format: str = "JPEG"

    def descriptor(self) -> PageDescriptor:
        return PageDescriptor(
            source_name=self.source_name,
            width=self.width,
            height=self.height,
            is_spread=self.is_spread,
        )


def _open_image(data: bytes, name: str) -> Image.Image:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            im = Image.open(io.BytesIO(data))
            im.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombWarning) as exc:
        raise InputError(f"cannot decode image {name!r}: {exc}") from exc
    return im


def _orientation(im: Image.Image) -> int:
    try:
        value = im.getexif().get(0x0112, 1)
    except Exception:
        return 1
    return int(value) if isinstance(value, int) else 1


def _encode_jpeg(im: Image.Image) -> bytes:
    if im.mode in {"RGBA", "LA", "P"}:
        # Flatten transparency onto white, which is what a reader shows.
        rgba = im.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        im = Image.alpha_composite(background, rgba)
    if im.mode == "L":
        pass  # grayscale JPEG is smaller and fully supported
    elif im.mode != "RGB":
        im = im.convert("RGB")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=False)
    return out.getvalue()


def page_from_bytes(name: str, data: bytes) -> PageImage:
    im = _open_image(data, name)
    original_format = (im.format or "").upper()
    orientation = _orientation(im)
    exif_transposed = orientation not in (1, 0)
    if exif_transposed:
        im = ImageOps.exif_transpose(im)

    width, height = im.size
    if width <= 0 or height <= 0:
        raise InputError(f"image {name!r} has invalid dimensions {width}x{height}")

    # Pass plain RGB/grayscale JPEGs through byte-for-byte. PNG source pages
    # are kept lossless as PNG; KFX/KDF external resources support both formats.
    # Only incompatible formats (or EXIF-rotated JPEGs) are re-encoded.
    jpeg_passthrough = (
        original_format == "JPEG"
        and not exif_transposed
        and im.mode in {"RGB", "L"}
        and not im.info.get("icc_profile")
    )
    if jpeg_passthrough:
        encoded = data
        reencoded = False
        encoded_format = "JPEG"
    elif original_format == "PNG":
        encoded_format = "PNG"
        if exif_transposed:
            out = io.BytesIO()
            im.save(out, "PNG")
            encoded = out.getvalue()
            reencoded = True
        else:
            encoded = data
            reencoded = False
    else:
        encoded = _encode_jpeg(im)
        reencoded = True
        encoded_format = "JPEG"

    return PageImage(
        source_name=name,
        data=encoded,
        width=width,
        height=height,
        is_spread=False,  # book-relative; set once all pages are known
        reencoded=reencoded,
        exif_transposed=exif_transposed,
        original_format=original_format or "UNKNOWN",
        encoded_format=encoded_format,
    )


def inspect_page(name: str, data: bytes) -> PageDescriptor:
    """Read only what is needed to describe a page (header + EXIF transpose)."""
    im = _open_image(data, name)
    if _orientation(im) not in (1, 0):
        im = ImageOps.exif_transpose(im)
    width, height = im.size
    return PageDescriptor(name, width, height, False)


def _spread_flags(widths: list[int], heights: list[int]) -> list[bool]:
    """Mark likely double-page spreads relative to the book's median page.

    A wide page in a portrait book is a spread candidate. A book of landscape
    pages (for example a webcomic) is not split just because its pages are wide.
    """
    if not widths or len(widths) != len(heights):
        return []
    median_w = statistics.median(widths)
    aspects = [w / h if h else 1.0 for w, h in zip(widths, heights)]
    median_aspect = statistics.median(aspects)
    if median_aspect >= PORTRAIT_MEDIAN_ASPECT:
        return [False] * len(widths)
    flags = []
    for w, aspect in zip(widths, aspects):
        flags.append(
            w >= SPREAD_WIDTH_FACTOR * median_w
            and aspect >= max(SPREAD_MIN_ASPECT, SPREAD_ASPECT_RATIO)
        )
    return flags


def load_pages(archive: BookArchive) -> list[PageImage]:
    pages: list[PageImage] = []
    for info, data in archive.read_images():
        if len(data) > MAX_ENTRY_BYTES:
            raise InputError(f"page image {info.filename!r} is too large")
        pages.append(page_from_bytes(info.filename, data))
    if not pages:
        raise InputError("archive contains no usable pages")
    flags = _spread_flags([p.width for p in pages], [p.height for p in pages])
    for page, flag in zip(pages, flags, strict=True):
        page.is_spread = flag
    return pages


def inspect_pages(archive: BookArchive) -> list[PageDescriptor]:
    descriptors: list[PageDescriptor] = []
    for info, data in archive.read_images():
        descriptors.append(inspect_page(info.filename, data))
    if not descriptors:
        raise InputError("archive contains no usable pages")
    flags = _spread_flags([p.width for p in descriptors], [p.height for p in descriptors])
    return [
        PageDescriptor(d.source_name, d.width, d.height, flag)
        for d, flag in zip(descriptors, flags, strict=True)
    ]


def pages_to_descriptors(pages: Iterable[PageImage]) -> list[PageDescriptor]:
    return [p.descriptor() for p in pages]
