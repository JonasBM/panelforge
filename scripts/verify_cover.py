#!/usr/bin/env python3
"""Compare a source cover with Calibre's stored cover.

Run through Calibre's Python so Pillow is available:

    calibre-debug -e -- verify_cover.py -- SOURCE.jpg STORED.jpg

Calibre may re-encode a cover while importing. Exact bytes are reported first;
a small average-hash distance tolerates re-encoding/resizing without accepting
a different image.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageStat


def _average_hash(image: Image.Image) -> int:
    small = image.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    pixels = list(small.getdata())
    average = sum(pixels) / len(pixels)
    bits = 0
    for pixel in pixels:
        bits = (bits << 1) | (1 if pixel >= average else 0)
    return bits


def _hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: verify_cover.py SOURCE STORED")
    source_path = Path(sys.argv[1])
    stored_path = Path(sys.argv[2])
    source = Image.open(source_path)
    stored = Image.open(stored_path)
    same_size = source.size == stored.size
    exact_pixels = False
    mean_abs_difference: float | None = None
    if same_size:
        left = source.convert("RGB")
        right = stored.convert("RGB")
        exact_pixels = ImageChops.difference(left, right).getbbox() is None
        diff = ImageChops.difference(left, right)
        channel_means = ImageStat.Stat(diff).mean
        mean_abs_difference = sum(channel_means) / len(channel_means)
    distance = _hamming(_average_hash(source), _average_hash(stored))
    result = {
        "source": str(source_path),
        "stored": str(stored_path),
        "source_size": list(source.size),
        "stored_size": list(stored.size),
        "same_size": same_size,
        "exact_pixels": exact_pixels,
        "mean_abs_difference": mean_abs_difference,
        "average_hash_distance": distance,
        "match": bool(same_size and (exact_pixels or distance <= 32)),
    }
    print(json.dumps(result, sort_keys=True))
    return 0 if result["match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
