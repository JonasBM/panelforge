from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from panelforge.pipeline import build_panel_set, export

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.slow
def test_handover_fixtures_are_reproducible(tmp_path):
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make_poc_fixtures.py"), "--output", str(tmp_path)],
        check=True,
        capture_output=True,
    )
    expectations = {
        "PoC-Western": ("ltr", [1, 2, 3, 4], ["A", "B", "C", "D"]),
        "PoC-Manga": ("rtl", [1, 2, 3, 4], ["B", "A", "D", "C"]),
    }
    for stem, (direction, ordinals, labels) in expectations.items():
        cbz = tmp_path / f"{stem}.cbz"
        spec = tmp_path / f"{stem}.panels.json"
        panel_set, _, _ = build_panel_set(cbz, panels_path=spec)
        assert panel_set.reading_direction == direction
        assert panel_set.panel_count() == 15
        page2 = panel_set.page(1)
        assert [p.ordinal for p in page2.panels] == ordinals
        assert [p.id.split("-")[-1] for p in page2.panels] == labels
        assert panel_set.page(5).is_spread is True

        out = tmp_path / f"{stem}.kfx"
        outcome = export(cbz, out, panels_path=spec)
        assert outcome.report is not None and outcome.report.ok
        assert outcome.report.errors == []
        assert outcome.report.warnings == []
        assert outcome.report.canonical_format == (2, 0)
        assert outcome.report.publisher_panels_declared is True
        assert outcome.report.pages == 7
        assert outcome.report.panels == 15
        assert outcome.result.panel_count == 15
        assert outcome.result.direction == direction
        assert out.is_file() and out.stat().st_size > 100_000
        assert out.read_bytes()[:4] == b"CONT"
