# PUID/PGID validation — v0.1.0-rc.1

Date: 2026-12-03. Final image: `panelforge:v0.1.0-rc.1`
(`e2a6ddbba014`), run with `--cpus=2 --memory=4g`, `PUID=99`, `PGID=100`.

## Result

The application processes run as **UID 99, GID 100**, not 99/99:

```
panelforge: running as UID 99 GID 100
/proc/1/status: Uid: 99 99 99 99   Gid: 100 100 100 100
worker PID:     Uid: 99 99 99 99   Gid: 100 100 100 100
```

`/health` now reports `{"process": {"uid": 99, "gid": 100}}`, so the deployed
values are directly observable without inspecting `/proc`.

## Files and mounts

After discovery and conversion:

- `/config/panelforge.db`, `/config/settings.json` → `99:100`
- `/metadata/.../panels.json`, manifests, previews → `99:100`
- `/output/...kfx` → `99:100`
- source library → mounted `:ro`, read by UID 99; no ownership changes made
- no recursive chown of library files was performed

The container is not privileged, has no added capabilities and no devices.
The source archive checksum is unchanged after processing.

## Why an audit may see 99/99

`docker exec <container> id` runs a new command as the container's configured
user (root in the default image), while PID 1 and the worker have already
dropped privileges. The correct check is `/proc/1/status`, `/proc/<worker>/status`
or the new `/health.process` fields. `--user` overrides PUID/PGID and is left
alone by the entrypoint; the release template uses the default drop path.

No UID/GID correction was needed beyond making the effective values explicit in
startup logs and health output.
