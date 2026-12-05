# Manga organization and virtual volumes

Date: 2026-12-05. Implemented as a read-only planning layer plus ordered
multi-archive worker inputs. No permanent intermediate CBZ is created.

## Logical identity

`panelforge.organization.identity.LogicalIdentity` derives a stable UUID from:

```text
series, edition, language, publication_type, volume, chapter, chapter_kind
```

It is separate from source/output revisions. Existing archive books retain their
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
   exact chapter token and proposed as a virtual volume. A Mangarr chapter list
   is used for completeness; without it, completeness is unknown, not guessed.
4. Unknown volume assignments remain standalone chapters and are marked
   ambiguous. Specials/extras are standalone; a volume number is never assumed
   to equal a chapter number.
5. A per-series chapter-first policy is supported; it selects chapters instead
   of volume archives and reports the unselected volume archives.

The preview (`GET /api/plan`, `/plan`) is read-only. `POST /api/plan/queue`
requires explicit confirmation and selected logical ids. No whole-library queue
is started by scanning.

## Virtual-volume conversion

The planner creates a `books` row with `source_kind=virtual` and a
`.pfvirtual` relative path, plus ordered `book_sources`. The worker:

- verifies every source archive SHA-256 and page order;
- reuses each chapter's valid cached panel set and offsets page/panel ids;
- falls back to detection over the concatenated pages only when any chapter
  cache is unavailable;
- preserves source page bytes, RTL/LTR direction, framing and the existing KFX
  exporter;
- publishes one KFX/OPF/cover under `/panelforge/Books` with source provenance
  in the manifest/report.

No intermediate CBZ is written. The source archives remain read-only.

## AVIF

Pillow 13 AVIF support is detected at decode time. `.avif` is accepted as a
page suffix; AVIF pages are decoded and normalized to high-quality RGB JPEG,
while existing JPEG/PNG pass-through behavior is unchanged.

## Storage consolidation

New installs use `/panelforge/Books` and `/panelforge/Metadata`. Existing RC6
settings with `/output` and `/metadata` remain valid while those paths exist;
the loader switches only when the old paths are absent and `/panelforge` is
mounted. No file move is required if the host parent is remapped. The optional
CWA exchange is the only additional mount.

## Limitations

- Mangarr's chapter-to-volume mapping is used only when unique; ambiguous
  mappings are reported.
- Volume completeness without Mangarr detail is unknown.
- Changed-content revisions of a published logical book are conflicts, not
  silent overwrites.
- Chapter-first policy is a planning/queue choice, not an automatic migration
  of existing outputs.
