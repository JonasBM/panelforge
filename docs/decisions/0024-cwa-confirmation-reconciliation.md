# 0024 — CWA confirmation identity and reconciliation

Date: 2026-12-06. Status: accepted for the combined RC15 release.

## Context

RC13 generated a random suffix for every CWA request. A retry of an already
submitted KFX therefore replaced the handoff `ingest_name` with a new request
file even when the KFX revision was unchanged. A late confirmation for the
earlier request was then invisible to reconciliation, which only inspected the
currently stored request filename. Error files were also not checked against
the KFX revision, so a stale error could affect a different revision.

## Decision

1. A CWA request is content-addressed by `logical_id + KFX SHA-256`. New
   requests use that deterministic ID. A handoff that still carries an earlier
   request ID is reconciled using that ID until it is confirmed.
2. Submitting the same KFX revision while a handoff is `submitted` is
   idempotent: PanelForge reuses the request and does not create another
   request file. Explicit retry redelivers the same request and atomically
   replaces the same incoming KFX to trigger the CWA watcher.
3. Reconciliation scans all durable confirmations and errors, not only the
   current `ingest_name`. A confirmation is accepted only when its KFX SHA-256
   matches the handoff and its logical identifier is absent or equal. This
   recovers confirmations from earlier request IDs.
4. A confirmation or error for a different KFX revision is ignored. A
   confirmation at the current request path with a different KFX or logical id
   is unsafe and marks the handoff `uncertain`; it is never used to confirm.
5. Multiple confirmations for the same KFX with different CWA record IDs, or a
   confirmation without a CWA record ID, mark the handoff `uncertain`.
6. `uncertain` and `failed` handoffs are not automatically retried. A matching
   confirmation can still move either state to `confirmed` during
   reconciliation. `pending` and `submitted` handoffs can be retried after the
   configured interval, up to the attempt limit.
7. The supported operator trigger is
   `panelforge cwa-reconcile --config-dir /config [--json]`. The service also
   runs the same reconciliation loop every 15 seconds.
8. An inspected uncertain handoff can be explicitly re-evaluated with
   `panelforge cwa-recover --book-id N --confirm`. It uses a fresh one-off
   request identity while the adapter still verifies the existing logical/KFX
   identity; matching old errors are archived, not deleted. It is never
   automatic.
9. Readiness schema/version checks remain fail-closed. `checked_at` age is
   advisory rather than a hard daily expiry because the adapter re-checks the
   metadata-reader plugin before every managed import. This permits unattended
   operation without weakening current compatibility checks.

## Consequences

- Lost or late confirmations no longer require a new request ID or produce a
  duplicate CWA record.
- Stale confirmations from previous revisions cannot mark a new revision as
  delivered.
- Explicit retry preserves the request identity and confirmation path.
- Operators have a supported, read-only reconciliation pass that reports state
  and messages without accessing the CWA/Calibre database.
