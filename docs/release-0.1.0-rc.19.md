# PanelForge v0.1.0-rc.19 — Mixed volume/chapter publication mode

Project version: `0.1.0rc19`. Status: **published as a GitHub pre-release and
public GHCR image.**

| Field | Value |
|---|---|
| Release | `https://github.com/JonasBM/panelforge/releases/tag/v0.1.0-rc.19` |
| Source commit | `2a438a0` |
| Version image | `ghcr.io/jonasbm/panelforge:v0.1.0-rc.19` |
| Latest image | `ghcr.io/jonasbm/panelforge:latest` (same digest) |
| Published digest | `sha256:1b26723b7a6243d6dbef94f7453712514d130d300f221a81ca029fc19388aa83` |

This release fixes ongoing-series chapter processing without changing detection,
KFX/KDF structure, Guided View geometry, metadata enrichment, CWA adapter
behavior or deployment infrastructure.

## Problem

In strict Volume-first mode, a chapter archive with no volume token and no
provider volume mapping is marked `ambiguous_volume` and cannot be queued.
Ongoing manga routinely publishes recent chapters before they are collected
into a volume, so those chapters appeared as exceptions (for example One Piece
Ch. 1202).

A second bug caused the series settings form to delete the selected
publication mode when saving with review policy `inherit`; selecting
Chapter-first or a future mixed mode could silently revert to Volume-first.

## Changes

- Adds per-series **Mixed (physical volumes + standalone chapters)** mode:
  - selects physical volume archives and suppresses chapters covered by them;
  - publishes every remaining chapter standalone, including unassigned
    chapters and chapters from incomplete/unmapped volumes;
  - does not synthesize virtual volumes (those remain the Volume-first
    behavior);
  - intended for ongoing series with collected volumes plus recent chapters.
- Retains **Chapter-first** for chapter-only/webtoon series.
- Retains **Volume-first** as the default strict behavior.
- Persists and uses the per-series mode in Library, queue authority and scanner
  automation.
- Fixes series-setting persistence so saving review policy `inherit` or
  removing an alias no longer deletes the stored publication mode.
- Adds Mixed mode to the series settings UI and organization labels.
- No schema migration required (uses existing `publication_mode` column).

## Verification

- Full suite: **261 tests passed**; ruff clean.
- New planner/UI tests cover:
  - physical volume + unassigned recent chapters in Mixed mode;
  - chapter fallback for incomplete mapped volumes;
  - no synthetic virtual volumes in Mixed mode;
  - persistence of Mixed mode through the series settings form;
  - preservation of publication mode when clearing review policy.
- Built and published image UI verification: One Piece fixture with
  `Vol. 01` and `Ch. 1202`; saving Mixed through the series settings form kept
  mode despite `review policy: inherit`; both volume and unassigned chapter
  rendered Ready and queueable.

## Assets / compatibility

CWA assets are unchanged from RC18 (`adapter 1.0.2`). No new Docker mappings,
environment variables, dependencies or database migration.
