"""Manual panel input and the explicit full-page fallback.

``ManualDetector`` validates a user-authored JSON file against the archive and
produces the canonical PanelSet. It is the Phase 1 detector; the synthetic
proof-of-concept uses it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import PanelDataError
from ..models import PageDescriptor, PanelSet
from .base import DetectorResult


@dataclass
class ManualDetector:
    spec: dict[str, Any]
    name: str = "manual"

    @classmethod
    def from_path(cls, path: Path | str) -> ManualDetector:
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise PanelDataError(f"cannot read panel spec {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise PanelDataError(f"invalid JSON in {path}: {exc}") from exc
        return cls(spec=data)

    def detect(
        self,
        pages: list[PageDescriptor],
        *,
        direction: str,
        metadata: dict[str, str],
        margin: float = 0.03,
    ) -> DetectorResult:
        panel_set = PanelSet.from_manual_spec(
            self.spec,
            pages,
            direction=direction,
            title=metadata.get("title", ""),
            author=metadata.get("author", ""),
            publisher=metadata.get("publisher", ""),
            language=metadata.get("language", "en"),
            margin=margin,
        )
        review = [p.index for p in panel_set.pages if p.review_required]
        return DetectorResult(panel_set=panel_set, pages_requiring_review=review)


@dataclass
class FullPageDetector:
    """Explicit fallback: every page is one full-page reading unit, no panels.

    This is reported as a warning, never silently substituted for a failed
    detection.
    """

    name: str = "full-page"

    def detect(
        self,
        pages: list[PageDescriptor],
        *,
        direction: str,
        metadata: dict[str, str],
        margin: float = 0.03,
    ) -> DetectorResult:
        spec = {"reading_direction": direction, "pages": []}
        panel_set = PanelSet.from_manual_spec(
            spec,
            pages,
            direction=direction,
            title=metadata.get("title", ""),
            author=metadata.get("author", ""),
            publisher=metadata.get("publisher", ""),
            language=metadata.get("language", "en"),
            margin=margin,
        )
        return DetectorResult(
            panel_set=panel_set,
            warnings=[
                "full-page fallback selected: the output has no guided panels",
                "no automatic panel detection was performed",
            ],
        )
