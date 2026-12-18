# Manga organization and virtual volumes

Date: 2026-12-05. Implemented as a read-only planning layer plus ordered
multi-archive worker inputs. No permanent intermediate CBZ is created.

## Logical identity

`panelforge.organization.identity.LogicalIdentity` derives a stable UUID from:

```text
series, edition, language, publication_type, volume, chapter, chapter_kind
```

Numeric volume and chapter keys are canonicalized with exact decimal semantics
before identity/matching (`01` = `1`, `0391` = `391`, `1.50` = `1.5`); display
tokens remain separate. Special/range labels stay textual. The identity is
separate from source/output revisions. Existing archive books retain their
source-derived KFX identity and add a `PANELFORGE-LOGICAL` OPF identifier; this
does not change KFX/Guided View bytes. Virtual volumes use an ordered composite
of source SHA-256 values.

Database migration v5 adds:

- `logical_books` — book id → logical id, source kind, edition, publication type;
- `book_sources` — ordered source book ids, archive SHA-256, page ranges;
- `source_suppressions` — chapter archives excluded because a volume archive or
  virtual volume owns their pages.

## Planning rules

The default policy is volume-first:

1. A complete volume archive with a volume identity is selected when it is the
   unique candidate. Multiple candidates are surfaced as alternate/ambiguous;
   the planner does not silently merge editions.
2. Chapter archives mapped to a selected volume (by volume token or Mangarr
   detail) are suppressed. They are never converted in addition to the volume.
3. If no volume archive exists, chapters with a known volume are ordered by
   canonical chapter number and proposed as a virtual volume. Mangarr membership
   is validated per volume. Provider unavailable, authentication failure,
   unmatched series, missing membership, missing chapters, open/incomplete
   volumes and complete volumes are reported distinctly; a virtual volume is
   complete only when provider membership positively contains every required
   chapter.
4. Full chapters and their decimal split archives are resolved using provider
   membership/titles and source page counts. A full+split duplicate is not
   concatenated; the alternate sources are retained in the suppressed list with
   a reason. Without reliable evidence the sources remain, the volume is marked
   `overlap_unresolved`, and it cannot be queued. Decimal numbering alone never
   drops a source.
5. Unknown volume assignments remain standalone chapters and are marked
   ambiguous under strict volume-first. Specials/extras are standalone; a
   volume number is never assumed to equal a chapter number. A special edition
   booklet keeps its parent series and distinct volume/special identity.
6. Per-series publication modes:
   - `volume` (default): strict volume-first as above. Unmapped chapters are
     ambiguous and blocked.
   - `mixed`: selects physical volume archives, suppresses chapters covered by
     those volumes, and publishes every remaining chapter standalone. It does
     not synthesize virtual volumes. This is intended for ongoing series where
     recent chapters are not yet collected into volumes.
   - `chapter`: publishes every chapter standalone (and reports volume archives
     as unselected), intended for chapter-only/webtoon series or when chapter
     releases are preferred.
   The mode is stored in `series_settings.publication_mode` and used by the
   planner, Library, queue authority and scanner automation. Saving an
   unrelated review-policy or alias change preserves the mode.
7. Series aliases are applied from existing library settings; verified provider
   identifiers are used ahead of title matching, and normalized folder/title
   matching handles punctuation variants without fuzzy merging of distinct
   series, languages or editions.

The preview (`GET /api/plan`, `/plan`) is read-only and supports series/status
filters. Each item has a ready flag and explicit status/reasons; only ready
items render queue checkboxes, and both API and UI queue actions reject
incomplete or ambiguous selections. The API/HTML planner share one bulk query
and precomputed Mangarr mapping pass. `POST /api/plan/queue` requires explicit
confirmation and selected logical ids. No whole-library queue is started by
scanning.

## Virtual-volume conversion

The planner creates a `books` row with `source_kind=virtual` and a
`.pfvirtual` relative path, plus ordered `book_sources`. The worker:

- verifies every source archive SHA-256 and page order/composite checksum;
- resolves volume-level metadata through the same `resolve_metadata` pipeline
  used by physical volumes, seeded by the planner's canonical title, series,
  volume, edition and language; chapter-level metadata cannot override that
  identity; provider author/language/IDs are added when available;
- reuses the virtual book's own cached detection when its composite checksum,
  page count/order and detector identity match, even if metadata or
  export-only framing settings changed;
- applies manual overrides to the cached virtual panels;
- falls back to assembled chapter caches when the virtual cache is absent or
  invalid, and detects only when neither cache is valid; the invalid-cache
  reason is reported in warnings/report;
- preserves source page bytes, RTL/LTR direction, framing and the existing KFX
  exporter;
- publishes one KFX/OPF/cover under `/panelforge/Books` with source provenance
  in the manifest/report.

Review-blocked publications store detection and metadata but no output path or
checksum, emit `review_blocked` instead of `published`, and never hand off to
CWA. Only a committed, validated output is eligible for CWA; handoff outcomes
are recorded as events.

No intermediate CBZ is written. The source archives remain read-only.

## AVIF

Pillow 13 AVIF support is detected at decode time. `.avif` is accepted as a
page suffix; AVIF pages are decoded and normalized to high-quality RGB JPEG,
while existing JPEG/PNG pass-through behavior is unchanged.

## Storage consolidation

PanelForge uses `/panelforge/Books` and `/panelforge/Metadata`. The optional
CWA exchange is the only additional mount.

## Limitations

- Mangarr's chapter-to-volume mapping is used only when unique; ambiguous
  mappings are reported.
- Volume completeness without Mangarr detail is unknown.
- Changed-content revisions of a published logical book are conflicts, not
  silent overwrites.
- Chapter-first policy is a planning/queue choice, not an automatic migration
  of existing outputs.
