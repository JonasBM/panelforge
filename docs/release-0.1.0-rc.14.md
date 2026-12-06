# PanelForge v0.1.0-rc.14 — CWA confirmation and reconciliation

Project version: `0.1.0rc14`. Status: **release candidate prepared; acceptance
in progress.**

## 1. Content-addressed requests

- New requests use `logical_id + KFX SHA-256` as the request ID instead of a
  random suffix.
- Re-submitting an unchanged KFX while the handoff is `submitted` reuses the
  request and does not create a new request file.
- Explicit reconciliation retry reuses the existing request ID and redelivers
  the same incoming KFX atomically.

## 2. Confirmation reconciliation

- Reconciliation scans all durable confirmation and error files, not only the
  current `ingest_name`.
- A confirmation is trusted only when its KFX SHA-256 matches the handoff and
  its logical ID is absent or equal.
- A late confirmation from an earlier request ID is recovered and updates the
  handoff request identity.
- Stale confirmations/errors for another KFX revision are ignored.
- A current-path confirmation with the wrong revision or logical ID marks the
  handoff `uncertain`.
- Multiple conflicting confirmations or a missing CWA record ID mark the
  handoff `uncertain`.
- Pending/submitted handoffs retry with the same request; uncertain and failed
  handoffs do not auto-resubmit.

## 3. Operator reconciliation

Automatic: the service reconciliation loop runs every 15 seconds.

Manual, supported pass:

```bash
panelforge cwa-reconcile --config-dir /config
panelforge cwa-reconcile --config-dir /config --json
```

The command prints counts, adapter readiness and reconciliation messages. It
does not read or write the CWA/Calibre database.

Procedure:

1. Verify `adapter_ready` and the current `submitted|uncertain|failed` counts.
2. Run the manual pass after the CWA watcher has processed the exchange.
3. For `uncertain`, inspect the matching confirmation/error and the Calibre
   record. Do not resubmit automatically. A matching confirmation can still
   clear the state on the next pass.
4. If the CWA-side issue was corrected and no matching confirmation exists,
   perform an explicit new publication/re-export after operator review; the
   same logical/KFX request will be re-evaluated without a new identity.

## 4. Verification

- Full test suite: **227 tests passed**
- `ruff check src tests scripts`: clean
- New tests cover:
  - content-addressed request IDs and idempotent re-submission;
  - recovery from an earlier request confirmation;
  - stale confirmation and stale error for another revision;
  - logical mismatch and multiple conflicting confirmations;
  - same-request retry and eventual confirmation;
  - manual reconciliation CLI.
- Official CWA v4.0.8 / Calibre 9.1.0 acceptance (isolated library):
  - normal submission confirmed with one Calibre record;
  - confirmation deleted after import (termination/lost-confirmation case):
    same-request retry recovered confirmation, still exactly one record;
  - late confirmation from an earlier request ID: reconciliation recovered it
    and updated the handoff to that request identity;
  - no duplicate CWA record in any case.
- Final image build and release workflow: pending.

## 5. Assets

The metadata-reader plugin and adapter asset version remain `1.0.0`; the fix is
in the PanelForge reconciliation/outbox layer and remains compatible with the
RC13 CWA assets. Current rebuilt assets:

| Asset | SHA-256 |
|---|---|
| `PanelForgeMetadataReader-1.0.0.zip` | `8306fa0e9b364ede7c290165e62f85f3f458bb0e94758cc4fc745c55799c0e43` |
| `panelforge_cwa_adapter-1.0.0.py` | `4e765ac292dbccafd2d14c36ddc1a58462c1a6d9f5e9e8956fb7e2104eb56525` |
| `manifest.json` | `d826b07b670a529d8e350cc1a4b24c1d844cca618a942c2a37ff13845d0f9f0c` |

## 6. Not changed

Detection, KFX/KDF structure, Guided View geometry, CWA protocol, Docker
mappings/variables, authentication and source archives.
