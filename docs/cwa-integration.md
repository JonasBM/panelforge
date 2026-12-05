# CWA exchange integration

Date: 2026-12-05. Implemented and validated against the official
`crocodilestick/calibre-web-automated:latest` image (CWA `v4.0.8`, Calibre
9.1.0, image digest
`sha256:5e00373854247750cc3e4479b492ae09293ff5e06ed10177f226634d97888679`)
using isolated config, ingest and library directories. Not deployed to
production.

## 1. Boundary

PanelForge writes only to the restricted `/exchange` mount:

```text
PanelForge /exchange               CWA /cwa-book-ingest/panelforge
.  incoming/<request>.kfx          same host files
.  .panelforge/requests/<request>.json
.  .panelforge/sidecars/<sha>.opf
.  .panelforge/sidecars/<sha>.cover.<ext>
.  .panelforge/confirmations/<request>.json   (adapter writes)
.  .panelforge/errors/<request>.json          (adapter writes)
```

The administrator installs two independent, versioned assets on the CWA side:

1. `PanelForgeMetadataReader-1.0.0.zip` — a Calibre metadata-reader plugin.
2. `panelforge_cwa_adapter-1.0.0.py` — a `CWA_INGEST_PROCESSOR_CMD` adapter.

PanelForge does **not** install either asset, does not read or write CWA
configuration, does not open CWA/Calibre databases and does not write the
Calibre library. The adapter delegates every ordinary file to CWA's original
`ingest_processor.py` and only intercepts requests carrying the PanelForge
schema.

Build the assets with:

```bash
python scripts/build_cwa_assets.py
# dist/cwa-assets/manifest.json
```

## 2. Adapter behavior

For ordinary ebooks (anything without a PanelForge request), the adapter runs
the original processor with the same argument and returns its exit code. The
CWA service still owns locking, queueing, conversion, backup, database updates,
post-batch refresh and history.

For a PanelForge request:

1. Verify the request is under `/exchange`; reject absolute/traversal paths.
2. Verify KFX, OPF and cover SHA-256 values and parse the OPF metadata.
3. Before delegation, check the Calibre plugin is installed.
4. Read the library only through `calibredb list` (no library write).
5. Reject multiple records carrying the logical identifier, an existing
   logical book with a different KFX revision, and an unrelated record with the
   same title/author. No filename-only fallback is allowed under `/exchange`.
6. Persist attempt state before delegation.
7. Delegate the KFX to the original CWA processor with the original locking and
   exit-code behavior.
8. Re-read the library and require exactly one matching logical/source
   identifier, the expected title, series, series index, identifiers and KFX
   SHA-256.
9. Write a durable confirmation or an uncertain/error record.

The adapter uses a local `flock` in addition to CWA's serialized watcher. It
never writes Calibre metadata or formats itself.

### Readiness lifecycle

`panelforge_cwa_adapter.py --self-check` verifies the exchange, library,
`calibredb`, original processor and metadata-reader plugin, then writes
`.panelforge/adapter-ready.json` with the adapter version, normalized plugin
version and `checked_at` timestamp. PanelForge rejects the file if:

- it is missing or `ready` is false;
- the adapter version is not the expected version;
- the plugin version is not the expected version;
- `checked_at` is missing, in the future, or older than
  `readiness_max_age_hours` (default 24, configurable).

The adapter also re-checks the plugin before every managed import. An old
readiness file is never proof of current compatibility. After updating CWA,
Calibre, the adapter or the metadata reader:

1. Disable PanelForge CWA handoff.
2. Replace the assets and reinstall the plugin with the CWA runtime user.
3. Run `--self-check` again.
4. Inspect `/api/cwa/status` or Settings → CWA integration for a fresh ready
   state and versions.
5. Re-enable handoff.

There is no additional monitoring service. PanelForge fails closed until a
fresh, valid readiness file exists.

### Identity

Every RC7 OPF carries:

- `PANELFORGE` — source-derived UUID (preserved for existing Kindle identity);
- `PANELFORGE-LOGICAL` — stable logical series/edition/language/volume/chapter
  UUID;
- provider identifiers and exact volume/chapter values.

The adapter prefers `PANELFORGE-LOGICAL`, falls back to the source-derived
`PANELFORGE` for legacy RC6 records, and treats multiple matches as uncertain.
KFX bytes are never changed.

## 3. CWA settings

Only the KFX conversion setting is required:

- Add `KFX` to **Auto-Convert ignored formats**.
- Leave duplicate handling at `new_record`; the adapter enforces identity
  before delegation and does not rely on global duplicate settings.

The CWA metadata enforcer supports EPUB/AZW3 only and does not modify KFX.

## 4. Outbox and recovery

The existing `cwa_handoff` table is retained. A request is content-addressed by
logical id and KFX SHA-256. Confirmation/error files drive the state:

```text
pending → submitted → confirmed
                    ↘ uncertain (automatic resubmission stops)
                    ↘ failed
```

- Repeated identical publication returns the existing confirmation without a
  new record.
- A lost confirmation is recovered by a new request; the adapter finds the
  existing logical record and confirms it without importing again.
- Changed KFX bytes for the same logical id are rejected as a conflict.
- Multiple matching identifiers and title/author collisions stop automatic
  import.
- The reconciliation loop retries submitted records after the configured
  interval and marks uncertain records for operator resolution.
- The adapter returns 2 when a request is not visible yet, allowing CWA's normal
  retry queue; it returns the original processor's exit code for delegation.

## 5. Deployment

PanelForge WebUI mappings (total mappings remain five):

| Host | Container | Mode |
|---|---|---|
| CWA ingest parent | `/exchange` | RW |
| PanelForge parent | `/panelforge` | RW |
| appdata | `/config` | RW |
| source library | `/input/manga` | RO |
| work | `/work` | RW |

CWA sees the exchange as `/cwa-book-ingest/panelforge`; no new CWA mapping is
required beyond its existing ingest mapping. Install the assets on the CWA side:

```text
/config/panelforge-assets/PanelForgeMetadataReader-1.0.0.zip
/config/panelforge-assets/panelforge_cwa_adapter-1.0.0.py
```

Persistent installation, in the CWA console as the runtime user (`abc`, which
carries the configured PUID/PGID; the official image's ingest service starts
with `s6-setuidgid abc`):

```sh
# CWA console, as abc:
HOME=/config /app/calibre/calibre-customize -a \
  /config/panelforge-assets/PanelForgeMetadataReader-1.0.0.zip
HOME=/config /app/calibre/calibre-customize -l
chmod 0755 /config/panelforge-assets/panelforge_cwa_adapter-1.0.0.py
```

`HOME=/config` makes Calibre persist the plugin in the container's
`/config/.config/calibre/plugins`, which is the CWA appdata mapping. The plugin
survives container recreation; it is not installed into the image or a
temporary `/root` directory. The assets directory and the exchange must be
readable/writable by `abc`, and the exchange must also be writable by
PanelForge's PUID/PGID (Unraid `nobody:users` = 99:100). PanelForge has no
access to `/config` or the Calibre configuration.

Set the CWA container variable:

```text
CWA_INGEST_PROCESSOR_CMD=/config/panelforge-assets/panelforge_cwa_adapter-1.0.0.py
```

Then run the readiness check once:

```sh
HOME=/config /config/panelforge-assets/panelforge_cwa_adapter-1.0.0.py --self-check
```

In PanelForge Settings → CWA integration, set the exchange directory and enable
handoff only after readiness is true. No PanelForge write into CWA config is
performed.

Removal is the inverse persistent procedure:

```sh
# CWA console, as abc:
HOME=/config /app/calibre/calibre-customize -r "PanelForge Metadata Reader"
# unset CWA_INGEST_PROCESSOR_CMD in the CWA container configuration
# remove /config/panelforge-assets and restart CWA
```

Disable PanelForge handoff before removal. The adapter readiness file should be
deleted with the exchange metadata; PanelForge then fails closed.

## 6. Real acceptance evidence

Tested against the actual upstream CWA/Calibre image with isolated directories:

| Check | Result |
|---|---|
| CWA/Calibre versions | CWA 4.0.8, Calibre 9.1.0 |
| Title/author/series/index/identifiers | correct via OPF logical + source identifiers |
| Source cover | byte-identical |
| KFX stored/downloaded | byte-identical (`OPDS /opds/download/...` SHA-256 equal) |
| Repeated publication | one record |
| Lost confirmation + new request | recovered confirmation, one record |
| Changed KFX revision | uncertain conflict; no overwrite |
| Missing metadata reader | stopped before delegation; no filename-only import |
| Ordinary EPUB | delegated to original processor; metadata unchanged |
| Live inotify nested path | passed |
| Startup sweep nested path | passed |
| Polling fallback (`CWA_WATCH_MODE=poll`) | passed |
| Existing unrelated title/author | adapter detects collision before import |
| OPDS title search | finds record |
| OPDS logical-id search | **not supported** (returns empty); adapter uses read-only `calibredb list` instead |
| `postadd`/`postimport` hooks | not relied on; verification happens after delegation via CLI |

The adapter is the only integration layer; there is no CWA fork, custom image,
private DB access, second library writer, or global duplicate-policy change.

## 7. Limitations

- CWA has no public Calibre plugin-install API. The administrator must install
  the independent plugin ZIP with the standard persistent Calibre mechanism and
  set `CWA_INGEST_PROCESSOR_CMD` through the CWA container configuration.
- CWA's OPDS cannot search the immutable PanelForge identifier; it is only a
  read/download surface.
- Changed-content revisions are explicit conflicts in this release; they are
  not auto-overwritten.
- A fully lost exchange directory loses confirmations; the adapter's
  read-only library identity check can reconstruct confirmation only while the
  request/KFX is resubmitted.
- EPUB email delivery is a later feature; it must not block native KFX.

## 8. References

- CWA ingest service hook:
  `/etc/s6-overlay/s6-rc.d/cwa-ingest-service/run`
  (`CWA_INGEST_PROCESSOR_CMD`).
- CWA v4.0.8 `ingest_processor.py` original delegation behavior.
- Calibre 9.1.0 `calibredb list --for-machine` read-only metadata queries.
- Calibre plugin API: `MetadataReaderPlugin.get_metadata`.
