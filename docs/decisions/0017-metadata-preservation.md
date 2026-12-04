# 0017 — Metadata preservation and optional enrichment

- Status: implemented locally; no release/deployment/device test
- Date: 2026-12-04

## Decision

ComicInfo.xml fields and exact source series/volume/chapter text are preserved
in `book_metadata`, `metadata.json` and an exact raw sidecar. The filename
parser is separate from author resolution and never produces an author.
Metadata precedence is override → ComicInfo → filename/parent → confirmed
provider → defaults, with provider fields filling only missing values.

Mangarr is optional and uses only its authenticated public `/api/v1`; AniList
and MangaUpdates are optional public enrichment sources. Series responses are
cached in persistent `/config/metadata-cache.db`; API keys are environment-only
and never persisted/exposed. The actual source cover is always preferred.

## Consequences

The accepted RC4 detection/framing/Guided View and KFX image bytes remain
unchanged. External failures only produce warnings. Exact special values are
preserved in OPF identifiers/custom metadata; Calibre’s numeric series index is
derived only when representable.
