"""Safe CBZ/ZIP inspection.

The archive is never modified. Entries are read into memory one at a time with
hard size limits, and names are rejected if they could escape an extraction
directory. PanelForge does not extract to disk at all; this module is the only
place that reads archive members.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from defusedxml import ElementTree as SafeET

from .errors import InputError
from .models import normalize_direction

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif"}
MAX_ENTRIES = 20_000
MAX_ENTRY_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024
MAX_COMICINFO_BYTES = 4 * 1024 * 1024


def natural_key(name: str) -> tuple:
    """Sort keys where ``page2`` precedes ``page10`` (case-insensitive)."""
    parts = re.split(r"(\d+)", str(name).casefold())
    return tuple(int(p) if p.isdigit() else p for p in parts)


def _entry_name(info: zipfile.ZipInfo) -> str:
    return info.filename


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return (info.external_attr >> 16) & 0o170000 == 0o120000


def _safe_name(name: str) -> bool:
    if not name or name.endswith("/"):
        return False
    if "\\" in name or "\x00" in name:
        return False
    p = PurePosixPath(name)
    if p.is_absolute():
        return False
    if any(part in {"..", ""} for part in p.parts):
        return False
    return not re.match(r"^[A-Za-z]:", name)


def _is_ignored(name: str) -> bool:
    lowered = name.casefold()
    parts = PurePosixPath(lowered).parts
    if any(part.startswith("__macosx") for part in parts):
        return True
    return any(part.startswith(".") for part in parts)


@dataclass
class ComicInfo:
    title: str = ""
    series: str = ""
    number: str = ""
    volume: str = ""
    writer: str = ""
    penciller: str = ""
    inker: str = ""
    colorist: str = ""
    letterer: str = ""
    cover_artist: str = ""
    editor: str = ""
    translator: str = ""
    publisher: str = ""
    language: str = ""
    summary: str = ""
    year: str = ""
    month: str = ""
    day: str = ""
    genre: str = ""
    tags: str = ""
    web: str = ""
    notes: str = ""
    characters: str = ""
    teams: str = ""
    locations: str = ""
    story_arc: str = ""
    alternate_series: str = ""
    alternate_number: str = ""
    format: str = ""
    age_rating: str = ""
    community_rating: str = ""
    scan_information: str = ""
    review: str = ""
    manga: str = ""
    page_count: int | None = None
    front_cover: int | None = None  # 0-based image index from <Pages>
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def display_title(self) -> str:
        if self.title:
            return self.title
        if self.series and self.number:
            return f"{self.series} {self.number}"
        return self.series

    @property
    def cover_index(self) -> int:
        """Explicit ComicInfo FrontCover index, else the first source page."""
        if self.front_cover is not None and self.front_cover >= 0:
            return self.front_cover
        return 0

    @property
    def reading_direction(self) -> str | None:
        """Only ``YesAndRightToLeft`` is an explicit RTL declaration.

        ``Manga=Yes`` means manga but does not by itself state page direction;
        treat it as unknown rather than guessing. Callers may override.
        """
        value = (self.manga or "").strip().casefold()
        if value in {"yesandrighttoleft", "yesandrighttoleft2"}:
            return "rtl"
        if value == "no":
            return "ltr"
        return None


@dataclass
class BookArchive:
    path: Path
    sha256: str
    size: int
    images: list[zipfile.ZipInfo] = field(default_factory=list)
    comicinfo: ComicInfo = field(default_factory=ComicInfo)
    comicinfo_xml: bytes | None = None
    comicinfo_sha256: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.images)

    def cover_index(self) -> int:
        """The cover page index, validated against this archive."""
        index = self.comicinfo.cover_index
        if index >= len(self.images):
            self.warnings.append(
                f"ComicInfo FrontCover names page {index + 1}, but the archive has "
                f"{len(self.images)} pages; using page 1"
            )
            return 0
        return index

    def read(self, info: zipfile.ZipInfo, *, limit: int = MAX_ENTRY_BYTES) -> bytes:
        if info.file_size > limit:
            raise InputError(
                f"archive member {info.filename!r} is {info.file_size} bytes; "
                f"the limit is {limit} bytes"
            )
        with zipfile.ZipFile(self.path) as zf, zf.open(info) as fh:
            data = fh.read(limit + 1)
        if len(data) > limit:
            raise InputError(f"archive member {info.filename!r} exceeded the read limit")
        return data

    def read_images(self) -> Iterable[tuple[zipfile.ZipInfo, bytes]]:
        with zipfile.ZipFile(self.path) as zf:
            for info in self.images:
                if info.file_size > MAX_ENTRY_BYTES:
                    raise InputError(
                        f"page image {info.filename!r} is too large ({info.file_size} bytes)"
                    )
                with zf.open(info) as fh:
                    data = fh.read(MAX_ENTRY_BYTES + 1)
                if len(data) > MAX_ENTRY_BYTES:
                    raise InputError(f"page image {info.filename!r} exceeded the read limit")
                yield info, data

    def default_metadata(self) -> dict[str, str]:
        stem = self.path.stem
        title = self.comicinfo.display_title or stem
        author = self.comicinfo.writer or ""
        publisher = self.comicinfo.publisher or ""
        language = self.comicinfo.language or "en"
        return {
            "title": title,
            "author": author,
            "publisher": publisher,
            "language": language,
            "description": self.comicinfo.summary or "",
        }


def _parse_comicinfo(data: bytes, warnings: list[str]) -> ComicInfo:
    try:
        root = SafeET.fromstring(data)
    except Exception as exc:  # defusedxml raises several exception types
        warnings.append(f"ComicInfo.xml could not be parsed: {exc}")
        return ComicInfo()

    def text(name: str) -> str:
        node = root.find(name)
        return (node.text or "").strip() if node is not None else ""

    page_count_text = text("PageCount")
    page_count = int(page_count_text) if page_count_text.isdigit() else None
    front_cover: int | None = None
    pages_node = root.find("Pages")
    if pages_node is not None:
        for page in pages_node.findall("Page"):
            kind = (page.get("Type") or "").strip().casefold().replace(" ", "")
            image = (page.get("Image") or "").strip()
            if kind in {"frontcover", "cover"} and image.isdigit():
                front_cover = int(image)
                break
    known = {
        "Title", "Series", "Number", "Volume", "Writer", "Penciller", "Inker",
        "Colorist", "Letterer", "CoverArtist", "Editor", "Translator",
        "Publisher", "LanguageISO", "Summary", "Year", "Month", "Day",
        "Genre", "Tags", "Web", "Notes", "Characters", "Teams", "Locations",
        "StoryArc", "AlternateSeries", "AlternateNumber", "Format",
        "AgeRating", "CommunityRating", "ScanInformation", "Review", "Manga",
        "PageCount", "Pages",
    }
    extra = {
        node.tag: (node.text or "").strip()
        for node in list(root)
        if node.tag not in known and (node.text or "").strip()
    }
    return ComicInfo(
        title=text("Title"),
        series=text("Series"),
        number=text("Number"),
        volume=text("Volume"),
        writer=text("Writer"),
        penciller=text("Penciller"),
        inker=text("Inker"),
        colorist=text("Colorist"),
        letterer=text("Letterer"),
        cover_artist=text("CoverArtist"),
        editor=text("Editor"),
        translator=text("Translator"),
        publisher=text("Publisher"),
        language=text("LanguageISO"),
        summary=text("Summary"),
        year=text("Year"),
        month=text("Month"),
        day=text("Day"),
        genre=text("Genre"),
        tags=text("Tags"),
        web=text("Web"),
        notes=text("Notes"),
        characters=text("Characters"),
        teams=text("Teams"),
        locations=text("Locations"),
        story_arc=text("StoryArc"),
        alternate_series=text("AlternateSeries"),
        alternate_number=text("AlternateNumber"),
        format=text("Format"),
        age_rating=text("AgeRating"),
        community_rating=text("CommunityRating"),
        scan_information=text("ScanInformation"),
        review=text("Review"),
        manga=text("Manga"),
        page_count=page_count,
        front_cover=front_cover,
        extra=extra,
    )


def open_archive(path: Path | str) -> BookArchive:
    path = Path(path)
    if not path.is_file():
        raise InputError(f"input is not a file: {path}")
    if path.suffix.casefold() not in {".cbz", ".zip"}:
        raise InputError(
            f"unsupported archive type {path.suffix!r}; this milestone accepts .cbz and .zip"
        )

    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)

    warnings: list[str] = []
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise InputError(f"cannot open archive {path}: {exc}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise InputError(f"archive has {len(infos)} entries; the limit is {MAX_ENTRIES}")
        total = 0
        images: list[zipfile.ZipInfo] = []
        names: set[str] = set()
        comicinfo_data: bytes | None = None
        for info in infos:
            if info.is_dir():
                continue
            name = _entry_name(info)
            if not _safe_name(name):
                raise InputError(f"unsafe archive member path: {name!r}")
            if _is_symlink(info):
                raise InputError(f"archive member is a symbolic link: {name!r}")
            if info.flag_bits & 0x1:
                raise InputError(f"archive member is encrypted: {name!r}")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise InputError("archive expands beyond the configured size limit")
            if _is_ignored(name):
                continue
            if name.casefold() in names:
                warnings.append(f"duplicate archive member name: {name}")
            names.add(name.casefold())
            base = PurePosixPath(name).name.casefold()
            if base == "comicinfo.xml" and comicinfo_data is None:
                if info.file_size > MAX_COMICINFO_BYTES:
                    raise InputError("ComicInfo.xml is unreasonably large")
                with zf.open(info) as fh:
                    comicinfo_data = fh.read(MAX_COMICINFO_BYTES + 1)
                if len(comicinfo_data) > MAX_COMICINFO_BYTES:
                    raise InputError("ComicInfo.xml exceeded the read limit")
            elif PurePosixPath(base).suffix in IMAGE_SUFFIXES:
                images.append(info)

        if not images:
            raise InputError(f"archive {path.name} contains no supported page images")

        images.sort(key=lambda i: natural_key(i.filename))
        comicinfo = _parse_comicinfo(comicinfo_data, warnings) if comicinfo_data else ComicInfo()
        if comicinfo.page_count is not None and comicinfo.page_count != len(images):
            warnings.append(
                f"ComicInfo.xml declares {comicinfo.page_count} pages, archive has {len(images)}"
            )

    return BookArchive(
        path=path, sha256=digest.hexdigest(), size=size, images=images,
        comicinfo=comicinfo,
        comicinfo_xml=comicinfo_data,
        comicinfo_sha256=(
            hashlib.sha256(comicinfo_data).hexdigest() if comicinfo_data else None
        ),
        warnings=warnings,
    )


def resolve_direction(
    archive: BookArchive,
    *,
    override: str | None = None,
    default: str | None = None,
) -> tuple[str, str]:
    """Return ``(direction, source)``.

    Priority: explicit CLI override, ComicInfo, caller default, then ``ltr``.
    """
    if override:
        return normalize_direction(override), "override"
    declared = archive.comicinfo.reading_direction
    if declared:
        return declared, "ComicInfo.xml"
    if default:
        return normalize_direction(default), "default"
    return "ltr", "fallback"
