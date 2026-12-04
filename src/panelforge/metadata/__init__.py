"""Bibliographic metadata preservation, enrichment and OPF export."""

from .filenames import FilenameInfo, normalize_series_key, parse_filename
from .merge import merge_metadata
from .model import BookMetadata, ExternalIds, MatchInfo
from .opf import build_opf

__all__ = [
    "BookMetadata",
    "ExternalIds",
    "FilenameInfo",
    "MatchInfo",
    "build_opf",
    "merge_metadata",
    "normalize_series_key",
    "parse_filename",
]
