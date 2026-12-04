# Calibre CLI fallback and CWA boundary

Date: 2026-12-04. The primary PanelForge → CWA path is the integrated CWA
ingest + Calibre metadata-reader plugin design in
[cwa-integration.md](cwa-integration.md). It was tested against the upstream CWA
`v4.0.8` image with Calibre 9.1.0.

This page records the manual `calibredb` fallback only. The PanelForge service
does **not** use that fallback and never writes a live CWA library.

## Integrated path (primary)

```text
PanelForge completed KFX
  → sidecar store: OPF + actual cover + SHA-256 manifest
  → atomic copy into CWA /cwa-book-ingest
  → CWA normal ingest (`calibredb add --automerge ignore`)
  → PanelForge Calibre metadata-reader plugin reads sidecar by KFX SHA
  → CWA stores correct metadata/cover and import receipt
```

No external `calibredb` writer and no CWA database access. See
[cwa-integration.md](cwa-integration.md) for deployment, settings, outbox
retries and test evidence.

## Manual fallback

Calibre's public CLI can ingest explicit OPF metadata and attach an existing
KFX without conversion:

```bash
calibredb add --empty --library-path "$LIBRARY" \
  --title "$TITLE" --identifier "PANELFORGE:$UUID"
calibredb set_metadata "$BOOK_ID" "$BOOK.opf" --library-path "$LIBRARY"
calibredb add_format "$BOOK_ID" "$BOOK.kfx" --library-path "$LIBRARY"
```

`set_metadata` reads the OPF and its guide/manifest cover. Because Calibre
resolves the relative cover href against both the OPF directory and the process
working directory, `scripts/calibre_import.py` runs `set_metadata` from the OPF
directory. Never run `ebook-convert` for this path.

The fallback helper is standalone and stdlib-only:

- finds an existing book by the exact `PANELFORGE` identifier before adding;
- reuses a partially imported book and completes missing metadata/format steps;
- attaches the KFX only when it is absent or its bytes differ under `--update`;
- verifies the stored KFX SHA-256 after import;
- supports `--dry-run`, `--metadata-only` (test fixtures only) and
  `--json-report`;
- never imports the PanelForge service and never opens Calibre's SQLite file.

The fallback is for an isolated maintenance library, not a live CWA library.

## Evidence status

| Claim | Evidence |
|---|---|
| Calibre 9.1.0 loads a metadata-reader plugin from the persistent registry and applies OPF series/index/identifiers/cover before add | source-code evidence + real upstream CWA/Calibre test |
| CWA `--automerge ignore` does not create a second record when the plugin supplies the same title/author | real upstream CWA test |
| KFX bytes are preserved through the plugin/CWA ingest path | real upstream CWA test (SHA-256 equal) |
| Ordinary non-PanelForge KFX keeps Calibre filename metadata | real upstream CWA test |
| Manual `add --empty`/`set_metadata`/`add_format` works without conversion | documented upstream; local fake-CLI control-flow test only |
| Direct external `calibredb` writes to a live CWA library are safe | **not established; do not do this** |

## CWA boundary

- The service writes only to CWA's documented ingest directory and to a shared
  sidecar store; CWA performs the import.
- The Calibre plugin consumes OPF/cover by KFX SHA-256 and does not alter KFX.
- The plugin writes a receipt for the PanelForge outbox; it does not modify
  metadata.
- CWA's private database is never accessed.
- CWA ingest must have `KFX` in **Auto-Convert ignored formats**; otherwise CWA
  invokes `ebook-convert` and fails without a KFX input plugin.
- CWA duplicate handling should be `ignore` for idempotent repeated
  publication. `new_record` creates duplicates; `overwrite` is not recommended
  because merged KFX metadata is not consistently refreshed.

Direct uncoordinated `calibredb` writes to a live CWA library remain unsafe:
CWA's ingest `ProcessLock` serializes ingest workers only and does not
coordinate with the web process or an external writer.

## Remaining blockers

1. Deploy the required PanelForge path mappings and run the explicit
   **Install / repair CWA plugin** action through the Unraid WebUI.
2. Verify the CWA WebUI settings `ignore_convert_kfx` and
   `auto_ingest_automerge=ignore` on the production instance; PanelForge cannot
   read `cwa.db` to confirm them.
3. Decide whether to add a real fixed-layout EPUB for CWA email delivery. This
   remains investigated but not implemented; see
   [cwa-integration.md](cwa-integration.md).
4. A KFX re-export with different bytes is not an update path while duplicate
   handling is `ignore`; identical repeated publication is idempotent.

## References

- Calibre CLI manual: <https://manual.calibre-ebook.com/generated/en/calibredb.html>
- Calibre source: `src/calibre/db/cli/cmd_{set_metadata,add_format,list,export}.py`
  and Calibre's plugin API.
- CWA source/README: <https://github.com/crocodilestick/Calibre-Web-Automated>
- CWA warning against direct downloads into `/cwa-book-ingest`.
