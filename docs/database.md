# Database and queue

SQLite is the only state store. There is no Redis, broker, PostgreSQL or
separate worker container. The database lives at `/config/panelforge.db`.

## 1. Schema (migration 1)

| Table | Purpose |
|---|---|
| `schema_migrations` | applied schema version |
| `libraries` | configured source libraries and policies |
| `books` | discovered source archives, processing and review state, output/metadata paths |
| `jobs` | durable queue and processing history |
| `events` | human-readable activity/history |
| `app_state` | small key/value state (last scan, worker pause) |

Key `books` fields:

- `library_id`, `relative_path` unique pair;
- `source_size`, `source_mtime_ns`, `source_sha256`;
- `series`, `volume`, `chapter`, `title`, `direction`, `page_count`;
- `availability` = `present` / `missing`;
- `job_state` = processing state;
- `review_required`, `review_reasons` (independent of job state);
- `output_relpath`, `output_sha256`, `output_size`;
- `metadata_relpath`;
- detector/exporter versions and profile;
- timestamps and last error.

A book's processing state, source availability and review status are separate
fields. A completed book can still be `availability=missing` or need review.

## 2. Queue states

Queued/active: `queued`, `detecting`, `exporting`, `validating`, `publishing`.
Terminal: `completed`, `completed_with_warnings`, `needs_review`, `failed`,
`cancelled`, `interrupted`.

A partial unique index on `jobs(book_id)` for active states prevents duplicate
active jobs for one source/profile. `db.enqueue` returns the existing job
instead of creating a duplicate.

Book states also include `discovered`, `outdated` and `source_missing`.
Migration v5 adds `logical_books` (stable logical id, source kind, edition,
publication type), `book_sources` (ordered multi-archive virtual-volume inputs)
and `source_suppressions` (overlap exclusions). Migration v4 adds `cwa_handoff`
for the optional CWA outbox: book id, KFX checksum, ingest/sidecar names,
`pending|submitted|confirmed|uncertain|failed`, attempts, CWA book id,
timestamps and last error. Both are additive. Migration v3 adds `book_metadata`
(exact series/volume/chapter, authors, publisher, description, provenance,
external IDs), `series_links` and the persistent metadata cache is
`/config/metadata-cache.db`. Migration v2 adds
`book_settings(review_policy)` and
`series_settings(library_id, series, review_policy, alias_of)`. Review policy
precedence is book override → series policy → global setting. Series aliases
update `books.series` for existing rows; future scans resolve them through the
same table.

## 3. Transitions

```text
discovered ──manual/automation──► queued
queued ──claim──► detecting ──► exporting ──► validating ──► publishing
publishing ──success──► completed | completed_with_warnings
any active ──error──► queued (attempts < max) | failed
any active ──cancel──► cancelled
active at restart ──► queued (recovered) | failed (attempt limit)
source changed ──► outdated
source missing ──► source_missing (output preserved)
```

- `attempts` increments on claim. `max_attempts` default 3.
- A retryable failure requeues automatically until the limit; explicit retry
  resets attempts and requeues a failed/cancelled/interrupted job.
- Cancelling a queued job is immediate. Cancelling an active job sets a flag;
  the worker checks it between stages and records `cancelled`.
- Worker pause is stored in `app_state.worker_paused`; the worker sleeps while
  paused. Pausing does not alter queued/active state.
- On startup, active jobs are recovered: requeued when attempts remain,
  otherwise failed. Staged publications are reconciled (see
  [operations.md](operations.md)).

## 4. Transactions and durability

- WAL mode, `synchronous=NORMAL`, 30-second busy timeout.
- Claim, enqueue, stage updates, completion and recovery use
  `BEGIN IMMEDIATE`; the UI/API reads use separate short connections.
- Publication coordinates three stores (DB, output, metadata) that may be on
  different filesystems. It does not assume one cross-store transaction:
  metadata is staged, the output is atomically copied/renamed, metadata is
  promoted, and a manifest makes a restart able to finish or discard a partial
  publication.
- The SQLite backup API is used for backups, with a WAL checkpoint first.

## 5. Migrations

Migrations are an ordered list in `service/db.py`. Each is idempotent DDL plus a
row in `schema_migrations`. The service applies them on startup. An upgrade
must not enqueue unchanged completed books: scanner compares size, mtime and
checksum and only marks changed sources `outdated`.

## 6. Idempotency

- Source identity is `(library_id, relative_path)` plus content checksum.
- One active job per book is enforced by the partial unique index.
- Cached panels are reused when the source checksum, schema and metadata match;
  the exporter runs again for a new KFX.
- Manual overrides are applied on every re-export.
- Publication is idempotent via the output checksum and manifest; a restart
  finalizes or discards a staged publication without duplicating books.
- CWA handoff is keyed by `(book_id, kfx_sha256)`; an adapter confirmation
  identifies the CWA record. The exchange request is content-addressed and
  superseded requests are ignored. CWA duplicate handling remains `new_record`;
  the adapter rejects matching title/author and logical-identifier collisions.
- Logical identity is independent of source/output revisions. Existing
  source-derived KFX identity remains unchanged; virtual volumes use an ordered
  source composite and link their source rows through `book_sources`.
