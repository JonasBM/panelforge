# Storage contract

PanelForge owns its configuration, queue, generated books and metadata. It
never takes ownership of the source comic library.

## 1. Container paths

| Container | Purpose | Access | Default Unraid host path |
|---|---|---|---|
| `/config` | settings, SQLite DB, logs, backups | RW | `/mnt/user/appdata/panelforge` |
| `/input/manga` | manga source library | RO | `/mnt/user/manga` |
| `/panelforge` | parent of `Books/` and `Metadata/` | RW | `/mnt/user/BIBLIOTECA/PanelForge` |
| `/exchange` | optional restricted CWA exchange | RW | `/mnt/user/BIBLIOTECA/inbox/panelforge` |
| `/work` | disposable jobs, zips, intermediates | RW | `/mnt/user/appdata/panelforge/work` |

All container paths have built-in defaults in `ServiceSettings`; mounts
provide the storage. The paths are saved in `/config/settings.json` and are not
normally configured through container environment variables. Existing RC6
installations that still expose `/output` and `/metadata` continue to use those
paths until the administrator remaps the volumes; the loader switches to the
consolidated paths only when the legacy paths are absent and the new parent
exists. `PANELFORGE_CONFIG` remains the CLI/service config-directory override;
`PANELFORGE_OUTPUT`, `PANELFORGE_METADATA`, `PANELFORGE_WORK` and
`PANELFORGE_CWA_EXCHANGE_DIR` only seed a brand-new `settings.json` and never
override an existing file.

Optional model artifacts are inside the image at `/models` (read-only); they
are not part of the writable storage contract. Benchmark output defaults to
`/work` and is disposable.

Additional source libraries (for example `/input/comics`) are supported by
adding `LibraryConfig` entries to `/config/settings.json`. Each has an id, a
path, a default direction (`ltr`/`rtl`) and an automation policy.

## 2. `/config`

```text
/config/
├── settings.json      # service settings and library definitions
├── panelforge.db      # SQLite (WAL mode), queue, index, history
├── panelforge.db-wal
├── panelforge.db-shm
├── logs/
└── backups/
```

`settings.json` is chmod 0600 and does not contain the legacy auth token.
`auth.json` (Argon2id hash) and `session-secret` live in `/config` with mode
0600. Obsolete `setup-token` files from older releases are removed on startup.
Database and settings backups live in `backups/` when created with the CLI.

Do not put books, extracted pages or preview collections under `/config`.

## 3. `/panelforge/Books`

Output mirrors the source hierarchy. With one library:

```text
/panelforge/Books/
└── Hunter x Hunter/
    └── Hunter x Hunter - Ch. 0391.kfx
```

With multiple libraries, the library id is prepended to avoid collisions:

```text
/panelforge/Books/
├── manga/Series/Ch. 001.kfx
└── comics/Same Name.kfx
```

If two sources in one library would map to the same output name, a short
source checksum suffix is added. Existing output is **never deleted** because a
source disappears or a later reprocessing fails.

Publication is atomic per file: the KFX is copied to a unique temporary file on
the destination filesystem, flushed, checksum-verified and renamed.

## 4. `/panelforge/Metadata`

One directory per processed source. The library id is always present to prevent
cross-library collisions:

```text
/panelforge/Metadata/
└── manga/
    └── Hunter x Hunter/
        └── Hunter x Hunter - Ch. 0391/
            ├── panels.json      # canonical schema v1 (optional viewport per panel)
            ├── report.json      # detection report, per-page stats
            ├── overrides.json   # optional manual corrections
            ├── manifest.json    # durable publication/source identity
            └── previews/
                └── preview-p0001.jpg
```

`manifest.json` contains at least:

- schema/version and status (`staging` or `complete`);
- library id, relative source path;
- source checksum and size;
- page count and reading direction;
- output relative path, checksum and size;
- detector and exporter versions;
- review required/reasons;
- job id and publication timestamp.

`overrides.json` format:

```json
{
  "schema": "panelforge.overrides",
  "version": 1,
  "source_sha256": "<checksum the edits were made against>",
  "pages": [
    {"index": 0, "mode": "full-page"},
    {"index": 1, "mode": "panels",
     "panels": [{"rect": [0.05, 0.05, 0.45, 0.30], "ordinal": 1}]}
  ]
}
```

Each page's `review` object includes `severity` (`none`, `advisory` or
`review`) in addition to the full reason list. Only `review` holds publication
under the default policy.

Metadata directories also contain `metadata.json`, exact `ComicInfo.xml` when
present, and `sidecars/` copies of the OPF and source cover. Successful KFX
outputs have `<book>.opf` and `<book>.cover.jpg|png|gif` beside them. The
`metadata-cache.db` file lives under `/config` and is persistent.

Detected panels may include an optional `viewport` rectangle larger than
`source` so the zoom keeps border-crossing dialogue. Adaptive framing omits it
when the source is already sufficient; old panels without it remain valid
(`viewport == source`). The framing policy is stored in the detection report,
so a re-export can rebuild viewports from cached sources without inference.

Overrides are applied after detection and survive detector upgrades while the
source checksum is unchanged: a detector change reuses the cached panels when an
override file exists. If the source changes, the file is preserved but not
applied blindly; the page is re-detected and the book is flagged outdated.

## 4b. Metadata cache and output sidecars

`/config/metadata-cache.db` stores series-level provider responses; it is
persistent and disposable. `/panelforge/Metadata/<library>/<book>/` contains
`metadata.json`, exact `ComicInfo.xml` when present, `sidecars/` OPF/cover
audit copies. Successful `/panelforge/Books/<library>/<book>.kfx` files are accompanied
by `.opf` and `.cover.<ext>` files.

## 4c. Optional CWA exchange

The only additional PanelForge mount is:

```text
/exchange/   # maps to <CWA ingest host>/panelforge
```

PanelForge writes `.panelforge/` requests, sidecars, confirmations and errors
below it, plus incoming KFX files. CWA sees the same host tree as
`/cwa-book-ingest/panelforge`. The administrator installs the adapter and
metadata-reader plugin on the CWA side; PanelForge does not access CWA
configuration, the library or its databases. The mount is optional and unused
while the saved CWA integration setting is off (the default).

PanelForge always copies the KFX to a temporary file in the exchange, verifies
the source SHA-256, then atomically renames it. No hardlink couples the exchange
to the published output. CWA copies the exchange file into its own staging area
and removes it after import; the published output remains untouched. The
adapter confirms the final KFX SHA-256. Metadata and cover sidecars are small
and remain in the exchange for audit.

## 5. `/work`

```text
/work/
├── jobs/
│   └── job-<id>/        # KFX, previews, intermediates
└── downloads/           # temporary ZIP downloads
```

`TMPDIR` points at `/work/tmp` in the container, so Python/KDF/KPF temporary
files also stay on the work volume rather than the Docker writable layer.
Successful jobs are cleaned immediately. Failed jobs are retained for
`work_retention_hours` (default 48) for diagnosis and then removed; the worker
also sweeps old job directories periodically. There is no indefinite
accumulation of temporary files.

## 6. Source library rules

- Opened read-only; never extracted into the repository or modified.
- Source checksum is recorded before processing and checked again before
  publication.
- Files younger than `min_file_age_seconds` (default 60) are skipped to avoid
  incomplete downloads.
- Hidden directories, recycle bins and the output/metadata/work trees are
  excluded from scans.
- Missing sources are marked; output and metadata are preserved.
- Moved sources are matched by checksum and update the existing book row.

## 7. Backup, restore and index rebuild

```bash
# SQLite backup (uses the SQLite online backup API; WAL-safe) + settings
panelforge backup /config/backups/panelforge-$(date +%F).db

# Restore: stop the service, restore panelforge.db and settings.json,
# then start it. The service migrates the schema on startup.

# If the database is lost, rebuild the index from sources + manifests:
panelforge reindex --config-dir /config
```

`reindex` runs a non-converting scan and attaches outputs whose manifests match
the source checksum and whose output file checksum matches. It never converts
or deletes anything.
