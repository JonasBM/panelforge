# 0002 — KFX export path: author KDF, serialize with kfxlib

- Status: accepted; device-validated on the Phase 1 PoC; frozen
- Date: 2026-12-01

## Context

Two Linux-capable routes were found:

1. **Author KPF → kfxlib.** kckfxgen vendors the calibre KFX Output serializer,
   which converts a Kindle Create-style KPF to a single-file KFX in pure
   Python. The KFX container path was previously opened on the target Kindle
   (user-reported, via kckfxgen virtual panels). Publisher panels can be
   authored in the KDF.
2. **Bokai.** A Rust engine parses `app-amzn-magnify` panels and writes KFX
   directly. It is new (0.2.0, 2026-09), has no device validation in this
   project, its CLI does not expose KFX output, and its fixed-layout export
   enables `virtual_panel` and omitted `yj_publisher_panels` from
   `content_features` in the tested build.

## Decision

Use route 1 as the primary exporter. Author the KDF in PanelForge; do not use
kckfxgen's CLI or its virtual-panel code. Use Bokai only as an independent
parser/cross-check and as a source reference.

## Evidence

- kfxlib output parsed by PanelForge's validator and by Bokai's `kfx-dump`.
- The panel structures emitted by both implementations agree.
- kfxlib is the serializer lineage with prior device evidence for the
  container, although not for publisher panels.
- Source and licences recorded in `docs/research.md`.

## Device validation and freeze

The exact output of this route passed the physical Kindle acceptance tests for
both Phase 1 PoC books (12th-gen Paperwhite Signature, firmware 5.20.2.0.1,
non-jailbroken), user-reported via the coordinator. The accepted structures are
frozen: `CanonicalFormat` 2.0, `yj_publisher_panels` in both declaration sites,
region → `zoom_target` → window → image, page templates without
`virtual_panel`, window/image geometry. `tests/integration/test_poc_fixtures.py`
asserts the contract. Do not change it without a demonstrated requirement and a
new device test. See `docs/device-validation.md`.

## Consequences

- PanelForge vendors ~14k lines of GPLv3 Python (kfxlib), unmodified.
- The KDF writer is PanelForge-owned and must be tested when kfxlib or the
  symbol table changes.
- If the device test fails and Bokai's container proves better, the exporter
  is replaceable behind `exporters/kfx.py` without changing the model or CLI.
