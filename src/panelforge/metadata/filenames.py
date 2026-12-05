"""Parse source filenames without ever inventing an author."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

GENERIC_FOLDERS = {
    "manga", "mangas", "comics", "comic", "books", "book", "downloads",
    "download", "library", "series",
}
_VOLUME_RE = re.compile(
    r"(?<![\w])(?:vol(?:ume)?\.?|v)\s*(?P<number>\d+(?:\.\d+)?)(?![\w])",
    re.IGNORECASE,
)
_CHAPTER_RE = re.compile(
    r"(?<![\w])(?:ch(?:apter)?\.?|c|#)\s*(?P<number>\d+(?:\.\d+)?)"
    r"(?:\s*[-–]\s*(?P<end>\d+(?:\.\d+)?))?(?![\w])",
    re.IGNORECASE,
)
_COMBINED_RE = re.compile(
    r"(?<![\w])v(?:ol(?:ume)?\.?)?\s*(?P<volume>\d+(?:\.\d+)?)"
    r"\s*c(?:h(?:apter)?\.?)?\s*(?P<chapter>\d+(?:\.\d+)?)(?![\w])",
    re.IGNORECASE,
)
_SPECIAL_RE = re.compile(
    r"(?<![\w])(?P<label>special edition(?: booklet)?|one[- ]?shot|side story|"
    r"prologue|epilogue|afterword|gaiden|interlude|extra|special|omake|bonus|ex|sp)\b"
    r"(?:\s*(?P<number>\d+(?:\.\d+)?))?",
    re.IGNORECASE,
)
_BRACKET_TAG_RE = re.compile(r"^\s*[\[(][^\])]*[\])]\s*|\s*[\[(][^\])]*[\])]\s*$")
_SEPARATOR_RE = re.compile(r"\s+[-–—~]\s+")


@dataclass(frozen=True)
class FilenameInfo:
    series: str = ""
    title: str = ""
    volume: str = ""
    volume_sort: float | None = None
    chapter: str = ""
    chapter_sort: float | None = None
    chapter_kind: str = "none"  # number | decimal | range | special | none
    special: bool = False

    @property
    def author(self) -> str:
        """Filename parsing never yields an author."""
        return ""


def _number(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _strip_known_tokens(stem: str) -> str:
    text = stem
    text = _COMBINED_RE.sub(" ", text)
    text = _CHAPTER_RE.sub(" ", text)
    text = _VOLUME_RE.sub(" ", text)
    text = _SPECIAL_RE.sub(" ", text)
    text = _BRACKET_TAG_RE.sub("", text)
    text = re.sub(r"^[\s\-–—~,.;:]+|[\s\-–—~,.;:]+$", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _clean_series(value: str, parent: str) -> str:
    value = _BRACKET_TAG_RE.sub("", value or "").strip(" -–—~,.;:")
    value = re.sub(r"\s+", " ", value)
    # Some releases repeat the series before a volume/special token
    # ("Series - Series v06.5 - ..."). Collapse only consecutive duplicates;
    # distinct subtitles are preserved.
    parts = [part.strip() for part in _SEPARATOR_RE.split(value) if part.strip()]
    collapsed: list[str] = []
    for part in parts:
        if not collapsed or part.casefold() != collapsed[-1].casefold():
            collapsed.append(part)
    value = " - ".join(collapsed)
    if value and value.casefold() not in GENERIC_FOLDERS:
        return value
    parent = (parent or "").strip()
    if (
        parent
        and parent.casefold() not in GENERIC_FOLDERS
        and not _VOLUME_RE.fullmatch(parent)
        and not _SPECIAL_RE.fullmatch(parent)
    ):
        return parent
    return value


def parse_filename(
    stem: str, parent: str = "", *, parent_parent: str = ""
) -> FilenameInfo:
    """Parse a source name into exact series/volume/chapter tokens.

    The parser has no author output by design: a volume token can never become
    an author or a standalone series. If a leading token is metadata, the
    containing folder supplies the series.
    """
    original = stem or ""
    normalized = unicodedata.normalize("NFKC", original)
    combined = _COMBINED_RE.search(normalized)
    volume_match = _VOLUME_RE.search(normalized)
    chapter_match = _CHAPTER_RE.search(normalized)
    special_match = _SPECIAL_RE.search(normalized)

    volume_raw = ""
    chapter_raw = ""
    chapter_sort: float | None = None
    chapter_kind = "none"
    special = False

    if combined:
        volume_raw = combined.group("volume")
        chapter_raw = combined.group("chapter")
        chapter_sort = _number(chapter_raw)
    else:
        if volume_match:
            volume_raw = volume_match.group("number")
        if chapter_match:
            chapter_raw = chapter_match.group("number")
            end = chapter_match.group("end")
            if end:
                chapter_raw = f"{chapter_raw}-{end}"
                chapter_kind = "range"
                chapter_sort = _number(chapter_match.group("number"))
            else:
                chapter_sort = _number(chapter_raw)
        elif special_match:
            special = True
            label = special_match.group("label")
            number = special_match.group("number")
            chapter_raw = f"{label}{' ' + number if number else ''}"
            chapter_kind = "special"
            chapter_sort = _number(number)

    if chapter_raw and chapter_kind == "none":
        chapter_kind = "decimal" if "." in chapter_raw else "number"
    if not chapter_raw and not volume_raw:
        # A volume-only parent folder is a legitimate volume hint.
        parent_text = unicodedata.normalize("NFKC", parent or "")
        parent_match = _VOLUME_RE.search(parent_text)
        if parent_match:
            volume_raw = parent_match.group("number")
            parent = parent_parent or ""

    series = _clean_series(_strip_known_tokens(normalized), parent)
    if not series:
        series = _clean_series(parent, parent_parent)
    title = original.strip()
    return FilenameInfo(
        series=series,
        title=title,
        volume=volume_raw,
        volume_sort=_number(volume_raw),
        chapter=chapter_raw,
        chapter_sort=chapter_sort,
        chapter_kind=chapter_kind,
        special=special,
    )


def normalize_series_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def parse_volume(value: str | None) -> float | None:
    return _number(value.strip() if value else None)


def parse_chapter(value: str | None) -> tuple[float | None, str]:
    text = (value or "").strip()
    if not text:
        return None, "none"
    match = re.fullmatch(r"(\d+(?:\.\d+)?)", text)
    if match:
        return float(match.group(1)), "decimal" if "." in text else "number"
    range_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", text)
    if range_match:
        return float(range_match.group(1)), "range"
    special = _SPECIAL_RE.match(text)
    if special:
        return _number(special.group("number")), "special"
    return None, "special"
