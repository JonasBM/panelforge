# 0006 — Persistent service runtime

- Status: accepted
- Date: 2026-12-01

## Context

PanelForge must run as one long-lived container with discovery, a durable queue,
a WebUI/API, and CPU-heavy conversions, without requiring Redis, PostgreSQL or a
separate worker container. The source library is read-only and may be large.

## Decision

- **FastAPI + Jinja2** for the API/WebUI, server-rendered, no Node runtime.
- **SQLite (stdlib sqlite3, WAL)** in `/config` for books, jobs, events, state
  and migrations. No ORM is necessary for this schema.
- **Scanner thread** in the ASGI process for periodic/on-demand discovery.
- **One worker process** (`multiprocessing`, spawn) for conversions. Python KFX
  work holds the GIL; a process keeps the event loop responsive. One worker
  respects the 2-CPU/4-GiB envelope and avoids queue races.
- **HTTP Basic token auth**; empty token means read-only UI/API and 403 writes.
- **Store separation:** `/config` state, `/output` books, `/metadata` durable
  panels/manifests, `/work` disposable jobs.

## Consequences

- SQLite partial unique indexes enforce one active job per book; queue claims
  use short `BEGIN IMMEDIATE` transactions.
- Publication across output/metadata/config cannot be one transaction; staged
  metadata, output temp+rename, manifests and startup reconciliation handle
  partial failures.
- Scaling beyond one worker needs a new design (multiple worker processes or a
  queue service); not required under the current limits.
- The service status and automatic-detection device status are separate: the
  service can run while Phase 2 remains unverified.
