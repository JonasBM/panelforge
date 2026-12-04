# Calibre and CWA boundary

Date: 2026-12-04. Investigated and implemented as an external handoff; no
Calibre or CWA runtime is added to the PanelForge image. A real isolated
Calibre 9.1.0 validation package is prepared, but the run against the live CWA
container is still pending.

## Evidence status

| Claim | Evidence |
|---|---|
| `add --empty`, `set_metadata OPF`, `add_format KFX`, `export --dont-update-metadata` and `--template` are public Calibre CLI operations | documented upstream; Calibre manual |
| `list --for-machine` always includes `id`; requested `formats` are absolute local format paths; exact identifier search is `identifiers:=TYPE:=VALUE` | source-code evidence: `src/calibre/db/cli/cmd_list.py` and Calibre search documentation |
| `set_metadata` rebases a relative OPF cover against the process working directory | source-code evidence: `src/calibre/db/cli/cmd_set_metadata.py`; therefore the importer runs with `cwd` set to the OPF directory |
| `add_format` accepts an extension without a KFX-specific branch; `export --dont-update-metadata` copies existing format bytes rather than converting | source-code evidence: `cmd_add_format.py`, `cmd_export.py`, backend `add_format` |
| Calibre may re-encode a cover on import | source-code evidence; the validator compares pixels and allows a small re-encoding tolerance |
| The importer/validator control flow works | local build/execution against a fake `calibredb`; not real Calibre |
| The real CWA Calibre 9.1.0 import/export works | **not yet run**; the user must execute the prepared CWA console commands |
| Direct `calibredb` writes to a live CWA library are safe | **not established and must not be assumed** |

## Supported Calibre ingestion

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
working directory, `calibre_import.py` runs `set_metadata` from the OPF
directory. Never run `ebook-convert` for this path.

`scripts/calibre_import.py` is a standalone stdlib-only operator helper:

- finds an existing book by the exact `PANELFORGE` identifier before adding;
- reuses a partially imported book and completes missing metadata/format steps;
- attaches the KFX only when it is absent or its bytes differ under `--update`;
- verifies the stored KFX SHA-256 after import;
- supports `--dry-run`, `--metadata-only` (test fixtures only) and
  `--json-report`;
- never imports the PanelForge service and never opens Calibre's SQLite file.

The identifier is the source-derived PANELFORGE UUID, not the AniList or
MangaUpdates ID. Two volumes/chapters may legitimately share provider IDs and
still receive distinct Calibre records.

## Prepared pilot package

`~/panelforge-test/calibre-pilot/` contains:

```text
Fullmetal Alchemist - Vol. 06.kfx
Fullmetal Alchemist - Vol. 06.opf
Fullmetal Alchemist - Vol. 06.cover.jpg
Fullmetal Alchemist - Vol. 06.metadata.json
manifest.json
calibre_import.py
calibre_pilot_validate.py
verify_cover.py
CHECKSUMS.sha256
README.md
collision/
  Fullmetal Alchemist - Vol. 07.opf
  Fullmetal Alchemist - Ch. 001.5.opf
  cover.jpg
```

`calibre_pilot_validate.py` creates and uses only
`/config/panelforge-pilot/test-library` and refuses a library outside the pilot
directory or not named `test-library`. It checks the generated checksums,
metadata, source cover, imported KFX bytes, series-template export, repeat
imports, interrupted retries and provider-ID collision behavior. It never
opens CWA's database or production library.

The collision fixtures are synthetic metadata-only editions. They share
AniList `30025` and MangaUpdates `19001585632` but have distinct PANELFORGE
UUIDs. They are not real FMA volumes and no KFX is attached to them.

### Execute the prepared pilot

From Manjaro:

```bash
rsync -av --checksum --progress --mkpath \
  ~/panelforge-test/calibre-pilot/ \
  root@100.121.81.128:/mnt/user/appdata/calibre-web-automated/panelforge-pilot/
```

In the existing CWA container's Unraid WebUI console:

```sh
set -eu
export HOME=/config/panelforge-pilot/test-home
mkdir -p "$HOME"
cd /config/panelforge-pilot
sha256sum -c CHECKSUMS.sha256
command -v calibredb
command -v calibre-debug
calibredb --version
python3 --version

python3 calibre_pilot_validate.py \
  --pilot-dir /config/panelforge-pilot \
  --library /config/panelforge-pilot/test-library \
  --work-dir /config/panelforge-pilot/test-work \
  --fresh \
  --report /config/panelforge-pilot/calibre-pilot-report.json

python3 -m json.tool /config/panelforge-pilot/calibre-pilot-report.json
```

`--fresh` deletes only the isolated `test-library/` and `test-work/` under the
pilot directory. If `add_format` reports an unknown KFX format, check the CWA
Calibre plugin directory and rerun with the CWA Calibre home (for example
`HOME=/config`) so the KFX Input plugin is visible; record the result instead of
installing anything. The test library is still isolated and CWA's database is
never opened.

## CWA production integration

CWA remains a separate persistent deployment. Do not access its private
database.

### Why CWA ingest is not the no-reconversion path

- Documented upstream: `/cwa-book-ingest` is a staging directory, not a
  library. Files are removed after processing. Downloading directly into it is
  unsupported and can cause duplicate imports or database corruption.
- Source-code evidence: CWA serializes ingest workers with a `ProcessLock`
  using `flock` and PID tracking. That lock excludes other ingest workers; it
  does not coordinate with the CWA web process, Calibre itself, or an external
  `calibredb` writer.
- Source-code evidence: CWA invokes `calibredb add ... --automerge`, then uses
  `ebook-convert` when auto-conversion is enabled. `kfx`/`kfx-zip` appear in
  the source format set, but there is no KFX-specific branch. With
  auto-convert enabled a KFX input follows the generic conversion path. CWA's
  README does not list KFX among its documented supported formats.
- CWA ingest has no OPF-sidecar input. Passing a KFX through it cannot
  guarantee the explicit OPF metadata or byte-identical KFX.

Therefore CWA ingest must not be used as the metadata-preserving import
mechanism.

### Direct `calibredb` writes to a live library

Not assumed safe:

- CWA's ingest lock is not a Calibre/SQLite library lock.
- CWA performs direct SQLite operations on `metadata.db` and notifications to
  the web process; an external `calibredb` writer is not part of that protocol.
- SQLite WAL helps on local disks but does not make an uncoordinated
  web/library writer safe. Network shares have additional locking caveats
  (CWA provides `NETWORK_SHARE_MODE` for that reason).
- A library refresh/reconnect in CWA is a follow-up notification, not a
  mutual-exclusion lock.

A production integration therefore needs one of:

1. an explicitly quiesced library window: stop CWA/Calibre writers, run a
   single locked importer, verify, then restart/reconnect CWA;
2. a separate staging library, with a controlled merge/promotion step that is
   still treated as a library mutation; or
3. a future first-party CWA integration that participates in CWA's locking and
   refresh protocol. This is not implemented.

Until one is chosen and tested, the safe supported operation is the isolated
test library, not the live CWA library.

### Concurrency, refresh and persistence

- Run one importer at a time. An external `flock` wrapper is recommended for a
  production batch; it only serializes PanelForge importers, not CWA.
- Do not write into `/cwa-book-ingest`; do not depend on CWA's watch process.
- Keep the handoff directory, Calibre library and CWA appdata on persistent
  mounts. Do not install Calibre into a temporary container or rely on files
  inside the PanelForge container filesystem.
- After any external library mutation, use CWA's supported refresh/restart path
  and verify the record; do not assume the running web process has already
  reconnected.
- A production importer should run from a persistent operator environment with
  a fixed lock file and an audit log that contains no credentials.

## Mangarr credentials

- `PANELFORGE_MANGARR_API_KEY` is environment-only. It is never written to
  `settings.json`, the metadata cache, the database, logs, reports or API
  responses. Settings expose only `api_key_configured`.
- `PANELFORGE_MANGARR_URL` is not secret and may be stored in Settings. A URL
  with embedded username/password is rejected, and URL redaction removes
  userinfo and secret-looking query values.
- On Unraid, set the key as a masked Docker variable in the container WebUI so
  it survives container recreation. The variable is stored in the Unraid
  template; protect the Unraid flash/config backups accordingly. A root-owned
  `0600` env file supplied through the WebUI's extra parameters is a stronger
  separation where the deployment supports it.
- Rotate the key in Mangarr and the container variable together; restart the
  container. Never place the key in the repository, a public report, a shell
  history command, or the pilot directory.

## Remaining integration blockers

1. Execute the prepared validation in the real CWA Calibre 9.1.0 container.
2. Confirm the installed Calibre build accepts `add_format KFX` and returns
   local format paths in `--for-machine` output (the source code indicates it
   does; real execution is still required).
3. Confirm the OPF cover is applied by `set_metadata` in Calibre 9.1.0 and
   whether any re-encoding/resizing occurs.
4. Decide and test the production library-mutation model (quiesced window vs
   staging library vs future CWA integration).
5. Implement/verify a persistent, locked handoff runner before any production
   ingestion. No deployment or production-library write is part of this
   milestone.

## References

- Calibre CLI manual: <https://manual.calibre-ebook.com/generated/en/calibredb.html>
- Calibre source: `src/calibre/db/cli/cmd_{set_metadata,add_format,list,export}.py`
  and the Calibre search documentation.
- CWA ingest source and README:
  <https://github.com/crocodilestick/Calibre-Web-Automated>
- CWA documentation warning about direct downloads into `/cwa-book-ingest`.

