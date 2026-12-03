# 0007 — Staged publication and restart reconciliation

- Status: accepted
- Date: 2026-12-01

## Context

`/output`, `/metadata` and `/config` may be on different filesystems. A single
rename cannot atomically update all three. Reprocessing must not destroy the
last valid book, and a restart after a crash must not leave a valid output
without metadata (or vice versa).

## Decision

1. Generate and validate the KFX in `/work`.
2. Write panels/report/previews/manifest into a staging directory beside the
   durable metadata directory; the manifest records the intended output path,
   SHA-256 and size.
3. Copy the KFX to a unique temporary file on the output filesystem, fsync and
   verify its checksum, then `os.replace` it to the final output.
4. Mark the manifest complete and promote staged metadata files with atomic
   renames.
5. Record the publication in SQLite.

On startup, reconciliation scans staging directories: if the output exists and
matches the manifest, metadata is finalized and the book/job is completed;
otherwise staging is left for retry or discarded after retention. Books whose
recorded output is missing are marked `needs_review`; nothing is deleted.

## Consequences

- A failed reprocessing preserves the previous output (the output is replaced
  only after a successful export/validation).
- A crash between output and metadata is recoverable from the manifest and the
  staged files.
- Output and metadata checksums are durable; `reindex` can rebuild the database
  index after loss.
- The DB is not the only source of truth for publication state; manifests are
  durable and checksum-verified.
