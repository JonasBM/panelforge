#!/usr/bin/env python3
"""Build the independent administrator-owned CWA integration assets.

These assets are installed on the CWA side. PanelForge never installs or
modifies CWA configuration.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_VERSION = "1.0.0"
ADAPTER_VERSION = "1.0.2"
ASSET_VERSION = "1.0.2"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    output = ROOT / "dist" / "cwa-assets"
    output.mkdir(parents=True, exist_ok=True)
    plugin_src = ROOT / "src" / "panelforge" / "cwa_plugin" / "metadata_reader"
    plugin_zip = output / f"PanelForgeMetadataReader-{PLUGIN_VERSION}.zip"
    with zipfile.ZipFile(plugin_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in ("__init__.py", "plugin-import-name-panel_forge_metadata_reader.txt"):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, (plugin_src / name).read_bytes())
    adapter = output / f"panelforge_cwa_adapter-{ADAPTER_VERSION}.py"
    for stale in output.glob("panelforge_cwa_adapter-*.py"):
        if stale.name != adapter.name:
            stale.unlink()
    shutil.copy2(ROOT / "cwa_assets" / "panelforge_cwa_adapter.py", adapter)
    adapter.chmod(0o755)
    manifest = {
        "schema": "panelforge.cwa-assets",
        "version": ASSET_VERSION,
        "assets": {
            plugin_zip.name: {
                "sha256": sha256(plugin_zip),
                "install": "Calibre plugin ZIP (Metadata reader)",
            },
            adapter.name: {
                "sha256": sha256(adapter),
                "install": "CWA_INGEST_PROCESSOR_CMD adapter; run --self-check after install",
            },
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
