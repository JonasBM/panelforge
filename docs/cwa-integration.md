# Persistent PanelForge → CWA integration

Date: 2026-12-04. Implemented and tested against the upstream
`crocodilestick/calibre-web-automated:latest` image (CWA `v4.0.8`, Calibre
`9.1.0`, image digest
`sha256:5e00373854247750cc3e4479b492ae09293ff5e06ed10177f226634d97888679`)
with isolated config, ingest and library directories. Not deployed to the
production CWA instance.

## 1. Decision

PanelForge writes each completed KFX into CWA's normal ingest directory and
keeps its OPF/cover in a shared sidecar store. A small Calibre metadata-reader
plugin reads the sidecar by KFX SHA-256 before CWA's normal `calibredb add`.
CWA therefore performs the import and organization itself.

This path:

- does not run an external `calibredb` writer;
- does not read or write CWA's private database;
- does not rewrite the KFX;
- leaves ordinary KFX/non-PanelForge imports unchanged;
- remains disabled by default.

## 2. KFX Input investigation

The upstream CWA image does **not** contain the third-party KFX Input plugin.
`calibredb --version` reports `calibre 9.1`; the plugin list has no KFX reader.

Without a KFX metadata reader, Calibre derives metadata from the filename. In a
real CWA-image test, `Fullmetal Alchemist - Vol. 06.kfx` became title
`Fullmetal Alchemist`, author `Vol. 06`, no series/identifiers and no source
cover. The existing KFX Input plugin is also insufficient on its own: RC5 KFX
carries the title/author/publisher/language/description fields, but not the
PanelForge series/index, provider identifiers, OPF cover or exact volume/chapter
tokens. The OPF sidecar is required.

## 3. Installed Calibre plugins

Two narrowly scoped plugins are produced from `src/panelforge/cwa_plugin/` and
installed as ordinary Calibre plugin ZIPs:

1. **PanelForge Metadata Reader** — a `MetadataReaderPlugin` for `kfx`. It
   computes the KFX SHA-256, looks for
   `<PANELFORGE_CWA_DIR>/sidecars/<sha>.json`, verifies the KFX/OPF/cover
   hashes, parses the OPF with Calibre's native OPF reader, attaches the source
   cover and returns the metadata. If no matching sidecar exists, it returns an
   empty metadata object so Calibre's normal filename metadata is preserved.
2. **PanelForge CWA Receipt** — a `FileTypePlugin` that never edits metadata.
   After a successful add it verifies that the library record carries the
   matching PANELFORGE identifier and writes
   `<PANELFORGE_CWA_DIR>/receipts/<sha>.json` with the CWA book id.

The metadata reader fixes the duplicate problem: Calibre sees the correct
title/author/series before applying CWA's duplicate policy. With CWA
`auto_ingest_automerge=ignore`, repeated publication of the same KFX is skipped
and no second record is created.

The plugin ZIPs and Calibre registry (`customize.py.json`) are written by
PanelForge into the mounted CWA Calibre config. This uses Calibre's supported
persistent plugin configuration; no `calibre-customize`, pip install, shell
script or CWA database access is used at runtime. Existing registry entries are
preserved and a file lock serialises the merge.

## 4. Handoff layout

```text
PanelForge side                    CWA side
-----------------                  --------
/cwa-book-ingest/<book>.kfx  ───►  /cwa-book-ingest/<book>.kfx
/cwa-handoff/sidecars/<sha>.json   /config/panelforge-cwa/sidecars/<sha>.json
/cwa-handoff/sidecars/<sha>.opf   /config/panelforge-cwa/sidecars/<sha>.opf
/cwa-handoff/sidecars/<sha>.cover.<ext>
/cwa-handoff/receipts/<sha>.json ◄─ written by the receipt plugin
```

The host paths are configured through the Unraid WebUI; the container paths are
PanelForge settings. The plugin default root is
`/config/panelforge-cwa` and can be overridden with `PANELFORGE_CWA_DIR` in the
CWA container. The sidecar is written and fsynced before the KFX is atomically
renamed into the ingest directory.

`KFX bytes are copied unchanged. OPF and cover bytes are copied unchanged; the
metadata reader verifies both checksums before applying them.`

## 5. Persistent outbox and retries

Migration v4 adds `cwa_handoff`:

```text
book_id, kfx_sha256, ingest_name, sidecar_name, status, attempts,
last_error, cwa_book_id, submitted_at, confirmed_at, updated_at
```

States are `pending`, `submitted`, `confirmed`, `failed`.

- The worker submits immediately after a successful KFX publication.
- A 15-second reconciliation loop (API process) checks receipts and marks
  `confirmed`.
- If a submitted ingest file disappears without a receipt, the KFX is retried
  after the configured interval until `max_attempts`.
- A missing plugin/sidecar, a KFX checksum mismatch, or a missing CWA mount is
  recorded as a failed outbox row with a clear error; it never fails the core
  conversion.
- Existing completed books can be submitted from **Settings → Submit completed
  books to CWA**. This reuses published KFX/OPF/cover/metadata and never runs
  detection.

## 6. Required CWA settings

In CWA **Settings → CWA Settings**:

1. Add `KFX` to **Auto-Convert ignored formats**. Auto-convert can remain on for
   ordinary ebooks; KFX is imported as-is.
2. Set **duplicate handling** to `ignore` for idempotent repeated publication.
   `new_record` will create duplicates; `overwrite` is not recommended because
   Calibre does not consistently refresh the metadata of a merged KFX record.

CWA's metadata enforcement service only supports EPUB/AZW3, so it does not
alter KFX metadata. Do not put KFX in the auto-ingest ignored list.

## 7. Unraid deployment

All changes are through the Unraid WebUI; no host `docker` commands, runtime
installs or scripts.

Add these **PanelForge** path mappings (host paths are examples; use the actual
CWA appdata/ingest paths):

| Host | Container | Mode |
|---|---|---|
| CWA ingest folder | `/cwa-book-ingest` | RW |
| `<CWA appdata>/.config/calibre` | `/cwa-calibre-config` | RW |
| `<CWA appdata>/panelforge-cwa` | `/cwa-handoff` | RW |

CWA already maps `<CWA appdata>` to `/config`, so it sees the handoff directory
as `/config/panelforge-cwa` and its existing Calibre config as
`/config/.config/calibre`. No CWA path mapping is needed for the sidecars.

Set the PanelForge CWA variables or Settings values:

```text
PANELFORGE_CWA_ENABLED=true
PANELFORGE_CWA_INGEST_DIR=/cwa-book-ingest
PANELFORGE_CWA_HANDOFF_DIR=/cwa-handoff
PANELFORGE_CWA_CALIBRE_CONFIG_DIR=/cwa-calibre-config
PANELFORGE_CWA_PLUGIN_DIR=/config/.config/calibre/plugins
```

Then:

1. Configure the two CWA settings above.
2. In PanelForge **Settings → CWA Calibre plugin**, click **Install / repair
   CWA plugin**. This writes the two ZIPs and merges the registry. CWA's next
   `calibredb add` loads them; no CWA restart is required, though a restart is
   harmless.
3. Enable **automatic CWA handoff**.
4. Optionally click **Submit completed books to CWA** for existing outputs.
5. Check **Settings → CWA integration** status counts and the book page/outbox
   errors.

If the CWA Calibre config cannot be mounted RW, do not fall back to an
uncoordinated external `calibredb` writer.

## 8. Test evidence (real CWA image)

Tested with `crocodilestick/calibre-web-automated:latest` (CWA v4.0.8,
Calibre 9.1.0), isolated `/config`, `/cwa-book-ingest`, `/calibre-library`:

- Metadata reader applied title `Fullmetal Alchemist - Vol. 06`, author
  `ARAKAWA Hiromu`, series `Fullmetal Alchemist`, index `6.0`, AniList
  `30025`, MangaUpdates `19001585632`, PANELFORGE identifiers and exact
  `PANELFORGE-VOLUME=06`.
- Source cover was byte-identical after import
  (`c0586da31f20b15f21a8b35d85f5f37d0203ee3b95363b4c0428ba6d6743e6bf`).
- Imported library KFX was byte-identical to the generated KFX
  (`f5397d01df4894666083c0ce2cf356140017e22b7fe104e81953a2840e3876b0`).
- Repeating the same publication produced one library record.
- A KFX with no PanelForge sidecar retained Calibre's normal filename metadata
  (`Ordinary KFX`, author `Some Author`) and no PanelForge identifiers.
- The receipt plugin recorded the CWA book id for a fresh import; the
  PanelForge outbox marks it confirmed through reconciliation.

No fake `calibredb` or fake CWA runtime was used for these checks. The
isolated-library unit tests use synthetic bytes for outbox/state coverage.

## 9. Limitations and remaining blockers

- CWA has no public Calibre-plugin-install endpoint. PanelForge installs the
  plugin through the mounted Calibre config/registry, which is a persistent
  supported Calibre plugin configuration but requires a RW config mapping and
  the user's explicit **Install / repair** action.
- The integration trusts the CWA WebUI settings; PanelForge cannot read
  `cwa.db` to verify `ignore_convert_kfx` and `ignore`.
- A KFX re-export with different bytes is not an update path while CWA duplicate
  handling is `ignore`; the existing record is kept and the new outbox row may
  need manual resolution. Identical repeated publication is idempotent.
- CWA's ingest watcher can print a harmless `kindle-epub-fixer` "not a zip"
  warning for KFX; it falls back to importing the original.
- No physical-Kindle test is added by this integration.

## 10. Optional EPUB for CWA email delivery

Not implemented in this milestone; no placeholder/empty book is created.

The smallest supported route is a real fixed-layout EPUB generated from the
original page images with the same OPF metadata (title, authors, series,
series_index, provider identifiers, source cover), imported by CWA's native EPUB
reader. KFX remains in PanelForge `/output` for USB delivery. This needs no
Calibre plugin and preserves KFX bytes.

If one CWA record must hold both formats, the next step would be:

1. import the real EPUB through CWA;
2. obtain the CWA book id from a receipt (the receipt plugin can be extended to
   EPUB);
3. submit KFX with CWA's supported `.cwa.json` sidecar action `add_format` and
   that book id.

That would still use CWA's ingest service and avoid external `calibredb`
writers. It is not implemented because it requires a tested EPUB generator and
a second CWA ingestion pass with book-id association; creating placeholder books
would not satisfy the requirement.
