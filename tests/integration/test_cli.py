from __future__ import annotations

import json

import pytest

from panelforge.cli import main
from panelforge.errors import EXIT_INPUT, EXIT_OK, EXIT_VALIDATION
from tests.conftest import make_archive


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "panelforge" in capsys.readouterr().out


def test_inspect_json(tmp_path):
    archive = make_archive(tmp_path)
    code = main(["inspect", str(archive), "--json"])
    assert code == EXIT_OK


def test_doctor_json(capsys):
    code = main(["doctor", "--json"])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["exporter"]["kfx"] is True
    assert "paths" in data


def test_detect_writes_canonical_metadata(tmp_path, archive, panel_spec):
    out = tmp_path / "canonical.json"
    code = main([
        "detect", str(archive), "--panels", str(panel_spec), "--output", str(out)
    ])
    assert code == EXIT_OK
    data = json.loads(out.read_text())
    assert data["schema"] == "panelforge.panels"
    assert sum(len(p["panels"]) for p in data["pages"]) == 3


def test_export_requires_panels(tmp_path, archive):
    code = main(["export", str(archive), "--output", str(tmp_path / "x.kfx")])
    assert code == EXIT_INPUT


@pytest.mark.slow
def test_convert_and_validate_exit_codes(tmp_path, archive, panel_spec):
    out = tmp_path / "book.kfx"
    code = main(["convert", str(archive), "--panels", str(panel_spec),
                 "--output", str(out)])
    assert code == EXIT_OK
    assert out.is_file()
    code = main(["validate", str(out), "--panels", str(panel_spec),
                 "--input", str(archive)])
    assert code == EXIT_OK


def test_validate_rejects_non_kfx(tmp_path):
    bad = tmp_path / "bad.kfx"
    bad.write_bytes(b"nope")
    code = main(["validate", str(bad)])
    assert code == EXIT_VALIDATION


@pytest.mark.slow
def test_batch(tmp_path, archive, panel_spec):
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    target = input_dir / archive.name
    target.write_bytes(archive.read_bytes())
    sidecar = input_dir / "test.panels.json"
    sidecar.write_text(panel_spec.read_text())
    out = tmp_path / "out"
    code = main(["batch", str(input_dir), "--output", str(out)])
    assert code == EXIT_OK
    assert (out / "test.kfx").is_file()
