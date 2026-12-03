# Library scanning and automation

## 1. Discovery

The scanner recursively walks each enabled library for `.cbz`/`.zip` archives:

- natural archive identity is the relative POSIX path;
- hidden directories, `@eaDir`, recycle bins and `__MACOSX` are skipped;
- output/metadata/work/config trees are never scanned;
- symlinked files are skipped;
- files younger than `min_file_age_seconds` (default 60) are treated as
  possibly incomplete and skipped;
- size and modification time make unchanged-file checks cheap; a content
  SHA-256 is the durable identity used for processing and move detection;
- ComicInfo.xml provides series/volume/chapter/title/author/publisher/language
  and explicit reading direction; filename patterns are a fallback;
- a library's `default_direction` is used when metadata is absent. This is why
  the Hunter x Hunter test library must be configured as `rtl`; those archives
  have no ComicInfo.xml.

Default scan interval is 900 seconds. Scanning is the reliable baseline;
filesystem notifications are not required. A scan can be requested from the
UI/API (`POST /api/scan`).

## 2. First run

**The default is discovery only.** Installing the service does not convert the
existing library.

- Global `automation_enabled` defaults to `false`.
- Each library defaults to `manual`.
- The first scan creates book rows in `discovered` state and a job count
  estimate is available from the overview/API.
- Turning on full-library automation requires an explicit confirmation
  (`confirm_full_library=true` in the API, checkbox in the UI).

## 3. Policies

| Policy | Behaviour |
|---|---|
| `manual` | Discover only; conversion is an explicit per-book action. |
| `new` | Process files first seen after the policy was enabled. Existing discovered books are not retroactively queued. |
| `auto` | Process all eligible existing and new books once automation is explicitly enabled/confirmed. |

Global automation must also be enabled. The scanner checks both.

Enabling `new` stores `automation_since_ns`; only books whose `first_seen_ns`
is at or after that value are queued. This prevents a first install from being
treated as a mass import.

## 4. Changes, moves, missing sources

- **Modified source:** size/mtime/checksum change marks the book `outdated`;
  the old output and metadata are preserved. It is queued only under `auto`.
- **Moved source:** if a new path has the same checksum as a missing book, the
  existing book row is moved and its output/metadata retained; the duplicate
  new row is removed if it has no output and no active job.
- **Missing source:** availability becomes `missing`, state `source_missing`;
  generated books are never deleted. It is shown for review.
- **Reappearing source:** the scanner marks it present again; a changed
  checksum marks it `outdated`.

## 5. Duplicate and incomplete protection

- `(library_id, relative_path)` is unique.
- A partial unique index allows only one active job per book.
- Enqueue is idempotent while a job is active.
- Files must be old enough and have stable size/mtime around the read.
- Source checksum is verified before processing and again before publication.
- ZIP entries are read safely; path traversal, symlinks, encryption and
  excessive sizes are rejected.

## 6. Cache invalidation

Cached metadata is reused when the source checksum and schema match and the
detector version is unchanged. If the detector version changed and the book has
no manual overrides, the book is re-detected. If `overrides.json` exists, the
old panels are reused so manual corrections are not lost; users can force a
fresh detection with **Redetect**, and the overrides are re-applied. An exporter
change regenerates KFX from cached panels. A source change forces new
detection; overrides are preserved but not blindly applied.

## 7. Multiple libraries

Add entries under `libraries` in `/config/settings.json` (or `PUT
/api/settings`). Each has an id, path, default direction and automation policy.
Output paths are namespaced by library id when more than one library exists.
Metadata paths always include the library id.

Example:

```json
{
  "libraries": [
    {"id": "manga",  "path": "/input/manga",  "default_direction": "rtl", "automation": "manual"},
    {"id": "comics", "path": "/input/comics", "default_direction": "ltr", "automation": "manual"}
  ]
}
```
