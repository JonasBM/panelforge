"""Stable logical book identity, separate from source revisions."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any


def normalize_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold().strip()
    text = re.sub(r"\s+", " ", text)
    return text


@dataclass(frozen=True)
class LogicalIdentity:
    series: str
    edition: str = ""
    language: str = ""
    publication_type: str = "manga"
    volume: str = ""
    chapter: str = ""
    chapter_kind: str = "none"

    @property
    def key(self) -> str:
        return json.dumps({
            "series": normalize_key(self.series),
            "edition": normalize_key(self.edition),
            "language": normalize_key(self.language),
            "publication_type": normalize_key(self.publication_type),
            "volume": self.volume.strip(),
            "chapter": self.chapter.strip(),
            "chapter_kind": self.chapter_kind,
        }, sort_keys=True, separators=(",", ":"))

    @property
    def logical_id(self) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "panelforge:logical:" + self.key))

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_id": self.logical_id,
            "series": self.series,
            "edition": self.edition,
            "language": self.language,
            "publication_type": self.publication_type,
            "volume": self.volume,
            "chapter": self.chapter,
            "chapter_kind": self.chapter_kind,
        }


def source_revision_id(source_sha256s: list[str]) -> str:
    """A revision identity for one or more ordered source archives."""
    import hashlib
    text = "\n".join(str(x) for x in source_sha256s)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
