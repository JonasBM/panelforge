# Testing and measurements

## 0. Physical Kindle validation (user-reported)

The Phase 1 PoC books passed the physical acceptance tests on the target
Kindle (12th-gen Paperwhite Signature, firmware 5.20.2.0.1, non-jailbroken).
This is user-reported evidence, learned via the project coordinator, not a
test run by this repository. See
[device-validation.md](device-validation.md) for the exact scope.

The accepted exporter structure is frozen and protected by
`tests/integration/test_poc_fixtures.py` (7 pages, 15 panels, LTR/RTL,
`CanonicalFormat` 2.0, publisher-panel flag, no validator errors/warnings).

Automatic Phase 2 KFX has **not** been device-tested.

## 1. Automated tests

```bash
source .venv/bin/activate
pytest -q
```

Current suite: **215 tests passed** (core, refinement, hybrid, exporter and persistent-service tests). It covers:

- coordinate normalisation, window/image inversion, aspect checks;
- optional viewport expansion, containment validation and JSON round trip;
- adaptive source-tight framing, contained-text no-padding, asymmetric crossing
  expansion, zero-margin/full-width windows, legacy framing, manual viewport
  preservation, cached report text extraction and cached re-export with
  detection disabled;
- confirmed bulk cached re-export (API/UI), framing-policy recording and
  mismatch status on the book page/API;
- conservative balloon ownership: complete owner containment, balloon-body
  geometry, reading-order tie-break, retained clipped text and ambiguous
  ownership fallbacks;
- RC4 review severity, zero-panel advisory classification, content completeness
  and omission, framing-review reconciliation, per-book/series policy precedence,
  series aliases, audit archives, gallery filters and page-progress callbacks;
- metadata filename grammar, exact decimal/special values, no filename author,
  ComicInfo/raw preservation, absent-ComicInfo provenance, provider
  matching/cache, URL credential rejection/redaction, OPF generation, actual
  source-cover sidecars, migrations v3/v4 and service metadata artifacts;
- region refinement of paired borders, interrupted/bridged gutters, thin
  gutters, T-junctions, single-panel no-split and borderless-splash rejection;
- RTL X-Y-cut ordering for tall side panels and T-junctions, plus LTR grid order;
- ComicInfo FrontCover parsing with fallback, cover page selection, retained
  `$424` and page-count preservation;
- model manifest hashes, ONNX/NCNN decoding parity, software-Vulkan rejection
  and CPU fallback, and model inference metadata;
- hybrid narrow-fragment merge, text-supported contained splits, balloon-only
  rejection, parent-splitting additions without overlap, and full-precision
  decoding;
- conservative light-gutter boundary evidence, framed blank-strip
  preservation, unsupported-division merging, and dialogue/SFX/banner
  classification;
- configurable strong-password policy at setup and Settings → Security;
- PDOC cover metadata, `$214` thumbnail resource, stable ASIN/content_id,
  exporter version and source-page preservation;
- editor API, page-image serving, revision-conflict rejection, approval,
  reset, candidate storage, restart recovery and KFX validation after cached
  re-export;
- panel schema validation, ordinals, bounds, duplicate IDs, full-schema round
  trip;
- CBZ natural ordering, ComicInfo RTL/LTR, malformed archives, path traversal,
  absolute paths, backslashes, symlinks, no-image archives;
- JPEG pass-through, lossless PNG resources, EXIF orientation, spread detection;
- source hash preservation;
- full KFX export and structural validation in LTR and RTL;
- full-page fallback is explicit;
- wide/spread page handling;
- a tampered/non-KFX file fails validation;
- CLI inspect/detect/convert/validate/batch/doctor and exit codes;
- gutter segmentation on a generated grid, text-page classification, full-page
  leaf handling, deterministic LTR/RTL ordering;
- automatic detection → metadata → KFX export with validation;
- CLI `detect --detector kumiko --previews --report`;
- first-run discovery-only, recursive/duplicate scans, unstable-file skipping;
- manual conversion, new-file and full-library automation;
- duplicate job prevention, cancellation, retry limits, interrupted recovery;
- source modification/removal/relocation, multiple libraries with identical names;
- manual override preservation, re-export without redetection, publication
  staging/reconciliation, missing-output review, backup, reindex after DB loss;
- API read/write auth, downloads, ZIP integrity, preview path safety, automation
  confirmation;
- read-only source conversion and work retention cleanup.

Tests that build a KFX are marked `slow` (normally sub-second to a couple of
seconds each on this host).

Architecture tests cover logical identity, volume-first planning, overlap
suppression, virtual-volume assembly, cached chapter detection reuse, AVIF
decode/detect/export and the CWA exchange outbox. The CWA adapter was exercised
against the official CWA `v4.0.8` image and Calibre 9.1.0 in isolated
containers: live inotify, nested startup sweep and polling fallback; exact KFX
and cover checksums; duplicate, lost-confirmation, changed-revision, missing
plugin and unrelated title/author cases; ordinary EPUB delegation; and OPDS
byte-identical download. OPDS identifier search was not available; the adapter
uses read-only `calibredb list`. See [cwa-integration.md](cwa-integration.md).

Lint:

```bash
ruff check src tests scripts
```

The vendored kfxlib is excluded from lint; it is unmodified upstream code.

## 2. Structural validation

`panelforge validate` is mandatory by default in `export`/`convert`. It parses
the final KFX with kfxlib and independently walks the storyline content. It
fails on a missing `CONT`, missing publisher flags, wrong direction, wrong page
count, missing regions/targets/windows/images, inconsistent visible geometry,
nonexistent resources or ordinal gaps.

Cross-check: Bokai 0.2.0's `kfx-dump` parsed the Western PoC and reported 15
`zoom_target` entities with ordinals, plus `yj_publisher_panels` in
`book_metadata` and `content_features`. This is independent structural
agreement, not device evidence.

## 3. Measured results

All measurements are from the synthetic PoC (7 pages, 1264×1680 pages plus one
2528×1680 spread, 15 panels). They are **not** estimates for a real manga
volume and must not be extrapolated as fact.

| Environment | Book | Pages | Panels | Wall time | Peak RSS | Output |
|---|---|---:|---:|---:|---:|---:|
| Host venv (8 CPUs, no container limit) | PoC-Western | 7 | 15 | ~0.6 s | — | 828 KiB |
| Docker, `--cpus=2 --memory=4g`, `--user 1000:1000`, validation on | PoC-Western | 7 | 15 | 0.67 s | 64.7 MiB | 848 KB |
| Docker, same limits | PoC-Manga | 7 | 15 | 0.67 s | 65.2 MiB | 846 KB |

Measurement method: inside the container, a Python wrapper timed a
`subprocess.run` of `panelforge convert` and read
`resource.getrusage(RUSAGE_CHILDREN).ru_maxrss`. This includes the CLI process
and the KFX builder, but not the Docker daemon.

### Phase 2 automatic detection

| Environment | Book | Pages | Panels | Wall time | Peak RSS | Result |
|---|---|---:|---:|---:|---:|---|
| Host venv | Pepper & Carrot E10 (real, CC-BY) | 6 | 15 | ~2.3 s (detect+export+validate+previews) | — | validation ok |
| Docker, `--cpus=2 --memory=4g`, `--user 1000:1000` | Pepper & Carrot E10 | 6 | 15 | 2.18 s | 119.3 MiB | validation ok |
| Host venv | Synthetic manga PoC | 7 | 10 | ~1.5 s | — | validation ok, page 5 review/full-page |

Detection itself is much faster than the full export: the Pepper & Carrot
six-page gutter/Kumiko pass is 0.23 s (about 38 ms/page) on the development
host; the synthetic manga with fallbacks is 0.43 s. KFX
serialization, validation, preview rendering and container startup dominate
the full conversion. These numbers are not a prediction for real manga
volumes.

Detection quality and per-page findings are in
[detection-quality.md](detection-quality.md).

Other measured facts:

- Source archives were byte-identical after conversion (SHA-256 checked by the
  pipeline and tests).
- The container works with `--user 1000:1000` (non-root) and with its default
  entrypoint, which drops root to PUID=99/PGID=100.
- No GPU, model, CUDA or Kindle Previewer is present or needed.
- The 2 CPU / 4 GiB limit was applied; the conversion stayed far below it.

Detection metrics for the five real manga samples are in
[detection-quality.md](detection-quality.md): CV 541 panels, YOLO26 570,
hybrid 589 and multipass 590 across 98 pages, with difficult pages flagged for review. The hybrid
local annotation result and content-aware viewport checks are in
[hybrid-detection.md](hybrid-detection.md). Adaptive framing is evaluated
separately on the same cached 584-panel set in
[adaptive-framing.md](adaptive-framing.md): mean viewport/source area 1.098 and
815/815 text coverage versus 1.163 and 814/815 for legacy. No automatic
model/hybrid/adaptive KFX has been device-tested.

RC4 FMA Vol. 06 evaluation (local, RTL, multipass ONNX CPU, adaptive framing):
190 pages, 908 panels, 11 mandatory review pages (previous cached run: 41),
53 advisory pages, 789/789 substantive text boxes complete, 0 omitted. Page
187's missed top-right narrative panel is recovered. The previous five-chapter
annotation regression remains 129/129 matched, 0 false positives, mean IoU
0.972; see [release-0.1.0-rc.4.md](release-0.1.0-rc.4.md).

Browser-level editor tests are in `tests/browser/` (Playwright/Chromium):
rectangle creation, move/resize/delete/split/merge, undo/redo, candidate
switching, coordinate mapping at two display sizes, zoom editing, preview,
save/approve and reload persistence.

A Pannello/Kumiko smoke run on the synthetic Western book (with
`--fallback none`) returned 8 panels in 0.3 s but reduced six of seven pages to
a full-page box and split the spread in half. That is a synthetic-art failure,
not a detection-quality measurement; it is recorded in
[research.md](research.md). Phase 2 rejects a full-page box as a successful
panel and marks such pages for review.

## 4. Physical Kindle test

### Phase 1 (completed, user-reported)

The two Phase 1 files below passed the acceptance checks on the target device:

```text
artifacts/poc/PoC-Western.kfx
artifacts/poc/PoC-Manga.kfx
```

See [device-validation.md](device-validation.md).

### Phase 2 revised automatic files (not yet device-tested)

```text
~/panelforge-test/results-phase2b/<chapter>/<chapter>.kfx
~/panelforge-test/results-phase2b/KINDLE_TEST.md
~/panelforge-test/results-phase2b-comparison/  before/after previews
~/panelforge-test/results/                     previous results, preserved
```

The five revised chapters were evaluated and pass structural validation. Their
KFX, previews, hashes and page-specific acceptance checks are outside the
repository (copyrighted sources are not committed). Annotated local pages are
in `~/panelforge-test/eval/annotations.json`. To re-run:

```bash
python scripts/evaluate_samples.py /path/to/samples /path/to/out --convert
python scripts/evaluate_annotations.py annotations.json old-results new-results
panelforge inference-benchmark /input/manga --backends onnx-cpu,ncnn-cpu,ncnn-vulkan
```

Then transfer the generated `<stem>/<stem>.kfx` files and run the same
acceptance checks. Automatic detection must be evaluated for missed panels,
merged/split panels and reading order before the Phase 2 milestone is accepted.

### Phase 1 file details

The Phase 1 KFX files are generated by:

```bash
python scripts/make_poc_fixtures.py
panelforge convert artifacts/poc/PoC-Western.cbz \
  --panels artifacts/poc/PoC-Western.panels.json \
  --output artifacts/poc/PoC-Western.kfx
panelforge convert artifacts/poc/PoC-Manga.cbz \
  --panels artifacts/poc/PoC-Manga.panels.json \
  --output artifacts/poc/PoC-Manga.kfx
```

Do not use Send to Kindle for these files; it rejects direct KFX uploads and
may strip the metadata.

### What each file demonstrates

| File | Direction | Content |
|---|---|---|
| `PoC-Western.kfx` | LTR | 7 pages, 15 panels, asymmetric and overlapping layouts, one full-page illustration, one double-page spread |
| `PoC-Manga.kfx` | RTL | Same layouts, numbers drawn in right-to-left order, ComicInfo declares `YesAndRightToLeft` |

Every panel is numbered in large type in the intended order. A quadrant-based
virtual panel system would visit a different sequence and would not zoom to
the exact rectangles.

### Expected sequences

Western (LTR):

- Page 2: 1 top-left wide → 2 top-right tall → 3 lower-left small → 4 wide bottom.
- Page 3: 1 left tall → 2 middle top → 3 middle bottom → 4 right tall.
- Page 5: 1 background → 2 overlapping inset → 3 irregular.
- Page 6 (spread): 1 left top → 2 left bottom → 3 right page.
- Page 7: 1 final panel.
- Pages 1 and 4: no panel navigation; the full page is shown.

Manga (RTL):

- Page 2: 1 top-right tall → 2 top-left wide → 3 wide bottom → 4 lower-left small.
- Page 3: 1 right tall → 2 middle top → 3 middle bottom → 4 left tall.
- Page 5: 1 overlapping inset → 2 background → 3 irregular.
- Page 6 (spread): 1 right page → 2 left top → 3 left bottom.
- Page 7: 1 final panel.
- Pages 1 and 4: no panel navigation.

### Acceptance checks

1. The book opens in the original Kindle reader without conversion or
   jailbreak.
2. On a page with panels, the reading UI offers panel navigation (the relevant
   Panel View / Guided View setting may need to be enabled; record which).
3. Tapping/advancing visits the printed numbers in order.
4. The zoom rectangle matches the printed panel, not a page quadrant and not a
   half-page region.
5. The full-page pages remain readable as full pages.
6. Page turns follow the book direction: LTR for Western, RTL for Manga.
7. The 2528×1680 spread is displayed without cropping its panels.
8. Record firmware version, model, setting used, and any difference between the
   two books.

### Failure procedure

If the file opens but does not enter Guided View, do not call the milestone
complete. Record exactly what happens, then test one variable at a time from
the matrix in [kfx-guided-view.md](kfx-guided-view.md):

1. Toggle the Kindle reading setting.
2. Change `CanonicalFormat` from 2.0 to 1.0. PanelForge emits 2.0 to match
   Kindle Create and Bokai; kckfxgen's device-validated virtual-panel build
   used 1.0.
3. Add `pan_zoom: enabled` to `document_data`.
4. Add `virtual_panel: enabled` to page templates while keeping publisher
   panels.
5. Compare a Kindle Create-produced file if one is legitimately available.

Do not declare success because a KFX file was generated or because
publisher-panel metadata is present. The device behaviour is the gate.

## 5. Reproducibility

- Dependency versions are pinned in `pyproject.toml`.
- The KDF uses the source SHA-256 in a deterministic `book_id`.
- The KFX container still contains a generated PDOC ASIN/content id from
  kfxlib, so files are not byte-for-byte reproducible. Structural
  reproducibility is what the tests assert.
- Synthetic fixtures are generated from `scripts/make_poc_fixtures.py`; they
  contain no copyrighted material.
