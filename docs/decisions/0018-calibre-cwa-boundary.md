# 0018 — Calibre handoff and CWA boundary

- Status: implemented as external tooling/docs; not deployed
- Date: 2026-12-04

## Decision

PanelForge emits KFX + OPF + actual source cover + metadata sidecars into the
persistent output tree. Calibre ingestion is a separate operator step using
public `calibredb` commands:

```text
calibredb add --empty
calibredb set_metadata BOOK_ID book.opf
calibredb add_format BOOK_ID book.kfx
```

No conversion command is used. PanelForge does not install Calibre/CWA, access
the CWA database, or write its library. CWA remains a separate persistent
deployment configured through the Unraid WebUI.

## Consequences

The KFX format and Guided View structure do not change. CWA’s ingest processor
is not the no-reconversion path because it can auto-convert and does not read
OPF sidecars. The handoff survives Docker recreation through `/output`,
`/metadata` and `/config`; no ephemeral installation is required.

An isolated Calibre 9.1.0 pilot package and exact CWA console commands are
prepared under `~/panelforge-test/calibre-pilot/`. The real CWA run is pending.
CWA's ingest `ProcessLock` serializes ingest workers only; it does not
coordinate with CWA's web process or an external `calibredb` writer. Therefore
uncoordinated `calibredb` writes to a live CWA library are not assumed safe;
production ingestion needs a quiesced window, a staging-library promotion
process, or a future first-party integration. See `docs/calibre-cwa.md`.
