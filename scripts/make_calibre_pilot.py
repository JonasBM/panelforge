#!/usr/bin/env python3
"""Assemble the local Calibre integration pilot directory.

This is a local operator tool. It copies the already-generated FMA Vol. 06
KFX/OPF/cover/metadata, writes a checksum manifest, copies the external
importer/validator, and creates synthetic metadata-only collision fixtures.

It does not run detection, convert a book, import into Calibre, or touch any
production library/database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from panelforge.cbz import open_archive
from panelforge.exporters.kfx import KFX_EXPORTER_VERSION
from panelforge.metadata.cover import extract_cover
from panelforge.metadata.model import BookMetadata
from panelforge.metadata.opf import build_opf

PILOT_STEM = "Fullmetal Alchemist - Vol. 06"
SOURCE_SHA256 = "7b2b1d2a05ef49bbd8762fa434e8d22f0ad9086038bc91a504496c9a783fb311"
TEMPLATE = "{series:||/}{series_index:0>2s| | - }{title}"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _write(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)


def _opf_unique(path: Path) -> str:
    root = ET.parse(path).getroot()
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "identifier" and element.attrib.get("id") == "panelforge-id":
            return (element.text or "").strip()
    return ""


def _collision_opf(metadata: BookMetadata, output: Path, cover: Path,
                   *, title: str, volume: str, volume_sort: float | None,
                   chapter: str, chapter_sort: float | None,
                   chapter_kind: str, seed: str) -> dict:
    fixture = BookMetadata.from_dict(json.loads(
        json.dumps(metadata.to_dict(), ensure_ascii=False)
    ))
    fixture.title = title
    fixture.display_title = title
    fixture.volume = volume
    fixture.volume_sort = volume_sort
    fixture.chapter = chapter
    fixture.chapter_sort = chapter_sort
    fixture.chapter_kind = chapter_kind
    fixture.metadata_source = "test-fixture"
    fixture.provenance = {
        **fixture.provenance,
        "title": "test-fixture",
        "volume": "test-fixture" if volume else "empty",
        "chapter": "test-fixture" if chapter else "empty",
    }
    source_sha = hashlib.sha256(f"panelforge-calibre-pilot:{seed}".encode()).hexdigest()
    data = build_opf(
        fixture,
        source_sha256=source_sha,
        cover_filename=cover.name,
        cover_media_type="image/jpeg",
    )
    _write(Path(str(output) + ".opf"), data)
    _write(
        Path(str(output) + ".metadata.json"),
        json.dumps(fixture.to_dict(), indent=2, ensure_ascii=False) + "\n",
    )
    return {
        "title": fixture.display_title,
        "volume": fixture.volume,
        "chapter": fixture.chapter,
        "source_sha256": source_sha,
        "uuid": None,  # filled by the caller from the generated OPF
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", type=Path,
                        default=Path.home() / "panelforge-test/results-rc5-fma-metadata")
    parser.add_argument("--panels", type=Path,
                        default=Path.home() / "panelforge-test/results-rc4-fma/panels.json")
    parser.add_argument("--source-cbz", type=Path,
                        default=Path.home() / "panelforge-test/fma-vol06/Mangas/Fullmetal Alchemist/Fullmetal Alchemist - Vol. 06.cbz")
    parser.add_argument("--output", type=Path,
                        default=Path.home() / "panelforge-test/calibre-pilot")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if args.output.exists():
        if not args.force:
            raise SystemExit(f"output exists; pass --force: {args.output}")
        shutil.rmtree(args.output)
    args.output.mkdir(parents=True)

    required = {
        "kfx": args.generated / f"{PILOT_STEM}.kfx",
        "opf": args.generated / f"{PILOT_STEM}.opf",
        "cover": args.generated / f"{PILOT_STEM}.cover.jpg",
        "metadata": args.generated / f"{PILOT_STEM}.metadata.json",
    }
    for label, path in required.items():
        if not path.is_file():
            raise SystemExit(f"missing pilot {label}: {path}")

    kfx = args.output / required["kfx"].name
    opf = args.output / required["opf"].name
    cover = args.output / required["cover"].name
    metadata_json = args.output / required["metadata"].name
    for key, destination in (
        ("kfx", kfx), ("opf", opf), ("cover", cover), ("metadata", metadata_json)
    ):
        _copy(required[key], destination)

    for name in ("calibre_import.py", "calibre_pilot_validate.py", "verify_cover.py"):
        _copy(ROOT / "scripts" / name, args.output / name)

    metadata_data = json.loads(metadata_json.read_text(encoding="utf-8"))
    metadata = BookMetadata.from_dict(metadata_data)
    if metadata.series != "Fullmetal Alchemist" or metadata.volume != "06":
        raise SystemExit("unexpected pilot metadata; refusing to assemble")
    if metadata.authors != ["ARAKAWA Hiromu"]:
        raise SystemExit("unexpected pilot author; refusing to assemble")

    archive = open_archive(args.source_cbz)
    if archive.sha256 != SOURCE_SHA256:
        raise SystemExit("source CBZ checksum changed; refusing to assemble")
    source_cover = extract_cover(archive, 0)
    if source_cover.source_sha256 != _sha256(cover):
        raise SystemExit("pilot cover is not the source cover; refusing to assemble")
    cached = json.loads(args.panels.read_text(encoding="utf-8"))
    source = (cached.get("book") or {}).get("source") or {}
    if source.get("sha256") != SOURCE_SHA256:
        raise SystemExit("cached panel source checksum mismatch; refusing to assemble")
    page_count = len(cached.get("pages") or [])
    panel_count = sum(len(page.get("panels") or []) for page in cached.get("pages") or [])

    manifest = {
        "schema": "panelforge.manifest",
        "version": 2,
        "status": "pilot",
        "library_id": "fma-pilot",
        "relative_path": "Fullmetal Alchemist/Fullmetal Alchemist - Vol. 06.cbz",
        "source_sha256": SOURCE_SHA256,
        "source_size": archive.size,
        "page_count": page_count,
        "panel_count": panel_count,
        "direction": "rtl",
        "output_relpath": kfx.name,
        "output_sha256": _sha256(kfx),
        "output_size": kfx.stat().st_size,
        "metadata_relpath": ".",
        "metadata_source": metadata.metadata_source,
        "external_ids": metadata.external_ids.to_dict(),
        "opf_relpath": opf.name,
        "opf_sha256": _sha256(opf),
        "cover_relpath": cover.name,
        "cover_sha256": _sha256(cover),
        "cover_media_type": "image/jpeg",
        "cover_source_member": source_cover.source_member,
        "cover_source_sha256": source_cover.source_sha256,
        "metadata_json_relpath": metadata_json.name,
        "metadata_json_sha256": _sha256(metadata_json),
        "sidecar_metadata_relpaths": {
            "metadata": metadata_json.name,
            "comicinfo": "",
            "opf": opf.name,
            "cover": cover.name,
        },
        "detector_version": "panelforge-multipass-v3-recovery",
        "exporter_version": KFX_EXPORTER_VERSION,
        "review_required": True,
        "review_reasons": ["cached RC4 panels; Calibre integration pilot only"],
        "published_at": "2026-12-04T00:00:00Z",
    }
    _write(args.output / "manifest.json", json.dumps(manifest, indent=2) + "\n")

    collision = args.output / "collision"
    collision.mkdir()
    _copy(cover, collision / "cover.jpg")
    vol07 = _collision_opf(
        metadata, collision / "Fullmetal Alchemist - Vol. 07",
        collision / "cover.jpg", title="Fullmetal Alchemist - Vol. 07",
        volume="07", volume_sort=7.0, chapter="", chapter_sort=None,
        chapter_kind="none", seed="vol-07",
    )
    chapter = _collision_opf(
        metadata, collision / "Fullmetal Alchemist - Ch. 001.5",
        collision / "cover.jpg", title="Fullmetal Alchemist - Ch. 001.5",
        volume="", volume_sort=None, chapter="001.5", chapter_sort=1.5,
        chapter_kind="decimal", seed="ch-001.5",
    )
    # Read the generated UUIDs so the expected values are explicit in the README.
    for item, path in (
        (vol07, collision / "Fullmetal Alchemist - Vol. 07.opf"),
        (chapter, collision / "Fullmetal Alchemist - Ch. 001.5.opf"),
    ):
        text = path.read_text(encoding="utf-8")
        start = text.split('id="panelforge-id"', 1)[1].split(">", 1)[1].split("<", 1)[0]
        item["uuid"] = start

    _write(
        args.output / "README.md",
        f"""# PanelForge Calibre integration pilot

Local test package for the FMA Vol. 06 metadata/KFX handoff. It is not a
release, deployment or production library.

## Contents

- `{kfx.name}` — generated pilot KFX ({manifest['page_count']} pages, {panel_count} panels)
- `{opf.name}` — OPF with title, author, series/index, provider IDs and cover
- `{cover.name}` — actual source cover (SHA-256 `{manifest['cover_sha256']}`)
- `{metadata_json.name}` — merged metadata/provenance
- `manifest.json` — checksums and provenance for the pilot
- `calibre_import.py` — external, stdlib-only Calibre importer
- `calibre_pilot_validate.py` — isolated-library validation runner
- `verify_cover.py` — pixel-level cover comparison helper
- `collision/` — synthetic metadata-only fixtures for identity collision tests

The generated KFX SHA-256 is `{manifest['output_sha256']}`. The OPF's
PANELFORGE identifier is `{_opf_unique(opf)}`; the authoritative value is in
the OPF and `manifest.json`.

Collision fixtures are **synthetic metadata-only editions**, not real FMA
volumes. They share AniList `30025` and MangaUpdates `19001585632` but have
different PANELFORGE UUIDs:
- Vol. 07: `{vol07['uuid']}`
- Ch. 001.5: `{chapter['uuid']}`

No detector run, bulk conversion, Calibre import or production-library write
was performed while assembling this directory.

## Transfer from Manjaro

```bash
rsync -av --checksum --progress --mkpath \\
  ~/panelforge-test/calibre-pilot/ \\
  root@100.121.81.128:/mnt/user/appdata/calibre-web-automated/panelforge-pilot/
```

Verify on the Unraid side:

```bash
ssh root@100.121.81.128 \\
  'cd /mnt/user/appdata/calibre-web-automated/panelforge-pilot && sha256sum -c CHECKSUMS.sha256'
```

## Run in the existing CWA WebUI container console

The transfer target is `/config/panelforge-pilot` inside CWA. The test library
is `/config/panelforge-pilot/test-library`; it is outside the production
library, CWA ingest and CWA database.

```sh
set -eu
export HOME=/config/panelforge-pilot/test-home
mkdir -p "$HOME"
cd /config/panelforge-pilot
sha256sum -c CHECKSUMS.sha256
command -v calibredb
command -v calibre-debug
calibredb --version
python3 --version

python3 calibre_pilot_validate.py \\
  --pilot-dir /config/panelforge-pilot \\
  --library /config/panelforge-pilot/test-library \\
  --work-dir /config/panelforge-pilot/test-work \\
  --fresh \\
  --report /config/panelforge-pilot/calibre-pilot-report.json

python3 -m json.tool /config/panelforge-pilot/calibre-pilot-report.json
```

`--fresh` deletes only `test-library/` and `test-work/` under the pilot
directory. The validator refuses a library outside the pilot directory or a
library not named `test-library`. If `add_format` reports an unknown KFX
format, rerun with the CWA Calibre plugin home (for example `HOME=/config`) so
the KFX Input plugin is visible; record the result instead of installing
anything. The test library remains isolated and CWA's database is never opened.

Manual inspection after the run:

```sh
calibredb list \\
  --library-path /config/panelforge-pilot/test-library \\
  --for-machine \\
  --fields title,authors,series,series_index,identifiers,formats,cover \\
  | python3 -m json.tool

find /config/panelforge-pilot/test-work/export -type f -name '*.kfx' \\
  -print -exec sha256sum {{}} \\;
```

## Expected result

The report should show all checks true, three records in the isolated library,
KFX import/export checksums equal to `{manifest['output_sha256']}`, and the
three records sharing AniList/MangaUpdates while keeping distinct PANELFORGE
UUIDs. The export template is:

```text
{TEMPLATE}
```

Calibre may re-encode the cover; `verify_cover.py` accepts pixel-equivalent
re-encoding but rejects a different image.

## Production boundary

This package validates the importer against an isolated library. It does not
establish that concurrent `calibredb` writes to a live CWA library are safe.
CWA ingest is a separate path, auto-converts formats and does not accept OPF
sidecars; it must not be used as the no-reconversion import mechanism.
""",
    )

    checksum_paths = sorted(
        path for path in args.output.rglob("*") if path.is_file()
    )
    lines = []
    for path in checksum_paths:
        if path.name == "CHECKSUMS.sha256":
            continue
        lines.append(f"{_sha256(path)}  {path.relative_to(args.output).as_posix()}")
    _write(args.output / "CHECKSUMS.sha256", "\n".join(lines) + "\n")

    print(json.dumps({
        "output": str(args.output),
        "kfx_sha256": manifest["output_sha256"],
        "opf_sha256": manifest["opf_sha256"],
        "cover_sha256": manifest["cover_sha256"],
        "metadata_json_sha256": manifest["metadata_json_sha256"],
        "page_count": manifest["page_count"],
        "panel_count": panel_count,
        "vol07_uuid": vol07["uuid"],
        "chapter_uuid": chapter["uuid"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
