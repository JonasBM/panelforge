from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from defusedxml import ElementTree as SafeET

from panelforge.cbz import ComicInfo, open_archive
from panelforge.metadata.config import MetadataConfig
from panelforge.metadata.cover import extract_cover
from panelforge.metadata.filenames import parse_filename
from panelforge.metadata.http import redact_url
from panelforge.metadata.merge import merge_metadata
from panelforge.metadata.model import BookMetadata
from panelforge.metadata.opf import build_opf
from tests.conftest import make_archive


def test_volume_only_filename_never_becomes_author():
    parsed = parse_filename("Fullmetal Alchemist - Vol. 06", "Fullmetal Alchemist")
    assert parsed.series == "Fullmetal Alchemist"
    assert parsed.volume == "06"
    assert parsed.chapter == ""
    assert parsed.author == ""

    leading = parse_filename("Vol. 06 - Ch. 001", "Fullmetal Alchemist")
    assert leading.series == "Fullmetal Alchemist"
    assert leading.volume == "06"
    assert leading.chapter == "001"
    assert leading.author == ""


def test_decimal_and_special_tokens_are_preserved():
    parsed = parse_filename("Series - Vol. 06.5 - Ch. 12.5", "Series")
    assert parsed.volume == "06.5"
    assert parsed.chapter == "12.5"
    assert parsed.chapter_kind == "decimal"

    special = parse_filename("Series - Vol. 06 - Extra 2", "Series")
    assert special.volume == "06"
    assert special.chapter == "Extra 2"
    assert special.chapter_kind == "special"
    assert special.special


def test_repeated_series_prefix_and_special_booklet_keep_parent_series():
    parsed = parse_filename(
        "Daemons of the Shadow Realm - Daemons of the Shadow Realm "
        "v06.5 - Special Edition Booklet (raw) (Oakii)",
        "Daemons of the Shadow Realm",
    )
    assert parsed.series == "Daemons of the Shadow Realm"
    assert parsed.volume == "06.5"
    assert parsed.chapter == "Special Edition Booklet"
    assert parsed.chapter_kind == "special"
    assert parsed.special


def test_absent_comicinfo_is_not_reported_as_comicinfo_provenance():
    merged = merge_metadata(
        comicinfo=None,
        filename=parse_filename("Series - Vol. 06", "Series"),
        default_language="en",
        cover_page=0,
        cover_source="page-1",
    )
    assert merged.comicinfo_present is False
    assert merged.metadata_source != "comicinfo"
    assert merged.provenance["series"] == "filename"


def test_merge_precedence_and_fill_only():
    ci = ComicInfo(
        title="Comic Title", series="Series", number="10.5", volume="06",
        writer="Comic Author", publisher="Comic Publisher", language="ja",
        summary="Comic summary", genre="Action, Drama",
    )
    provider = BookMetadata(
        title="Provider Title", series="Provider Series", authors=["Provider Author"],
        description="Provider summary", language="en",
        metadata_source="mangaupdates",
    )
    merged = merge_metadata(
        comicinfo=ci,
        filename=parse_filename("Series - Vol. 06 - Ch. 010.5", "Series"),
        provider=provider,
        default_language="en",
        cover_page=0,
        cover_source="page-1",
    )
    assert merged.title == "Comic Title"
    assert merged.series == "Series"
    assert merged.volume == "06"
    assert merged.chapter == "10.5"
    assert merged.authors == ["Comic Author"]
    assert merged.publisher == "Comic Publisher"
    assert merged.language == "ja"
    assert merged.description == "Comic summary"
    assert merged.genres == ["Action", "Drama"]


def test_opf_preserves_exact_tokens_and_cover():
    metadata = merge_metadata(
        comicinfo=ComicInfo(series="Series", number="10.5", volume="06"),
        filename=parse_filename("Series - Vol. 06 - Ch. 010.5", "Series"),
        default_language="en",
        cover_page=0,
        cover_source="page-1",
    )
    data = build_opf(
        metadata, source_sha256="a" * 64,
        cover_filename="Book.cover.jpg", cover_media_type="image/jpeg",
        logical_id="11111111-1111-5111-8111-111111111111",
    )
    root = SafeET.fromstring(data)
    assert root.tag.endswith("package")
    text = data.decode()
    assert "10.5" in text
    assert "06" in text
    assert "PANELFORGE-CHAPTER" in text
    assert "PANELFORGE-VOLUME" in text
    assert "PANELFORGE-LOGICAL" in text
    assert "Book.cover.jpg" in text


def test_comicinfo_raw_bytes_and_extended_fields(tmp_path: Path):
    archive_path = make_archive(tmp_path, name="metadata.cbz")
    archive = open_archive(archive_path)
    assert archive.comicinfo_xml is not None
    assert b"<ComicInfo>" in archive.comicinfo_xml
    assert archive.comicinfo_sha256 == hashlib.sha256(archive.comicinfo_xml).hexdigest()
    assert archive.comicinfo.writer == "Test Author"
    assert archive.comicinfo.publisher == "Test Press"


def test_source_cover_sidecar_is_exact_bytes(tmp_path: Path):
    archive_path = make_archive(tmp_path, name="cover.cbz")
    archive = open_archive(archive_path)
    cover = extract_cover(archive, 0)
    with __import__("zipfile").ZipFile(archive_path) as zf:
        source = zf.read("p00.png")
    assert cover.data == source
    assert cover.source_sha256 == hashlib.sha256(source).hexdigest()
    assert cover.extension == "png"


def test_mangarr_url_rejects_embedded_credentials():
    with pytest.raises(ValueError, match="embedded credentials"):
        MetadataConfig(mangarr_url="https://admin:secret@mangarr.example").validate()


def test_provider_url_redaction_hides_userinfo_and_query_secrets():
    redacted = redact_url("https://admin:secret@mangarr.example/api?api_key=abc&x=1")
    assert "admin" not in redacted
    assert "secret" not in redacted
    assert "abc" not in redacted
    assert "x=1" in redacted
