"""Durable manual panel corrections.

Overrides are keyed to the source checksum and page index. They are applied
after detection and survive detector upgrades as long as the source pages are
unchanged. If the source checksum differs, the file is preserved but marked
stale rather than silently transferring coordinates.
"""

from __future__ import annotations

import fcntl
import json
import time
from pathlib import Path
from typing import Any

from ..models import Panel, PanelSet, PanelSource, Rect

OVERRIDE_SCHEMA = "panelforge.overrides"
OVERRIDE_VERSION = 1


def load_overrides(path: Path | str) -> dict[str, Any] | None:
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema", OVERRIDE_SCHEMA) != OVERRIDE_SCHEMA:
        return None
    return data


def save_overrides(path: Path | str, data: dict[str, Any]) -> Path:
    payload = dict(data)
    payload["schema"] = OVERRIDE_SCHEMA
    payload["version"] = OVERRIDE_VERSION
    payload["revision"] = int(payload.get("revision", 0)) + 1
    payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(path)
    return path


def save_overrides_checked(
    path: Path | str, data: dict[str, Any], *, expected_revision: int
) -> Path:
    """Compare-and-swap save under an exclusive lock.

    A stale editor revision is rejected instead of overwriting corrections
    created in another tab or process.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(f".{path.name}.lock")
    with lock.open("a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        current = load_overrides(path) or {}
        current_revision = int(current.get("revision", 0))
        if current_revision != expected_revision:
            raise ValueError(
                f"overrides changed concurrently (expected revision "
                f"{expected_revision}, found {current_revision})"
            )
        payload = dict(data)
        payload["revision"] = current_revision
        return save_overrides(path, payload)


def apply_overrides(panel_set: PanelSet, overrides: dict[str, Any] | None,
                    *, source_sha256: str | None, margin: float = 0.03
                    ) -> tuple[PanelSet, list[str]]:
    """Apply page edits. Returns (set, warnings)."""
    warnings: list[str] = []
    if not overrides:
        return panel_set, warnings
    if overrides.get("source_sha256") and source_sha256 and overrides["source_sha256"] != source_sha256:
        warnings.append("manual overrides are stale: source checksum changed")
        return panel_set, warnings
    edited = 0
    by_index = {p.index: p for p in panel_set.pages}
    for entry in overrides.get("pages", []) or []:
        if not isinstance(entry, dict):
            continue
        try:
            index = int(entry.get("index", -1))
        except (TypeError, ValueError):
            continue
        page = by_index.get(index)
        if page is None:
            warnings.append(f"override for missing page index {index}")
            continue
        mode = str(entry.get("mode", "panels"))
        if bool(entry.get("approved", False)):
            page.review_required = False
            page.review_severity = "none"
            page.review_reasons = []
        if mode == "full-page":
            page.panels = []
            page.review_required = False
            page.review_severity = "none"
            page.review_reasons = []
            edited += 1
            continue
        if mode != "panels":
            warnings.append(f"page {index + 1}: unknown override mode {mode!r}")
            continue
        panels: list[Panel] = []
        for ordinal, raw in enumerate(entry.get("panels", []) or [], start=1):
            if not isinstance(raw, dict):
                continue
            rect_value = raw.get("rect", raw.get("source"))
            if rect_value is None:
                continue
            try:
                rect = Rect.from_dict(rect_value)
            except Exception:  # noqa: S112 - skip malformed override entries
                continue
            viewport_value = raw.get("viewport")
            viewport = None
            if viewport_value is not None:
                try:
                    viewport = Rect.from_dict(viewport_value, name="viewport")
                except Exception as exc:
                    warnings.append(f"page {index + 1} panel {ordinal}: {exc}")
                    continue
            panel = Panel(
                id=str(raw.get("id") or f"m{index + 1:04d}-{ordinal:03d}"),
                ordinal=int(raw.get("ordinal", ordinal)),
                source=rect,
                viewport=viewport,
                provenance=PanelSource(
                    detector="manual", detector_version="1", method="manual",
                    confidence=1.0, manual_override=True,
                ),
            )
            try:
                panel.ensure_geometry(page.width, page.height, margin=margin)
            except Exception as exc:
                warnings.append(f"page {index + 1} panel {ordinal}: {exc}")
                continue
            panels.append(panel)
        page.panels = sorted(panels, key=lambda p: p.ordinal)
        for i, panel in enumerate(page.panels, start=1):
            panel.ordinal = i
        page.review_required = False
        page.review_severity = "none"
        page.review_reasons = []
        edited += 1
    if overrides.get("book_approved"):
        for page in panel_set.pages:
            page.review_required = False
            page.review_severity = "none"
            page.review_reasons = []
        edited += 1
    if edited:
        panel_set.validate(margin=margin)
        warnings.append(f"applied manual overrides to {edited} page(s)")
    return panel_set, warnings


def write_default_overrides(path: Path | str, source_sha256: str | None,
                            pages: list[dict[str, Any]] | None = None) -> Path:
    data: dict[str, Any] = {
        "schema": OVERRIDE_SCHEMA,
        "version": OVERRIDE_VERSION,
        "source_sha256": source_sha256,
        "pages": pages or [],
    }
    return save_overrides(path, data)
