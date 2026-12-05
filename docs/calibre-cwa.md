# Calibre CLI fallback and CWA boundary

Date: 2026-12-05. The primary PanelForge → CWA path is the exchange/adapter
architecture in [cwa-integration.md](cwa-integration.md). This page records the
manual `calibredb` fallback only. The PanelForge service does not use it.

## Manual fallback

For an isolated maintenance library, Calibre's public CLI can ingest explicit
OPF metadata and attach an existing KFX without conversion:

```bash
calibredb add --empty --library-path "$LIBRARY" \
  --title "$TITLE" --identifier "PANELFORGE:$UUID"
calibredb set_metadata "$BOOK_ID" "$BOOK.opf" --library-path "$LIBRARY"
calibredb add_format "$BOOK_ID" "$BOOK.kfx" --library-path "$LIBRARY"
```

Never use this against a live CWA library and never run `ebook-convert` for the
PanelForge path. The service has no external library writer.

## Boundary

- PanelForge writes only `/exchange` and `/panelforge`; CWA owns ingestion and
  library mutation.
- The RC7 integration uses an administrator-installed Calibre metadata-reader
  plugin and a `CWA_INGEST_PROCESSOR_CMD` adapter.
- CWA's database, configuration and library are not accessed by PanelForge.
- CWA's original processor remains responsible for ordinary ebooks, backups,
  locking, conversion and history.
- The adapter never writes the Calibre library.

See [cwa-integration.md](cwa-integration.md) for deployment, identity,
confirmation and acceptance evidence.
