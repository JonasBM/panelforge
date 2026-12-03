"""Detector interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import PageDescriptor, PanelSet


@dataclass
class DetectorResult:
    panel_set: PanelSet
    warnings: list[str] = field(default_factory=list)
    pages_requiring_review: list[int] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


class Detector(Protocol):
    name: str

    def detect(
        self,
        pages: list[PageDescriptor],
        *,
        direction: str,
        metadata: dict[str, str],
    ) -> DetectorResult: ...
