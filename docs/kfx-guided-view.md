# KFX Guided View structure

> **Status: device-validated for Phase 1.** The exact structure below (including
> `CanonicalFormat` 2.0, publisher-panel flags, region → target → window →
> image and page templates without `virtual_panel`) passed physical Guided View
> on the target Kindle for both PoC books. It is frozen and protected by a
> regression test. See [device-validation.md](device-validation.md). Phase 2
> keeps the same fragment chain and panel formula, but the 2026-12-02 revision
> adds an optional expanded zoom viewport and retains the `$424` cover
> reference. Those two uses are **not device-tested** and require a new test.
> Do not alter the core structures without a new device test.

This is the format-specific evidence for PanelForge's exporter. It describes
the fragments PanelForge writes, the geometry contract, and what the validator
checks. It does **not** claim device behaviour; see the handover for that gate.

## 1. Route

```text
CBZ pages ──► KPF (SQLite book.kdf + book.kcb) ──► KFX (CONT container)
              authored by PanelForge                  serialized by vendored kfxlib
```

PanelForge authors the KDF directly. kfxlib performs the KPF → KFX container
serialization (Ion binary container, index, entity map, position maps,
CanonicalFormat, PDOC metadata, cover fixes). The KDF is the same authoring
format Kindle Create produces; the serializer is the one used by the calibre
KFX Output plugin.

The intermediate KPF is not required downstream. It is kept only with
`--keep-kpf` for diagnosis.

## 2. Book-level declarations

`book_metadata` (`$490`), category `kindle_capability_metadata`:

```ion
{ key: "yj_fixed_layout",      value: 1 }
{ key: "yj_publisher_panels",  value: 1 }   // only when panels exist
```

`content_features` (`$585`):

```ion
{ namespace: "SDK.Marker", key: "CanonicalFormat",
  version_info: { version: { major_version: 2, minor_version: 0 } } }
{ namespace: "com.amazon.yjconversion", key: "yj_non_pdf_fixed_layout",
  version_info: { version: { major_version: 2, minor_version: 0 } } }
{ namespace: "com.amazon.yjconversion", key: "yj_publisher_panels",
  version_info: { version: { major_version: 2, minor_version: 0 } } }  // panels
```

PanelForge declares `CanonicalFormat` 2.0 explicitly; kfxlib leaves an existing declaration alone. `document_data` (`$538`) carries
`direction: ltr|rtl`, `writing_mode: horizontal_tb`, the reading order and the
section list.

`yj_publisher_panels` is a capability, not a virtual-panel switch. PanelForge
does not set `virtual_panel: enabled` on page templates, because virtual
panels are the quadrant fallback the project explicitly rejects. Whether the
firmware needs that property as a precondition is an open device question
(documented in [research.md](research.md)).

## 3. Per-page structure

Each page is one `section` (`$260`) with one page template and one `storyline`
(`$259`):

```ion
// $260
{ section_name: cN,
  page_templates: [ structure::{
      kfx_id: iN, story_name: lN,
      fixed_width: <page px>, fixed_height: <page px>,
      layout: scale_fit, float: center, type: container } ] }

// $259
{ story_name: lN,
  content_list: [
      <page image element>,
      <panel region 1>, <zoom target 1>,
      <panel region 2>, <zoom target 2>, ...
  ] }
```

The page image element is `type: image`, `resource_name: eN`; the resource is
an `external_resource` (`$164`) whose bytes live in a `bcRawMedia` (`$417`)
fragment. Page boxes come from the encoded image dimensions, so full-page
pages keep their original shape.

## 4. One panel

```ion
// tappable region on the page
{ kfx_id: qNN, position: fixed,
  left:   { value: <x*100>, unit: percent },
  top:    { value: <y*100>, unit: percent },
  width:  { value: <w*100>, unit: percent },
  height: { value: <h*100>, unit: percent },
  ordinal: <1..N>,
  activate: [ { action: zoom_in, target: xNN, source: qNN } ],
  type: container, content_list: [] }

// what the action opens
{ kfx_id: xNN, type: zoom_target, layout: vertical,
  content_list: [
    { kfx_id: yNN, position: fixed, ...window rect...,
      type: container,
      content_list: [
        { kfx_id: zNN, position: fixed, ...image rect...,
          type: image, resource_name: eN } ] } ] }
```

Symbol IDs used by the validator (shared `YJ_symbols` table):

| Field | Symbol | Field | Symbol |
|---|---|---|---|
| `id` | `$155` | `ordinal` | `$427` |
| `type` | `$159` | `activate` | `$426` |
| `content_list` | `$146` | `action` | `$428` |
| `left` | `$59` | `target` | `$163` |
| `top` | `$58` | `source` | `$474` |
| `width` | `$56` | `resource_name` | `$175` |
| `height` | `$57` | `layout` | `$156` |
| `position` | `$183` | `zoom_target` | `$439` |

## 5. Geometry contract

The rectangles are distinct:

- `source`: the detected panel on the page, in page fractions, top-left
  origin. It is the tappable region.
- `viewport`: optional region actually shown in the magnified view. Automatic
  the CV detector sets it to `source` expanded by 1.2% of the page on each side (and up to 18% across an interrupted vertical gutter); the model/hybrid path uses content-aware balloon viewports, see hybrid-detection.md
  (clipped), so dialogue crossing the panel border remains visible. When
  absent it equals `source`. Phase 1 panels have no viewport, so its validated
  behaviour is `viewport == source`.
- `window`: where the magnified view appears, in page fractions. It is the
  largest rectangle with the **viewport's** aspect ratio that fits inside the
  page with a margin (default 3% per side), centred. Matching aspect prevents
  distortion.
- `image`: the page image placed inside the window, in **fractions of the
  window**. Sides may be negative or exceed 1.0.

Given a viewport rect `(x, y, w, h)` (or the source when no viewport is set):

```text
image.left   = -x / w
image.top    = -y / h
image.width  =  1 / w
image.height =  1 / h
```

The validator inverts this:

```text
visible.left   = -image.left   / image.width
visible.top    = -image.top    / image.height
visible.width  =  1 / image.width
visible.height =  1 / image.height
```

and requires `visible == viewport` within 1.5e-3, plus
`window.aspect == viewport.aspect` and `source ⊆ viewport`. This catches a
manually supplied window or image that would stretch or crop the wrong region.
The KFX itself does not carry a separate viewport field; the validator compares
the parsed visible rectangle with the expected PanelSet viewport (falling back
to source for old metadata).

The window position does not affect which page region is shown; it only
affects how large the magnified view is. If a future exporter changes the
window, the image formula stays the same.

## 6. Ordinals and direction

- `ordinal` is 1-based and must be 1..N on each page. The device is expected to
  follow it within the page.
- `document_data.direction` is the book-level page-turn direction (`rtl` for
  manga, `ltr` for Western comics). It is independent of panel ordinals: a
  right-to-left page can have ordinals 1,2,3 that follow right-to-left reading.
- The source archive's panel order is preserved; the exporter never re-sorts
  by geometry. Phase 2 detection must supply the correct order.
- A cover page does not reorder or remove pages. `cover_image` points at the
  chosen page's image resource; page 1 remains the first reading page.

## 6a. Cover metadata

- The title metadata (`$490`) and flat metadata (`$258`) both carry
  `cover_image`; `$258.$424` is retained for PDOC books. Only `$224` (ASIN) is
  removed.
- The cover page is ComicInfo `<Pages><Page Image="N" Type="FrontCover"/>`,
  else source page 1. `--cover-page N` overrides it (1-based).
- The cover points at the normal page image resource. No `$214` thumbnail
  resource is authored by PanelForge; kfxlib updates a thumbnail only if one
  already exists. Library-thumbnail behaviour therefore needs device evidence.

## 7. Validation

`panelforge validate` loads the KFX with the same vendored kfxlib parser and
then independently walks `$259` content lists. It verifies:

- `CONT` signature and parseability;
- `yj_fixed_layout` and, when panels exist, `yj_publisher_panels` in
  `book_metadata`;
- `yj_non_pdf_fixed_layout` and `yj_publisher_panels` in `content_features`;
- document direction against the expected panel set;
- one section per page, in reading order;
- every region's ordinal, source rectangle and `zoom_in` target;
- every target's window and image rectangles, aspect and visible region;
- every panel element has a reading position in `$265`;
- every `resource_name` resolves to an `external_resource`;
- page/panel counts and source rectangles match the expected PanelSet;
- kfxlib's own consistency/position-map diagnostics contain no unexpected
  errors or warnings (benign authoring-metadata notices are filtered).

The validator cannot verify the device's rendering. A second parser (Bokai
0.2.0 `kfx-dump`) was also run on the generated PoC files as a cross-check;
it found the same 15 `zoom_target` entities and the publisher-panel flags.

## 8. Device test matrix

The primary structure has already passed (Phase 1). This matrix remains useful
if a future change or a different firmware/model misbehaves. Change one
variable at a time and record the result:

1. Primary: current output, Panel View / Guided View setting toggled in the
   Kindle reader.
2. Change `CanonicalFormat` to 1.0 (kckfxgen's device-validated virtual-panel
   build used 1.0; Kindle Create and Bokai use 2.0).
3. Add `pan_zoom: enabled` to `document_data`.
4. Add `virtual_panel: enabled` to page templates (Bokai-style), keeping
   publisher panels.
5. Compare a Kindle Create-produced KPF/KFX for the same synthetic pages, if
   legitimately available, to see which book-level capabilities it declares.

Do not change several variables at once. A KFX that merely opens is not
evidence that Guided View works.


## Cover metadata and thumbnail

The exporter emits `cdeType=PDOC`, retains ASIN/content_id in flat `$258` and
title metadata, and adds a `$214` thumbnail resource generated from the selected
cover page. `$424` still points at the original cover image resource. Existing
`$214` handling in kfxlib refreshes the embedded thumbnail. Sources without a
dedicated cover use page 1 while keeping it in the normal reading sequence.

The exporter identity is `panelforge-kfx-v2-cover`; old manifests are shown as
`exporter_outdated` and can be fixed with a normal re-export from cached panels
(no redetection). Physical test: PDOC thumbnail and Guided View passed on
Kindle Paperwhite Signature Edition 12th generation, firmware 5.20.2.0.1.
