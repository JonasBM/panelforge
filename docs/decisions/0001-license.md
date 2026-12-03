# 0001 — Project licence: AGPL-3.0-or-later

- Status: accepted
- Date: 2026-12-01

## Context

The KFX exporter uses the calibre KFX Output `kfxlib`, which is GPLv3. Phase 2
detection candidates are Kumiko and Pannello; both are AGPL-3.0-or-later, and
Pannello's optional model fallback (ultralytics) is also AGPL. A distributed
combined work must satisfy the strongest compatible licence.

## Decision

PanelForge is licensed AGPL-3.0-or-later. The vendored kfxlib remains GPLv3
with its own `COPYING` and attribution. The vendored official Kumiko is
AGPL-3.0 (see `src/panelforge/_vendor/kumiko/LICENSE`). NumPy (BSD-3),
opencv-python-headless (Apache-2.0), requests (Apache-2.0), FastAPI (MIT),
uvicorn (BSD-3-Clause), Jinja2 (BSD-3-Clause) and python-multipart (Apache-2.0)
are installed as pinned dependencies; httpx (BSD-3-Clause) is test-only. PanelForge does not bundle the optional model extras or
the non-commercial Magi model.

## Consequences

- Self-hosted use is unrestricted; network users must be offered the source,
  as AGPL requires.
- GPLv3 kfxlib is incorporated into an AGPLv3 work (compatible).
- If a future component is GPLv3-only, it can still be included; if a
  component is proprietary or non-commercial, it cannot be a default
  dependency.
- The Docker image distributes the licence texts under
  `/usr/share/doc/panelforge/`.
