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
2. `panelforge_cwa_adapter-1.0.2.py` — a `CWA_INGEST_PROCESSOR_CMD` adapter.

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
8. Re-read the library and run one shared validation for first import and
   existing-record reconciliation:
   - exactly one unique logical identifier;
   - matching KFX SHA-256;
   - matching source/logical/volume and required immutable identifiers;
   - a non-empty display title.
   Title, authors, description, publisher and cover are display metadata and
   may be legitimately enriched by CWA automatic metadata fetching.
9. If and only if the immutable identity above is valid, CWA's enriched series
   or series index differs from the authoritative request, correct only those
   fields with `calibredb set_metadata` (no direct database access), preserving
   all other enriched metadata.
10. Re-read the record and require exact series/index, unique logical identity,
    immutable identifiers and KFX checksum before writing confirmation. If the
    correction cannot be proven safe, write uncertain and do not confirm.
11. Use the same correction/validation path for first import and existing
    records. The adapter holds its exchange lock across the operation and
    retries the supported Calibre CLI on a transient database lock.

The adapter uses a local `flock` in addition to CWA's serialized watcher. It
never writes Calibre metadata or formats itself.

### Readiness lifecycle

`panelforge_cwa_adapter.py --self-check` verifies the exchange, library,
`calibredb`, original processor and metadata-reader plugin, then writes
`.panelforge/adapter-ready.json` with the adapter version, normalized plugin
version and `checked_at` timestamp. PanelForge rejects the file if:

- it is missing or `ready` is false;
- the adapter version is not `1.0.2`;
- the plugin version is not the expected version;
- `checked_at` is missing, malformed, or in the future.

`checked_at` older than `readiness_max_age_hours` is reported as an advisory
stale-age flag, not a hard rejection. This keeps unattended operation from
requiring a daily console command. Version/schema checks remain fail-closed, and
the adapter re-checks the installed metadata-reader plugin before every managed
import. A stale readiness file therefore cannot bypass current compatibility;
it only avoids an artificial daily expiry.

After updating CWA, Calibre, the adapter or the metadata reader:

1. Disable PanelForge CWA handoff.
2. Replace the assets and reinstall the plugin with the CWA runtime user.
3. Run `--self-check` again.
4. Inspect `/api/cwa/status` or Settings → CWA integration for a fresh ready
   state and versions.
5. Re-enable handoff.

There is no additional monitoring service. PanelForge fails closed until a
fresh, valid readiness file exists.

### Request and confirmation identity

- A PanelForge request is content-addressed as `logical ID + KFX SHA-256`.
  Re-submitting an unchanged revision reuses the request and incoming KFX.
- The adapter's confirmation includes the request ID, logical ID, KFX SHA-256
  and CWA record ID.
- PanelForge reconciliation trusts a confirmation only when the KFX SHA-256
  matches and the logical ID is absent or equal. It scans all durable
  confirmations, not only the current request filename, so late confirmations
  from earlier attempts are recovered.
- Confirmations/errors for another KFX revision are ignored. A current-path
  confirmation with the wrong revision or logical ID, multiple confirmations
  with different CWA record IDs, or a confirmation without a record ID makes
  the handoff `uncertain`.

### Identity

Every OPF carries:

- `PANELFORGE` — source-derived UUID (preserved for existing Kindle identity);
- `PANELFORGE-LOGICAL` — stable logical series/edition/language/volume/chapter
  UUID;
- provider identifiers and exact volume/chapter values.

The adapter matches records by `PANELFORGE-LOGICAL` and treats multiple matches
as uncertain. KFX bytes are never changed.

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
- Re-submitting an unchanged revision while `submitted` reuses the request; it
  does not create another request file.
- A lost confirmation is recovered by reconciliation scanning the durable
  confirmation files and by a same-request redelivery; the adapter finds the
  existing logical record and confirms it without importing again.
- Changed KFX bytes for the same logical id are rejected as a conflict.
- Multiple matching identifiers and title/author collisions stop automatic
  import.
- An existing logical record with the same KFX must pass the same immutable
  identity/identifier/KFX validation. Authoritative series/index values may be
  corrected after that validation; ambiguous identities or conflicts are never
  repaired.
- The reconciliation loop retries `pending`/`submitted` records after the
  configured interval using the same request ID. `uncertain` and `failed`
  records are not automatically resubmitted; a matching confirmation can still
  clear them.
- The adapter returns 2 when a request is not visible yet, allowing CWA's normal
  retry queue; it returns the original processor's exit code for delegation.

### Operator reconciliation

The service runs reconciliation every 15 seconds. A supported manual pass is:

```bash
panelforge cwa-reconcile --config-dir /config
panelforge cwa-reconcile --config-dir /config --json
```

The command reports adapter readiness, handoff counts and messages. It reads
only the exchange state and PanelForge database; it does not access CWA
configuration or the Calibre database.

For `uncertain` records:

1. Inspect the reported error and the matching `.panelforge/errors` or
   `.panelforge/confirmations` file.
2. Verify the CWA/Calibre record through the normal CWA UI or supported Calibre
   tools.
3. Do not resubmit automatically. If a matching confirmation exists, the next
   reconciliation pass confirms it.
4. If the record exists and matches the expected KFX but the confirmation was
   lost, run the explicit recovery action after inspection:

   ```bash
   panelforge cwa-recover --book-id N --confirm
   ```

   This creates a fresh one-off request identity; the adapter still verifies
   the logical identifier and KFX SHA-256 and confirms the existing record
   without importing a duplicate. Matching old error files are archived under
   `.panelforge/resolved/`.
5. If the record does not match or the adapter reports a conflict, resolve it in
   CWA/Calibre before another explicit recovery. Stale confirmation/error files
   for other revisions remain ignored.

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
/config/panelforge-assets/panelforge_cwa_adapter-1.0.2.py
```

Persistent installation, in the CWA console as the runtime user (`abc`, which
carries the configured PUID/PGID; the official image's ingest service starts
with `s6-setuidgid abc`):

```sh
# CWA console, as abc:
HOME=/config /app/calibre/calibre-customize -a \
  /config/panelforge-assets/PanelForgeMetadataReader-1.0.0.zip
HOME=/config /app/calibre/calibre-customize -l
chmod 0755 /config/panelforge-assets/panelforge_cwa_adapter-1.0.2.py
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
CWA_INGEST_PROCESSOR_CMD=/config/panelforge-assets/panelforge_cwa_adapter-1.0.2.py
```

Then run the readiness check once:

```sh
HOME=/config /config/panelforge-assets/panelforge_cwa_adapter-1.0.2.py --self-check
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
