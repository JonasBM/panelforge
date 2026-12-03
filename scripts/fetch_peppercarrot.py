#!/usr/bin/env python3
"""Download the CC-BY 4.0 Pepper & Carrot Episode 10 evaluation pages.

Source: Pepper & Carrot by David Revoy, https://www.peppercarrot.com
Licence: CC-BY 4.0 (attribution required). The pages are downloaded to a local
directory and are not part of this repository.

    python scripts/fetch_peppercarrot.py /tmp/peppercarrot --cbz /tmp/peppercarrot.cbz
"""

from __future__ import annotations

import argparse
import urllib.request
import zipfile
from pathlib import Path

PAGES = [f"E10P{i:02d}.jpg" for i in range(1, 7)]
URL = ("https://www.peppercarrot.com/0_sources/ep10_Summer-Special/low-res/"
       "en_Pepper-and-Carrot_by-David-Revoy_{page}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("output", type=Path)
    ap.add_argument("--cbz", type=Path, help="also package the pages as a CBZ")
    args = ap.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    ok = 0
    for name in PAGES:
        dest = args.output / name
        if dest.is_file() and dest.stat().st_size > 5000:
            ok += 1
            continue
        req = urllib.request.Request(
            URL.format(page=name), headers={"User-Agent": "panelforge-eval/1.0"}
        )
        try:
            data = urllib.request.urlopen(req, timeout=30).read()
        except Exception as exc:
            print(f"FAIL {name}: {exc}")
            continue
        if len(data) < 5000:
            print(f"FAIL {name}: too small")
            continue
        dest.write_bytes(data)
        ok += 1
        print(f"ok   {name}")
    if args.cbz:
        with zipfile.ZipFile(args.cbz, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in PAGES:
                if (args.output / name).is_file():
                    zf.write(args.output / name, name)
        print(f"wrote {args.cbz}")
    return 0 if ok == len(PAGES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
