# PanelForge v0.1.0-rc.12 — canonical planning and membership validation

Project version: `0.1.0rc12`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.12` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.12` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Source commit | `3076fba` |
| Published digest | `sha256:00f193ccecfabc62a0c96d66f987d61dc0b36ca42690265cd686dbcd14e15926` |

## 1. Canonical publication identities

- Numeric volume/chapter identifiers are canonicalized with exact decimal
  semantics before grouping, matching, sorting, suppression and logical-ID
  generation (`01` = `1`, `0391` = `391`, `1.50` = `1.5`).
- Display tokens stay separate from the canonical identity.
- Special/range labels remain textual.
- A physical volume and a virtual volume cannot be planned independently under
  the same canonical publication identity.
- Repeated planning is deterministic.

## 2. Mangarr membership

- The implementation uses the existing Mangarr client and RC11 credential
  store. The `/api/v1/series` and detail response contract is normalized for
  numeric (float) chapter numbers and integer/null volumes.
- Provider states are explicit: disabled/unavailable, authentication failure,
  series unmatched, membership unavailable, missing chapters, open/incomplete
  volume, overlap unresolved and complete.
- HxH chapters 391–400 form volume 38 only when Mangarr membership confirms the
  complete set.
- Complete is never assumed without positive provider membership.

## 3. Split chapters and editions

- Full chapters and decimal split archives are compared using provider
  membership/titles and source page counts.
- When they are alternate representations, the full chapter is selected and the
  split archives are retained in the suppressed list with a traceable reason;
  they are not concatenated.
- Unresolved overlaps remain queued sources, are marked `overlap_unresolved`,
  and cannot be queued.
- Physical volumes suppress mapped chapters; all source archives remain
  accounted for.
- Special-edition booklets keep their parent series and a distinct volume/
  special identity.

## 4. Series identity

- Existing series aliases are applied per source library.
- Verified Mangarr/AniList/MangaUpdates IDs take precedence over title matching.
- Normalized folder/title matching resolves punctuation variants such as
  `Demon Slayer Kimetsu no Yaiba` vs `Demon Slayer: Kimetsu no Yaiba`.
- No fuzzy merge of distinct series, editions or languages.
- Edition/type markers are read from containing folders, not arbitrary words in
  archive names.

## 5. Planner usability

- Items carry `ready`, `membership_status`, a display status label and reasons.
- Only ready items render queue checkboxes; API and UI queue actions reject
  incomplete/ambiguous selections.
- `/plan` supports series and status filters.
- Empty, physical, virtual, suppressed, ambiguous and filtered pages are
  covered by authenticated HTML tests.

## 6. Verification

- Full pytest suite: **215 passed**
- ruff clean
- Real-source evidence simulation (2,621 archives from the supplied library
  listing and recorded Mangarr details): no duplicate logical IDs, no duplicate
  canonical volume keys, HxH 38 complete, open Daemons volume 15 distinct.
- Built-container WebUI test with a live Mangarr HTTP mock, RC11 credentials,
  physical/virtual/split/ambiguous archives:
  - authenticated `/plan` HTTP 200;
  - HxH 38 complete/ready; Daemons 14 selected only full 53/54 with split parts
    traceably suppressed;
  - filters and unresolved-queue rejection worked;
  - no automatic conversion, archives byte-identical, credentials survived
    recreation.
- Planner benchmark with 2,621 synthetic books: plan ~40 ms, `/plan` ~72 ms.
- Final image built; version and `latest` share digest
  `sha256:00f193ccecfabc62a0c96d66f987d61dc0b36ca42690265cd686dbcd14e15926`
  after build-test passed.

## 7. Not changed

Detection, conversion, KFX/Guided View structures, authentication, CWA
architecture, Docker mappings/variables and source archives.
