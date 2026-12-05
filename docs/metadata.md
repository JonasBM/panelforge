# Metadata preservation and enrichment

Date: 2026-12-04. Local implementation only; no release, deployment or
physical-Kindle test.

## Sources and precedence

PanelForge keeps exact source values and fills only missing fields:

1. explicit CLI/UI metadata overrides;
2. ComicInfo.xml;
3. filename/parent-folder parsing;
4. confirmed Mangarr series/chapter data;
5. MangaUpdates/AniList series metadata;
6. defaults.

External metadata never overwrites a non-empty ComicInfo value. Authors are
never derived from a filename, folder, series title or AniList staff.
MangaUpdates authors are used only after a confirmed series match. This is why
`Fullmetal Alchemist - Vol. 06` can never produce `Vol. 06` as an author.

Exact `volume` and `chapter` strings are preserved separately from numeric
sort values. `06`, `10.5`, `10.5-11`, `Extra 1` and `One-shot` remain the
display values; only numeric values are used for sort/index fields.

## ComicInfo.xml

The safe `defusedxml` parser now reads the standard bibliographic fields
including Year/Month/Day, Genre, Tags, Web, Notes, Characters, StoryArc,
alternate series/number, creator roles and ratings. The raw XML bytes and
SHA-256 are retained on `BookArchive`. The service writes the exact original
bytes to the book metadata directory as `ComicInfo.xml`; publication and audit
never rewrite or reformat it.

## Filename parser

`panelforge.metadata.filenames.parse_filename()` replaces the old chapter-only
scanner regex. It recognizes volume-only names, combined volume/chapter names,
decimals, ranges and specials, preserves exact tokens and uses the containing
folder when a leading token is metadata. It deliberately has no author output.

Examples:

| Filename | Parent | Result |
|---|---|---|
| `Fullmetal Alchemist - Vol. 06` | `Fullmetal Alchemist` | series `Fullmetal Alchemist`, volume `06` |
| `Vol. 06 - Ch. 001` | `Fullmetal Alchemist` | series `Fullmetal Alchemist`, volume `06`, chapter `001` |
| `Series - Ch. 12.5` | any | chapter `12.5` |
| `Series - Vol. 06 - Extra 2` | any | volume `06`, special chapter `Extra 2` |

## Optional providers

Metadata enrichment is opt-in (`metadata.enabled`, edited in Settings;
`PANELFORGE_METADATA_ENRICH` only seeds a brand-new installation). Provider
failures are warnings and never fail conversion.

- **Mangarr** uses the public authenticated API only: `/api/v1/series` and
  `/api/v1/series/{id}` with `X-Api-Key`; never a database connection. The
  Mangarr URL is saved in Settings and must not contain embedded credentials.
  `PANELFORGE_MANGARR_API_KEY` is environment-only and is never persisted,
  returned or logged. Matching is by stable AniList/MangaUpdates IDs first,
  then exact folder name, then title/alt-title, with chapter/file matching for
  ambiguity. Ambiguous matches are not applied.
- **MangaUpdates** supplies authors, description, year, genres and status.
- **AniList** supplies titles, description, year, genres and totals. AniList
  staff is not used as an author source.

Series-level responses are cached in `/config/metadata-cache.db` with TTL and
stale-on-error fallback. A library scan performs local parsing only; provider
network calls happen lazily when a book is converted or metadata is refreshed.

## Secrets and persistence

The Mangarr API key is never written to `settings.json`, the metadata cache,
the database, logs or API responses. Settings expose only
`api_key_configured`. On Unraid, set `PANELFORGE_MANGARR_API_KEY` as a masked
Docker variable in the container WebUI; it is persisted in the Unraid template,
not in PanelForge state. A root-owned `0600` env file supplied through the
WebUI's extra parameters is a stronger separation where supported. Rotate the
key in Mangarr and the container variable together. Metadata cache and book
metadata live under the existing persistent `/config` mount, so they survive
Docker recreation. No runtime Calibre/CWA installation is introduced.
