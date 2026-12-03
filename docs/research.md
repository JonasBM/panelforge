# Research findings

This document records what was actually read, built and executed, and separates
that from documented claims and unverified assumptions. It exists so a future
session does not repeat failed experiments or mistake a generated file for a
working feature.

Snapshot date: 2026-12-01. Development host: Manjaro Linux, x86_64, Python
3.12.12, Docker 29.9.3, Rust 1.100.1.

**Phase 1 device status:** both PoC KFX files passed native Guided View on the
target Kindle (12th-gen Paperwhite Signature, firmware 5.20.2.0.1,
non-jailbroken), per the user via the coordinator. See
[device-validation.md](device-validation.md). Phase 2 automatic KFX is not
device-tested.

## 1. Evidence levels

| Level | Meaning |
|---|---|
| **Source** | The upstream source code or documentation was read. A claim about behaviour is an interpretation of code. |
| **Local build** | The component was compiled or installed on the development host. |
| **Local execution** | The component was run on synthetic input; the output was inspected. |
| **Independent parse** | A second implementation parsed the same artifact and agreed on its structure. |
| **Device** | The artifact was opened on the target Kindle. Phase 1 PoC KFX reached this level (user-reported). Automatic Phase 2 KFX has not. |
| **Upstream claim** | Stated by an upstream project or forum post but not reproduced here. |

## 2. Components and licences

| Component | Version / commit | Licence | Evidence |
|---|---|---|---|
| Pannello | `d4747266b5e8ac478168050f75c9ea71bba00e85` (2026-08-13), 0.1.0 | AGPL-3.0-or-later | Source/docs read; installed and run on a synthetic book with `--fallback none` |
| Kumiko | `9d587ae9498bc84dfda06fc19c6ad89f421bec14` (2024-12-22) | AGPL-3.0 | Source read; vendored and executed as the automatic fallback |
| opencv-python-headless | 4.14.0.94 | Apache-2.0 | Installed and executed |
| NumPy | 2.5.5 | BSD-3-Clause | Installed and executed |
| Bokai | crates.io `0.2.0`, published 2026-09-06 | GPL-3.0-or-later | Source read, built, executed; independent parse used |
| kckfxgen | `29200c94ec2b743e1015944e492fd361be5a8e60` (2026-04-08) | GPL-3.0-or-later | Source read, executed; known bug reproduced |
| kfxlib (calibre KFX Output) | `kfxlib-20210920` as vendored by kckfxgen | GPL-3.0 | Source read, executed; vendored unmodified |
| amazon-ion | 0.16.0 | Apache-2.0 | Used for KDF Ion encoding |
| Pillow | 13.0.0 | HPND | Image decode/encode |

Implications:

- kfxlib is GPLv3. A distributed work containing it must be GPLv3-compatible.
- Kumiko and Pannello are AGPLv3. Phase 2 detection using either forces
  AGPLv3-compatible distribution and the AGPL network-use source offer.
- PanelForge is therefore AGPL-3.0-or-later from the start. See
  [decisions/0001-license.md](decisions/0001-license.md).
- The optional Pannello model fallback (`ultralytics`, torch) is AGPL and
  large; the Magi model is non-commercial. Neither is in the image. The
  production build must never enable them accidentally.

### Upstream claims not independently reproduced

- The calibre KFX Output plugin's developer documents Guided View support for
  sideloaded comics on E-Ink Kindle firmware 5.16.6 and later (mobileread KFX
  Output thread referenced in the project brief). The thread itself was not
  fetched or reproduced here.
- The target device is reported to sideload locally generated unencrypted KFX
  through USB/MTP and to have opened an earlier kckfxgen KFX (virtual panels).
  That is prior user evidence, not a test performed in this session.
- Kindle Create produces KPF files with genuine publisher panels; its output is
  a reference format, not a runtime dependency.

## 3. Pannello and Kumiko

### What the sources show

- Kumiko is conventional computer vision (segmentation/line detection), not a
  neural network. It has a Python library (`kumikolib.py`) and a CLI
  (`kumiko`).
- Pannello vendors Kumiko (`pannello/kumiko_vendor`), extracts CBZ archives,
  runs detection per page, sorts panels, and writes normalised `x/y/w/h` JSON.
- Pannello documents `--fallback none` to disable the optional model fallback.
  The default is `auto`, which downloads a model when the optional extras are
  installed. **The production image must pass `--fallback none`, or better,
  use Kumiko directly and never install the model extras.**
- Pannello's weak-page classifier flags pages with 0/1 panels or a single panel
  covering at least 90% of the page. This is useful for Phase 2's review
  policy, but is not a substitute for a detector on every page.
- Pannello's output schema is KOReader panel-zoom JSON, not PanelForge's
  schema. Phase 2 must normalise it and keep PanelForge's versioned model
  authoritative.

### Local execution

Pannello 0.1.0 was installed from the commit above in an isolated Python 3.12
venv (numpy 2.5.5, opencv-python 4.14.0.94, Pillow 13.0.0) and run on the
synthetic `PoC-Western.cbz`:

```bash
pannello PoC-Western.cbz --fallback none -o /tmp/pannello-out
```

Pannello's own test suite also passed in that venv (`15 passed`).

Result: 7 pages, 8 panels, 0.3 s, CPU only, no model fallback. The output JSON
uses 1-based `page`, the image filename, and normalised `x/y/w/h` panels — a
convenient schema, but not PanelForge's model.

Quality on this input is **poor and not representative**:

- pages 1–5 were reduced to a single `(0, 0, 1, 1)` full-page panel;
- the 2528×1680 spread page was split into two half-page boxes at the gutter;
- 6 of 7 pages were flagged `full_page` in the low-confidence report.

Synthetic flat rectangles are not comic art; Kumiko's segmentation has little
to work with. Do not use this run to estimate detection quality. It does show
that:

1. the detector is conventional CV and runs on CPU;
2. `--fallback none` is accepted and does not fetch weights;
3. Pannello can emit a full-page box (or naive halves) rather than failing,
   so Phase 2 must explicitly reject `(0,0,1,1)` as a "successful" panel and
   must mark it for review/full-page policy;
4. Pannello's low-confidence reasons are useful but are not in the JSON panel
   entries, so PanelForge needs its own review status and/or `--review` output.

### What was not done

- No run on the user's real Hunter × Hunter or Daemons archives; detection
  quality on real manga is unknown.
- The optional model/Magi fallbacks were not installed or tested. They must
  not be in the production image.
- Kumiko's output ordering on real double-page spreads is not characterised.

### Phase 2 gate

Before integrating detection: install from a pinned commit in an isolated
environment, run on the synthetic fixtures and at least one user-provided
archive, record per-page panel counts and failures, and confirm no model
download occurs with `--fallback none`. Do not bundle the model extras.

## 4. Bokai

Bokai 0.2.0 is a Rust ebook engine (edition 2024, `rust-version = 1.97`) from
<https://github.com/huangziwei/sidle/tree/main/bokai>. It was built from the
crates.io tarball with Rust 1.100.1:

```bash
cargo build --release --no-default-features --features bin --bin bokai
```

### Relevant source

- `src/html/panels.rs` parses Kindle Create-style fixed-layout markup:
  `class="app-amzn-magnify"`, `data-app-amzn-magnify='{"targetId":...,"ordinal":...}'`,
  a `#reg-N` region rectangle, and a target window/image. It computes
  `source`, `window` and `image` rectangles in page/window fractions.
- `src/export/kfx.rs`:
  - `is_fixed_layout_image_book()` selects the fixed-layout image path when
    the OPF is pre-paginated and every spine page is a single image.
  - `build_panel_content()` emits the region (`position: fixed`, normalised
    sides, `ordinal`, `activate: [{action: zoom_in, target, source}]`) and the
    `zoom_target` → window → image chain.
  - `yj_publisher_panels` is added to `book_metadata` capability metadata when
    any page has panels.
  - `build_manga_section()` unconditionally sets `virtual_panel: enabled` on
    page templates, including pages with author panels.
  - `content_features` in the 0.2.0 export did not include
    `yj_publisher_panels` in our run; only `yj_non_pdf_fixed_layout`,
    thumbnails, JPEG-XR and `CanonicalFormat`.
- The public `bokai` binary's `convert` command does not expose KFX output
  (`--to` lists md/txt/epub/azw3). KFX export is available through the library
  (`bokai::export::KfxExporter`), not the shipped CLI. A 12-line probe was
  compiled against the crate source in the research workspace to run it.

### Local result

A synthetic fixed-layout EPUB with Kindle Create-style magnify markup was
converted with the KFX exporter. `kfx-dump` showed:

- a `zoom_target` with a window and image for the declared panel;
- `ordinal: 1`, `activate` naming the target, and the source rectangle;
- `yj_publisher_panels` in `book_metadata`;
- `virtual_panel: enabled` on every page template.

Upstream unit tests were also run from the crate source:

```text
html::panels::tests ........ 4 passed (stylesheet/inline geometry, ordinal sort,
                             plain page)
export::kfx::panel_export_tests .. 1 passed (region + zoom_target emission)
```

Conclusion: **Bokai's panel import and emission are real and match the
structure PanelForge emits**, but its KFX container has no device validation in
this project, and its fixed-layout export enables virtual panels
unconditionally. It is used as an independent cross-check parser, not as the
primary exporter.

## 5. kckfxgen and kfxlib

kckfxgen is a Python tool that builds Kindle Create-style KPF files and
serializes them to KFX **without Kindle Previewer**. It vendors `kfxlib`
(GPLv3), the serializer from John Howell's calibre KFX Output plugin.

### Verified locally

- The reported upstream bug was reproduced: `_convert_job() got an unexpected
  keyword argument 'debug'`. Removing `debug=args.debug` from the call sites
  fixes it. PanelForge does not use kckfxgen's CLI, so this bug is not in the
  runtime path.
- kckfxgen produced a KFX from a synthetic CBZ in both fixed and virtual
  layout modes. The KPF and KFX are structurally readable by kfxlib.
- kfxlib's `KpfBook` / `YJ_Book` path regenerates position maps, adds
  `CanonicalFormat`, fixes the cover and writes a single-file KFX container.
- kfxlib's built-in `YJ_symbols` table has 816 entries. PanelForge declares
  exactly 816 imported symbols, avoiding kfxlib's "unknown symbol" warning.
  Every fragment PanelForge writes uses a symbol inside that table.

### Prior device evidence (user-reported, not re-run here)

An earlier kckfxgen experiment generated a native KFX from a 19-page manga
CBZ. It opened on the target Kindle (12th-gen Paperwhite Signature, firmware
5.20.2.0.1) and supported Virtual Panel navigation after enabling a Kindle
reading setting. That validates the **container path** on the device; it does
not validate publisher panels, because kckfxgen only implements virtual
panels.

## 6. Publisher panels in KFX

### Source evidence

PanelForge declares `CanonicalFormat` 2.0, matching Kindle Create and Bokai.
The earlier device-validated kckfxgen virtual-panel build used 1.0; whether
publisher panels require 2.0 is not established, so 1.0 is a device-test
variable. The container itself is KFX container version 2.

The Kindle authoring model represented by Kindle Create uses, per panel:

```
region (position: fixed, left/top/width/height, ordinal, activate)
  activate: [{ action: zoom_in, target: <zoom_target id>, source: <region id> }]
zoom_target (type: zoom_target, layout: vertical)
  window (position: fixed, left/top/width/height)
    image (type: image, position: fixed, left/top/width/height,
           resource_name: <page image resource>)
```

and declares `yj_publisher_panels` in `book_metadata`'s
`kindle_capability_metadata` and in `content_features`.

Both Bokai's source and PanelForge's independent KDF writer emit this
structure. PanelForge's validator checks the full chain, geometry and resource
references, and Bokai's `kfx-dump` independently parses the generated files.

### What is established

- The KFX container parses.
- The publisher-panel flag is present in both declaration sites PanelForge
  writes.
- Every requested panel has a region, ordinal, activate target, zoom target,
  window, image and existing image resource.
- Coordinates are internally consistent: the zoom image shows exactly the
  source rectangle and the window aspect matches the panel aspect.
- LTR and RTL document direction survive to `document_data`.

### What is not established

- That firmware 5.20.2.0.1 displays these regions as Guided View rather than
  ignoring them, falling back to quadrant virtual panels, or using a different
  reading setting.
- Whether `pan_zoom: enabled` in `document_data` is required or harmful.
- Whether `virtual_panel: enabled` on the page template is required for panel
  navigation on this firmware. PanelForge deliberately omits it; Bokai sets
  it. The device test should compare the two if the primary file fails.
- Whether the Kindle requires a specific reading setting ("Panel View" /
  "Guided View") to be enabled. The earlier virtual-panel test required one.
- Whether Calibre-Web-Automated or any later transfer step preserves the KFX
  metadata. Initial delivery is direct USB/MTP.

## 7. Phase 2 detection findings

### Kumiko alone is not adequate on real pages

Pepper & Carrot E10 (CC-BY 4.0, six real pages) was used as a licensed
real-world test. With the official vendored Kumiko and no model fallback:

- P01 merged the lower part of the page into one huge panel (ground truth /
  visual layout has multiple bands);
- P02 over-split the top panel at the monster's mouth;
- P05 over-split the top panel at the woman's body and the bottom at the
  waterline;
- the credits page produced four false panels.

Kumiko executed successfully and quickly, but its boundaries were not reliable
enough. This confirms the brief's warning: execution is not adequacy.

### Gutter-first hybrid

A recursive X-Y cut on **page-background white** recovers the visible panel
boundaries on the same pages:

- P02 3, P03 3, P05 2, P06 0 (text page);
- P01 4 and P04 3, matching the visible horizontal bands; Pannello's benchmark
  labels (6 and 6) appear to count sub-scenes differently, so they are not used
  as the sole truth;
- boundaries follow the white gutters, including speech balloons and bleed art;
- no review pages on these six pages.

The key technical points:

- only white connected to the page margin (not white enclosed by a panel
  border) counts as a gutter;
- a text/credits classifier (white fraction + many small dark components)
  prevents slicing text columns;
- blank margin leaves are dropped using an ink-fraction threshold;
- a wide page is a spread only when it is significantly wider than the book's
  median page in a portrait book; an all-landscape webcomic is not split;
- the gutter result is refined at region level for framed and interrupted
  gutters; Kumiko is always run as a second candidate and refinement evidence,
  and replaces the gutter set only when a valid unused split remains;
- zero/one-panel results become a full-page page, never a fake multi-panel
  success; anomalies are marked for review.

### Remaining quality gaps

- The five real manga samples (Hunter × Hunter 0391/0394/0398, Daemons
  0003.1/0003.2) were subsequently provided locally and evaluated: 390
  revised to 541 panels across 98 pages after physical feedback (the four
  reported pages now match manual annotations; difficult pages remain
  flagged). An optional specialist ONNX/NCNN model was added later; see
  `inference.md`.
  See `docs/detection-quality.md` and `~/panelforge-test/results/KINDLE_TEST.md`.
  Automatic KFX is still not device-tested.
- Borderless webcomic pages (xkcd stress test) are unreliable; several pages
  fall back to text/coverage review or over-segment. This is outside the initial
  target but must be documented.
- Double-page spreads are detected/split for detection, but a half with a
  single large panel is treated as full-page rather than a guided panel.
- Automatic KFX has not been on a Kindle.

### Test data licences

- Pepper & Carrot by David Revoy, CC-BY 4.0, <https://www.peppercarrot.com>.
  Pages were downloaded with Pannello's public benchmark script; not committed.
- xkcd pages, CC BY-NC 2.5, from Kumiko's test set; used locally only, not
  committed.
- Kumiko's `simple.png` template is in the AGPL Kumiko repository; it is used as
  a deterministic six-panel ordering/segmentation fixture concept, not
  redistributed.

## 8. Failed or rejected approaches

| Approach | Why rejected |
|---|---|
| KCC Cloud KFX option | Produced an EPUB, not native KFX; no custom panels. Not in the architecture. |
| kckfxgen virtual panels | Only quarter-page virtual navigation; explicitly not the target feature. Used only as evidence that the KFX container path works. |
| KCC 13.0.3 KFX workflow | Missing KindleGen for MOBI; no actual custom publisher panels. |
| Kindle Create as a mandatory dependency | Windows/macOS-only, proprietary; violates the Linux/automation requirement. Its output remains a reference, not a dependency. |
| Bokai as the primary exporter | New KFX writer with no device validation; CLI lacks KFX output; enables virtual panels unconditionally; content_features omits the publisher flag in 0.2.0. Kept as a cross-check. |
| Downloading model weights at runtime | Violates the no-external-service/reproducibility rule. A pinned, licensed model is bundled under `models/`; optional inference never downloads weights. |

## 9. Open questions for the device test

Phase 1 answers (user-reported): yes for the two PoC books — native Guided
View, actual boundaries, order, RTL/LTR, full-page and spread all passed.

Phase 2 open questions:

1. Does an automatically detected KFX get the same Guided View treatment as the
   manually specified Phase 1 files?
2. Do automatically detected boundaries and ordinals match the previews on the
   device, including RTL layouts and review/full-page fallback pages?
3. Does automatic spread detection/ordering match the device's spread display?
4. Which reading setting must be enabled, if any?
5. Do any automatic layouts require an exporter change? The accepted exporter
   is frozen; a change requires a demonstrated requirement and a new device
   test. Do not declare success from a generated file alone.
