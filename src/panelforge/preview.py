"""Render numbered panel previews for manual QA."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .imaging import PageImage
from .models import PanelSet


def _font(size: int) -> ImageFont.ImageFont:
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


def _box(rect, width: int, height: int) -> tuple[int, int, int, int]:
    return (
        round(rect.x * width),
        round(rect.y * height),
        round(rect.right * width),
        round(rect.bottom * height),
    )


def render_previews(
    pages: list[PageImage],
    panel_set: PanelSet,
    output_dir: Path,
    *,
    max_width: int | None = None,
    jpeg: bool = False,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    by_index = {p.index: p for p in panel_set.pages}
    for index, page in enumerate(pages):
        info = by_index.get(index)
        im = Image.open(io.BytesIO(page.data)).convert("RGB")
        draw = ImageDraw.Draw(im)
        width, height = im.size
        font = _font(max(22, width // 32))
        review = bool(info and info.review_required)
        frame = (230, 130, 20) if review else (30, 30, 30)
        draw.rectangle([0, 0, width - 1, height - 1], outline=frame, width=max(6, width // 180))
        if info:
            for panel in sorted(info.panels, key=lambda p: p.ordinal):
                box = _box(panel.source, width, height)
                draw.rectangle(box, outline=frame, width=max(4, width // 260))
                if panel.window:
                    draw.rectangle(
                        _box(panel.window, width, height),
                        outline=(30, 100, 220),
                        width=max(2, width // 700),
                    )
                label = str(panel.ordinal)
                bbox = draw.textbbox((0, 0), label, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                x0 = min(max(box[0] + 12, 0), width - tw - 24)
                y0 = min(max(box[1] + 12, 0), height - th - 24)
                draw.rectangle([x0 - 10, y0 - 6, x0 + tw + 10, y0 + th + 8], fill=(220, 30, 30))
                draw.text((x0, y0), label, font=font, fill=(255, 255, 255))
        panels = len(info.panels) if info else 0
        header = f"page {index + 1}  panels {panels}"
        if info and info.review_required:
            header += "  REVIEW: " + ", ".join(info.review_reasons)
        elif panels == 0:
            header += "  full page"
        hfont = _font(max(18, width // 50))
        hb = draw.textbbox((0, 0), header, font=hfont)
        draw.rectangle([0, 0, min(width, hb[2] + 20), hb[3] + 14], fill=(0, 0, 0))
        draw.text((10, 6), header, font=hfont, fill=(255, 255, 255))
        if max_width and im.width > max_width:
            im.thumbnail((max_width, max_width), Image.Resampling.LANCZOS)
        suffix = ".jpg" if jpeg else ".png"
        target = output_dir / f"preview-p{index + 1:04d}{suffix}"
        if jpeg:
            im.save(target, "JPEG", quality=85, optimize=True)
        else:
            im.save(target, "PNG")
        written.append(target)
    return written
