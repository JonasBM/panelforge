# Visual panel editor and persistent corrections

Date: 2026-12-03. Local implementation only; no physical-Kindle test, commit,
publication or Unraid deployment.

## 1. Where it lives

The editor is the primary action in the existing **Review** section:

- `/review` lists books with review flags and links **Edit panels**;
- `/books/{id}/edit?page=N` opens the editor;
- `/books/{id}` also links the editor, the filtered **Page gallery**, and the
  one-click audit archive;
- `/books/{id}/gallery` shows preview thumbnails filtered by severity and review
  reason.

The page image is served from the source archive by the service; filesystem
paths are never exposed to the browser.

## 2. Editor features

- Original page at full archive resolution, with numbered red activation
  rectangles and blue dashed effective-zoom viewports drawn separately.
- Candidate dropdown: `automatic`, `kumiko`, `model`, `hybrid`, `multipass`, and
  a saved manual override. Candidate selection is per page; choosing one page's
  candidate never changes another page.
- Add panel by drawing; move by dragging; resize with corner handles.
- Delete, split horizontally/vertically, merge multi-selected panels, and
  change reading order up/down.
- Edit the effective zoom viewport independently. The UI enforces that the
  viewport contains the activation rectangle.
- Mark a page as an intentional full-page illustration (zero panels).
- Undo/redo for all geometry operations (up to 60 snapshots).
- Reset the page to automatic detection.
- Approve the page or the whole book.
- Navigate directly between pages requiring review.
- Guided View preview in reading order. It crops the **effective viewport**, not
  the activation rectangle, and is clearly labelled as simulated geometry, not
  Kindle rendering.
- Administrator session login with HttpOnly/SameSite cookies and CSRF tokens;
  legacy HTTP Basic token remains supported for explicit installations.

## 3. API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/books/{id}/editor?page=N` | page, candidates, overrides revision, flagged pages |
| GET | `/api/books/{id}/editor/page/{n}/image` | original page image |
| POST | `/api/books/{id}/editor/page/{n}` | save page panels/viewport/full-page/approval |
| POST | `/api/books/{id}/editor/page/{n}/reset` | remove the page override |
| POST | `/api/books/{id}/editor/approve-book` | approve all pages |
| POST | `/api/books/{id}/editor/build-candidates` | run each detector once and cache per-page alternatives |

Writes accept a `revision` and reject a stale revision with **409 Conflict**.
They can optionally queue a re-export without rerunning detection.

## 4. Persistent corrections

`overrides.json` remains the storage contract. The schema now includes:

```json
{
  "schema": "panelforge.overrides",
  "version": 1,
  "revision": 7,
  "updated_at": "2026-12-03T12:00:00Z",
  "source_sha256": "…",
  "page_count": 22,
  "book_approved": false,
  "pages": [
    {
      "index": 10,
      "mode": "panels",
      "approved": true,
      "candidate_id": "automatic",
      "panels": [
        {"source": {"x": …}, "viewport": {"x": …}, "ordinal": 1}
      ]
    }
  ]
}
```

- Corrections are keyed to the **source archive SHA-256 and page index**.
  A changed source marks them stale rather than transferring coordinates.
- Saves are atomic and compare-and-swap under an exclusive file lock; a stale
  open editor cannot overwrite newer corrections.
- The worker applies overrides after **both** cached and fresh detection, so a
  correction survives a redetection, detector upgrade, container restart and
  image update. Re-export without redetection uses the cached panel set and the
  overrides.
- Overrides are copied through publication staging and never merged into
  automatic `panels.json`; manual provenance remains `manual`.
- The KFX exporter and storage contract are unchanged.

## 5. Detector candidates

`candidates.json` is stored beside `panels.json` in the metadata directory. It
contains per-page panel sets for `kumiko`, `model`, `hybrid` and `multipass`,
each with its detector version and warnings. The current automatic detection is
always offered separately. Building candidates is explicit and cached for the
same source checksum; the editor does not recompute a candidate per page.

Candidate selection is a **starting point**, not an automatic winner. The user
chooses, edits and saves an override; panel count is never used as the deciding
score.

## 6. Review and publication policy

Settings → Review and publication controls `review_policy` (saved in
`/config/settings.json`; `PANELFORGE_REVIEW_POLICY` only seeds a new install).
Per-book and per-series overrides take precedence over the global setting:
book → series → global. Only pages classified `review` are mandatory; internal
refinement diagnostics are `advisory`.

- `require` — **default**. If any page still requires review, metadata,
  previews and diagnostics are published so the editor can load the book, but
  the KFX is **not** published. The job/book state is `needs_review`.
- `warn` — publish the KFX and mark the book `completed_with_warnings`.
- `full-page` — explicit safe fallback: unresolved pages become intentional
  full-page illustrations, the fallback is recorded in warnings, and the book
  can publish.

Approving a page clears its review flag in the override. Approving the whole
book sets `book_approved`, which clears review for every page. A subsequent
convert/re-export publishes the KFX without rerunning detection.

## 7. Local demonstration

A disposable instance was created at
`~/panelforge-test/editor-demo/` with a copied Daemons 0003.1 sample, an
administrator login, detector `multipass`, and `review_policy=require`.

Steps exercised:

1. Initial detection produced `needs_review` with **no KFX output**.
2. Built and loaded all four detector candidates.
3. Opened page 11 in the editor, switched candidates, drew/moved/resized/
   deleted/split/merged panels, exercised undo/redo, edited the effective zoom
   region, previewed Guided View, saved, approved the page and book.
4. Stopped and restarted the service; the page still loaded with the saved
   geometry and approvals.
5. Queued a convert; it used cached detection + overrides and published a KFX
   (the no-redetection path is also asserted by an automated test that disables
   the detector). `panelforge validate` reported **OK** (22 pages, 97 panels,
   RTL, 22 resources). Source SHA-256 was unchanged.

Screenshots (real Chromium, Playwright):

- `~/panelforge-test/results-editor-rc/screenshots/01-editor.png`
- `02-candidate-switch.png`
- `03-zoom-edit.png`
- `04-preview.png` — simulated Guided View using the effective viewport
- `05-saved.png`
- `06-approved.png`
- `07-reloaded.png`
- `08-after-restart.png`
- `09-book-completed.png`

## 8. Tests

Python API/service tests (`pytest`):

- load editor payload and original page image;
- save panels with source and independent viewport;
- stale-revision 409 protection;
- restart recovery of corrections;
- cached re-export without detection (detector is monkeypatched to fail);
- KFX validation against saved corrections;
- reset page and approve whole book;
- candidate store includes all four detectors and per-page payloads.

Browser test (`tests/browser/editor_check.mjs`, Playwright/Chromium):

- panel creation, move, resize, delete, split and merge;
- undo/redo;
- candidate switching;
- coordinate mapping at 1500 px and 1100 px display widths;
- zoom viewport editing and simulated preview;
- save, page/book approval, reload persistence;
- API revision/approval checks.

Run:

```bash
cd tests/browser && npm install
PANELFORGE_URL=http://127.0.0.1:8099 PANELFORGE_USER=u \
PANELFORGE_PASSWORD='<local-token>' PANELFORGE_SHOTS=/tmp/editor-shots npm test
```

## 9. Docker release candidate

Built locally as `panelforge:editor-rc`.

- One-off conversion smoke test: `HxH0398.kfx` produced inside the container,
  18 pages / 127 panels / RTL; host validation passed.
- Service smoke test with the demo config, administrator login, mounted `/config`,
  `/output`, `/metadata`, `/work` and library: container reported **healthy**,
  `/health` returned status ok, and `/books/1/edit?page=11` returned HTTP 200.
- The canvas/editor JS is served from `/static/editor.js`; no CDN, external
  service or heavier model is used.

## 10. Regression protection and remaining limits

- Detection refinement now rejects balloon-only and large continuous-art
  splits, requires text for large partial splits, restores low-confidence
  model regions that were merged, and keeps thin text-bearing narrative panels
  while removing banners and unsupported slivers.
- Expanded regression annotations cover the nine additional pages: 129/129
  matched on the expanded local set with 0 false positives. This set is tuning
  and regression data, not an unseen held-out sample.
- The editor does not yet provide polygon/lasso panels or arbitrary rotation.
- Guided View preview is geometric simulation; only the physical Kindle test
  can verify device rendering. No device test was requested in this milestone.
- Candidate building runs each detector once per book and can take tens of
  seconds; candidates are cached by source checksum.
EOF