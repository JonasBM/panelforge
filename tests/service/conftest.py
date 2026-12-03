from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from panelforge.service.db import Database
from panelforge.service.scanner import scan_once
from panelforge.service.settings import LibraryConfig, ServiceSettings


def make_cbz(path: Path, *, pages: int = 2, marker: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "ComicInfo.xml",
            f"<ComicInfo><Series>Test Series</Series><Number>{marker + 1}</Number>"
            "<PageCount>2</PageCount><Manga>No</Manga></ComicInfo>",
        )
        for index in range(pages):
            im = Image.new("RGB", (600, 900), (255, 255, 255))
            d = ImageDraw.Draw(im)
            if index % 2 == 0 and pages > 1:
                for box in ((40, 40, 280, 400), (320, 40, 560, 400), (40, 440, 560, 860)):
                    d.rectangle(box, fill=(225, 230, 240), outline=(0, 0, 0), width=4)
                    d.line([box[0] + 20, box[1] + 20, box[2] - 20, box[3] - 20],
                           fill=(20, 20, 20), width=3)
            else:
                d.rectangle((40, 40, 560, 860), fill=(180, 210, 235),
                            outline=(0, 0, 0), width=5)
                d.text((80, 100), f"PAGE {index + 1} MARK {marker}", fill=(0, 0, 0))
            buf = io.BytesIO()
            im.save(buf, "PNG")
            zf.writestr(f"p{index + 1:03d}.png", buf.getvalue())
    return path


@dataclass
class ServiceEnv:
    root: Path
    library: Path
    settings: ServiceSettings
    db: Database

    def book(self, relative="Test Series - Ch. 001.cbz"):
        book = self.db.find_book(self.settings.libraries[0].id, relative)
        assert book is not None
        return book


@pytest.fixture
def env(tmp_path: Path) -> ServiceEnv:
    root = tmp_path / "service"
    library = root / "library"
    for directory in ("output", "metadata", "work", "config"):
        (root / directory).mkdir(parents=True)
    library.mkdir(parents=True)
    make_cbz(library / "Test Series - Ch. 001.cbz")
    settings = ServiceSettings(
        config_dir=root / "config",
        output_dir=root / "output",
        metadata_dir=root / "metadata",
        work_dir=root / "work",
        libraries=[LibraryConfig("manga", library, "rtl", "manual")],
        min_file_age_seconds=0,
        stability_seconds=0,
        scan_interval_seconds=5,
    )
    settings.ensure_dirs()
    settings.save()
    db = Database(settings.db_path)
    db.migrate()
    scan_once(settings, db)
    return ServiceEnv(root, library, settings, db)
