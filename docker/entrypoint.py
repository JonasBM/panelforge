#!/usr/bin/env python3
"""Drop root to PUID/PGID, then exec the requested command.

Unraid starts containers as root and expects the application to run as the
share owner (default nobody:users = 99:100). No user account is required;
the process is switched with setuid/setgid directly. A container started with
``--user`` is already unprivileged and is left alone.
"""

from __future__ import annotations

import os
import sys


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        print(f"panelforge: invalid {name}={raw!r}; using {default}", file=sys.stderr)
        return default
    if value < 0:
        print(f"panelforge: negative {name}={value}; using {default}", file=sys.stderr)
        return default
    return value


def _ensure_dir(path: str) -> None:
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        print(f"panelforge: cannot create {path}: {exc}", file=sys.stderr)


def main() -> int:
    pUid = _int_env("PUID", 99)
    pGid = _int_env("PGID", 100)
    try:
        umask = int(os.environ.get("UMASK", "002"), 8)
        os.umask(umask)
    except ValueError:
        os.umask(0o002)

    if os.geteuid() == 0:
        for name in ("/config", "/cache", "/panelforge/Books", "/panelforge/Metadata",
                     "/exchange", "/work", "/work/tmp", "/tmp"):
            _ensure_dir(name)
        for name in ("/config", "/cache", "/panelforge/Books", "/panelforge/Metadata",
                     "/exchange", "/work", "/work/tmp"):
            try:
                os.chown(name, pUid, pGid)
            except OSError as exc:
                print(f"panelforge: cannot chown {name} to {pUid}:{pGid}: {exc}", file=sys.stderr)
        try:
            os.setgroups([])
            os.setgid(pGid)
            os.setuid(pUid)
        except OSError as exc:
            print(f"panelforge: cannot drop privileges: {exc}", file=sys.stderr)
            return 1

    print(
        f"panelforge: running as UID {os.getuid()} GID {os.getgid()}",
        file=sys.stderr,
    )

    if len(sys.argv) < 2:
        print("panelforge: no command", file=sys.stderr)
        return 2
    argv = sys.argv[1:]
    subcommands = {
        "inspect", "detect", "preview", "export", "convert", "validate", "batch",
        "doctor", "serve", "scan", "worker", "backup", "reindex",
        "reset-password", "inference-benchmark",
    }
    if argv[0].startswith("-") or argv[0] in subcommands:
        # `docker run panelforge:test doctor --json` should behave like the CLI.
        argv = ["panelforge", *argv]
    os.execvp(argv[0], argv)
    return 1  # unreachable


if __name__ == "__main__":
    raise SystemExit(main())
