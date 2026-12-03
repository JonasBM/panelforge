"""Environment and dependency report."""

from __future__ import annotations

import importlib.metadata
import os
import platform
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import __version__
from .config import Settings
from .detection.inference import inference_status
from .detection.kumiko import KUMIKO_VERSION, kumiko_available


def _meminfo() -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, _, rest = line.partition(":")
            if rest.strip().endswith("kB"):
                values[key] = int(rest.strip().split()[0]) * 1024
    except OSError:
        pass
    return values


def _cgroup() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, path in (
        ("memory_max", Path("/sys/fs/cgroup/memory.max")),
        ("memory_current", Path("/sys/fs/cgroup/memory.current")),
        ("cpu_max", Path("/sys/fs/cgroup/cpu.max")),
    ):
        try:
            out[name] = path.read_text(encoding="ascii").strip()
        except OSError:
            pass
    return out


def _version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _writable(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, "missing"
    if not path.is_dir():
        return False, "not a directory"
    try:
        with tempfile.NamedTemporaryFile(dir=path, prefix=".panelforge-probe-", delete=True):
            pass
        return True, "writable"
    except OSError as exc:
        return False, f"not writable: {exc}"


def run_doctor(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or Settings()
    mem = _meminfo()
    kumiko_ok, kumiko_error = kumiko_available()
    kfxlib_ok = False
    kfxlib_error = None
    try:
        from .exporters.kfx import _install_calibre_stub

        _install_calibre_stub()
        from ._vendor import kfxlib  # noqa: F401

        kfxlib_ok = True
    except Exception as exc:  # pragma: no cover - environment dependent
        kfxlib_error = str(exc)

    paths = {}
    for name, path in settings.writable_paths().items():
        ok, detail = _writable(path)
        paths[name] = {"path": str(path), "ok": ok, "detail": detail}

    config_errors: list[str] = []
    try:
        if int(settings.jobs) < 1:
            config_errors.append("PANELFORGE_JOBS must be >= 1")
    except (TypeError, ValueError):
        config_errors.append("PANELFORGE_JOBS is not an integer")

    inference = inference_status(
        settings.model_dir,
        requested_backend=settings.inference_backend,
        allow_software_vulkan=settings.allow_software_vulkan,
        fallback_cpu=settings.inference_fallback_cpu,
        device_index=settings.inference_device,
    )
    report = {
        "panelforge": {
            "version": __version__,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "machine": platform.machine(),
            "is_64bit": platform.architecture()[0] == "64bit",
            "in_container": Path("/.dockerenv").exists(),
        },
        "resources": {
            "cpu_count": os.cpu_count(),
            "memory_total": mem.get("MemTotal"),
            "memory_available": mem.get("MemAvailable"),
            "cgroup": _cgroup(),
            "tmp_free": shutil.disk_usage(tempfile.gettempdir()).free,
        },
        "dependencies": {
            "amazon-ion": _version("amazon-ion"),
            "Pillow": _version("Pillow"),
            "defusedxml": _version("defusedxml"),
            "numpy": _version("numpy"),
            "opencv-python-headless": _version("opencv-python-headless"),
            "requests": _version("requests"),
            "kfxlib": "vendored" if kfxlib_ok else None,
            "kumiko": KUMIKO_VERSION if kumiko_ok else None,
            "onnxruntime": _version("onnxruntime"),
            "ncnn": _version("ncnn"),
        },
        "exporter": {
            "kfx": kfxlib_ok,
            "error": kfxlib_error,
        },
        "detectors": {
            "manual": True,
            "full-page": True,
            "kumiko": kumiko_ok,
            "kumiko_error": kumiko_error,
            "pannello": False,
            "model": bool(inference.get("onnxruntime") and not inference["onnxruntime"].get("error")),
            "note": "CV detector by default; optional ONNX/NCNN model detector",
        },
        "inference": inference,
        "paths": paths,
        "config_errors": config_errors,
    }
    report["path_errors"] = [name for name, p in paths.items() if not p["ok"]]
    report["ok"] = kfxlib_ok and kumiko_ok and not config_errors
    return report
