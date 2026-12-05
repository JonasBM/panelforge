"""Stable logical book identity, separate from source revisions."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


def normalize_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold().strip()
    text = re.sub(r"\s+", " ", text)
    return text


def canonical_identifier(value: str | None) -> str:
    """Canonical exact representation for numeric volume/chapter identifiers.

    ``01`` and ``1`` are equal, ``0391`` and ``391`` are equal, and decimals
    are compared exactly (``1.50`` -> ``1.5``) without floats. Non-numeric
    special/range labels keep a normalized text form.
    """
    text = unicodedata.normalize("NFKC", value or "").strip()
    if not text:
        return ""
    try:
        number = Decimal(text)
    except InvalidOperation:
        return normalize_key(text)
    if not number.is_finite():
        return normalize_key(text)
    return format(number.normalize(), "f")


def canonical_volume(value: str | None) -> str:
    return canonical_identifier(value)


def canonical_chapter(value: str | None) -> str:
    return canonical_identifier(value)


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
    def canonical_volume(self) -> str:
        return canonical_volume(self.volume)

    @property
    def canonical_chapter(self) -> str:
        return canonical_chapter(self.chapter)

    @property
    def key(self) -> str:
        return json.dumps({
            "series": normalize_key(self.series),
            "edition": normalize_key(self.edition),
            "language": normalize_key(self.language),
            "publication_type": normalize_key(self.publication_type),
            "volume": self.canonical_volume,
            "chapter": self.canonical_chapter,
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
