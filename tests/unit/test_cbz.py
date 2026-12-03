from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

import pytest

from panelforge.cbz import natural_key, open_archive, resolve_direction
from panelforge.errors import InputError
from tests.conftest import make_archive


def test_natural_order():
    names = ["p10.png", "p2.png", "p1.png", "p20a.png"]
    assert sorted(names, key=natural_key) == ["p1.png", "p2.png", "p10.png", "p20a.png"]


def test_archive_metadata_and_page_order(tmp_path):
    path = make_archive(tmp_path, pages=4, direction="rtl")
    archive = open_archive(path)
    assert archive.page_count == 4
    assert [i.filename for i in archive.images] == [f"p{i:02d}.png" for i in range(4)]
    assert archive.comicinfo.display_title == "Test Book"
    assert archive.comicinfo.publisher == "Test Press"
    assert archive.comicinfo.reading_direction == "rtl"
    assert resolve_direction(archive)[0] == "rtl"
    assert resolve_direction(archive, override="ltr") == ("ltr", "override")


def test_source_is_untouched(tmp_path):
    path = make_archive(tmp_path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    open_archive(path)
    after = hashlib.sha256(path.read_bytes()).hexdigest()
    assert before == after


def _zip_with(tmp_path: Path, entries: dict[str, bytes]) -> Path:
    path = tmp_path / "evil.cbz"
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


@pytest.mark.parametrize("name", ["../evil.png", "/evil.png", "..\\evil.png", "a/../../evil.png"])
def test_unsafe_member_rejected(tmp_path, name):
    path = _zip_with(tmp_path, {name: b"x"})
    with pytest.raises(InputError, match="unsafe archive member"):
        open_archive(path)


def test_symlink_member_rejected(tmp_path):
    path = tmp_path / "link.cbz"
    with zipfile.ZipFile(path, "w") as zf:
        info = zipfile.ZipInfo("p01.png")
        info.external_attr = (0o120777 & 0xFFFF) << 16
        zf.writestr(info, "target")
    with pytest.raises(InputError, match="symbolic link"):
        open_archive(path)


def test_no_images_rejected(tmp_path):
    path = _zip_with(tmp_path, {"README.txt": b"hello"})
    with pytest.raises(InputError, match="no supported page images"):
        open_archive(path)


def test_corrupt_zip_rejected(tmp_path):
    path = tmp_path / "bad.cbz"
    path.write_bytes(b"not a zip")
    with pytest.raises(InputError):
        open_archive(path)


def test_non_image_entries_ignored(tmp_path):
    path = make_archive(tmp_path)
    archive = open_archive(path)
    assert all(i.filename.endswith(".png") for i in archive.images)


def test_comicinfo_manga_yes_is_not_assumed_rtl(tmp_path):
    path = tmp_path / "ambiguous.cbz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "ComicInfo.xml",
            "<ComicInfo><Manga>Yes</Manga></ComicInfo>",
        )
        zf.writestr("p01.png", b"x")
    archive = open_archive(path)
    assert archive.comicinfo.reading_direction is None
    assert resolve_direction(archive)[0] == "ltr"


def test_comicinfo_front_cover_is_parsed(tmp_path):
    path = tmp_path / "cover.cbz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "ComicInfo.xml",
            '<ComicInfo><Pages><Page Image="0" Type="Story"/>'
            '<Page Image="1" Type="FrontCover"/></Pages></ComicInfo>',
        )
        for i in range(3):
            zf.writestr(f"p{i + 1}.png", b"x")
    archive = open_archive(path)
    assert archive.cover_index() == 1


def test_invalid_front_cover_falls_back_to_first_page(tmp_path):
    path = tmp_path / "cover-bad.cbz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "ComicInfo.xml",
            '<ComicInfo><Pages><Page Image="9" Type="FrontCover"/></Pages></ComicInfo>',
        )
        zf.writestr("p1.png", b"x")
    archive = open_archive(path)
    assert archive.cover_index() == 0
    assert any("FrontCover" in warning for warning in archive.warnings)
