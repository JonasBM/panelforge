"""Persistent service configuration.

Unraid host paths live only in the template/documentation. Application logic
uses container paths and environment overrides; every path is configurable.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..errors import InputError
from ..metadata.config import MetadataConfig
from ..models import normalize_direction

SETTINGS_FILE = "settings.json"
DEFAULT_SCAN_INTERVAL = 900
DEFAULT_PORT = 8080


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class LibraryConfig:
    id: str
    path: Path
    default_direction: str = "rtl"
    automation: str = "manual"  # manual | new | auto
    enabled: bool = True
    # Unix nanoseconds; "new" automation only queues books seen after this.
    automation_since_ns: int | None = None

    def validate(self) -> None:
        if not self.id or not all(c.isalnum() or c in "._-" for c in self.id):
            raise InputError(f"invalid library id {self.id!r}")
        if self.automation not in {"manual", "new", "auto"}:
            raise InputError(f"library {self.id}: automation must be manual, new or auto")
        normalize_direction(self.default_direction)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LibraryConfig:
        return cls(
            id=str(data["id"]),
            path=Path(data["path"]).expanduser(),
            default_direction=normalize_direction(data.get("default_direction", "rtl")),
            automation=str(data.get("automation", "manual")),
            enabled=bool(data.get("enabled", True)),
            automation_since_ns=data.get("automation_since_ns"),
        )


@dataclass
class CwaConfig:
    """Optional PanelForge -> Calibre-Web-Automated handoff."""

    enabled: bool = field(
        default_factory=lambda: os.environ.get("PANELFORGE_CWA_ENABLED", "").lower()
        in {"1", "true", "yes", "on"}
    )
    ingest_dir: Path = field(
        default_factory=lambda: Path(_env("PANELFORGE_CWA_INGEST_DIR", "/cwa-book-ingest"))
    )
    handoff_dir: Path = field(
        default_factory=lambda: Path(_env("PANELFORGE_CWA_HANDOFF_DIR", "/cwa-handoff"))
    )
    calibre_config_dir: Path = field(
        default_factory=lambda: Path(
            _env("PANELFORGE_CWA_CALIBRE_CONFIG_DIR", "/cwa-calibre-config")
        )
    )
    plugin_dir_in_cwa: str = field(
        default_factory=lambda: _env(
            "PANELFORGE_CWA_PLUGIN_DIR", "/config/.config/calibre/plugins"
        )
    )
    retry_minutes: int = 15
    max_attempts: int = 4

    def validate(self) -> None:
        if self.retry_minutes < 1 or self.retry_minutes > 24 * 60:
            raise InputError("CWA retry interval must be between 1 and 1440 minutes")
        if self.max_attempts < 1 or self.max_attempts > 50:
            raise InputError("CWA max attempts must be between 1 and 50")
        if not str(self.plugin_dir_in_cwa).startswith("/"):
            raise InputError("CWA plugin directory must be an absolute container path")
        if self.enabled:
            for label, path in (
                ("ingest", self.ingest_dir),
                ("handoff", self.handoff_dir),
                ("Calibre config", self.calibre_config_dir),
            ):
                if not str(path).startswith("/"):
                    raise InputError(f"CWA {label} directory must be an absolute container path")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "ingest_dir": str(self.ingest_dir),
            "handoff_dir": str(self.handoff_dir),
            "calibre_config_dir": str(self.calibre_config_dir),
            "plugin_dir_in_cwa": self.plugin_dir_in_cwa,
            "retry_minutes": self.retry_minutes,
            "max_attempts": self.max_attempts,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CwaConfig:
        data = data or {}
        return cls(
            enabled=bool(data.get("enabled", False)),
            ingest_dir=Path(data.get("ingest_dir") or _env("PANELFORGE_CWA_INGEST_DIR", "/cwa-book-ingest")),
            handoff_dir=Path(data.get("handoff_dir") or _env("PANELFORGE_CWA_HANDOFF_DIR", "/cwa-handoff")),
            calibre_config_dir=Path(
                data.get("calibre_config_dir")
                or _env("PANELFORGE_CWA_CALIBRE_CONFIG_DIR", "/cwa-calibre-config")
            ),
            plugin_dir_in_cwa=str(
                data.get("plugin_dir_in_cwa")
                or _env("PANELFORGE_CWA_PLUGIN_DIR", "/config/.config/calibre/plugins")
            ),
            retry_minutes=int(data.get("retry_minutes", 15)),
            max_attempts=int(data.get("max_attempts", 4)),
        )


@dataclass
class ServiceSettings:
    config_dir: Path = field(default_factory=lambda: Path(_env("PANELFORGE_CONFIG", "/config")))
    output_dir: Path = field(default_factory=lambda: Path(_env("PANELFORGE_OUTPUT", "/output")))
    metadata_dir: Path = field(default_factory=lambda: Path(_env("PANELFORGE_METADATA", "/metadata")))
    work_dir: Path = field(default_factory=lambda: Path(_env("PANELFORGE_WORK", "/work")))
    model_dir: Path = field(default_factory=lambda: Path(_env("PANELFORGE_MODEL_DIR", "/models")))
    detector: str = field(default_factory=lambda: _env("PANELFORGE_DETECTOR", "multipass"))
    inference_backend: str = field(default_factory=lambda: _env("PANELFORGE_INFERENCE_BACKEND", "onnx-cpu"))
    inference_device: int | None = field(default_factory=lambda: int(os.environ["PANELFORGE_INFERENCE_DEVICE"]) if os.environ.get("PANELFORGE_INFERENCE_DEVICE", "").isdigit() else None)
    allow_software_vulkan: bool = field(default_factory=lambda: os.environ.get("PANELFORGE_ALLOW_SOFTWARE_VULKAN", "").lower() in {"1","true","yes"})
    inference_fallback_cpu: bool = field(default_factory=lambda: os.environ.get("PANELFORGE_INFERENCE_FALLBACK_CPU", "1").lower() not in {"0","false","no"})
    host: str = field(default_factory=lambda: _env("PANELFORGE_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(_env("PANELFORGE_PORT", str(DEFAULT_PORT))))
    scan_interval_seconds: int = DEFAULT_SCAN_INTERVAL
    stability_seconds: float = 2.0
    min_file_age_seconds: int = 60
    max_attempts: int = 3
    work_retention_hours: int = 48
    preview_max_width: int = 900
    automation_enabled: bool = False
    review_policy: str = field(default_factory=lambda: _env("PANELFORGE_REVIEW_POLICY", "require"))
    framing: str = field(default_factory=lambda: _env("PANELFORGE_FRAMING", "adaptive"))
    session_hours: int = field(default_factory=lambda: int(_env("PANELFORGE_SESSION_HOURS", "12")))
    secure_cookies: bool = field(default_factory=lambda: _env("PANELFORGE_SECURE_COOKIES", "").lower() in {"1", "true", "yes"})
    worker_paused: bool = False
    auth_token: str = field(default_factory=lambda: _env("PANELFORGE_AUTH_TOKEN", ""))
    profile: str = "default"
    log_level: str = field(default_factory=lambda: _env("PANELFORGE_LOG_LEVEL", "INFO"))
    metadata: MetadataConfig = field(default_factory=MetadataConfig)
    cwa: CwaConfig = field(default_factory=CwaConfig)
    libraries: list[LibraryConfig] = field(default_factory=list)

    @property
    def db_path(self) -> Path:
        return self.config_dir / "panelforge.db"

    @property
    def logs_dir(self) -> Path:
        return self.config_dir / "logs"

    @property
    def backups_dir(self) -> Path:
        return self.config_dir / "backups"

    @property
    def settings_path(self) -> Path:
        return self.config_dir / SETTINGS_FILE

    @property
    def metadata_cache_path(self) -> Path:
        return self.config_dir / "metadata-cache.db"

    def library(self, library_id: str) -> LibraryConfig:
        for lib in self.libraries:
            if lib.id == library_id:
                return lib
        raise KeyError(library_id)

    def validate(self) -> None:
        if self.detector not in {"kumiko", "model", "hybrid", "multipass"}:
            raise InputError("detector must be kumiko, model, hybrid or multipass")
        if self.session_hours < 1 or self.session_hours > 168:
            raise InputError("session duration must be between 1 and 168 hours")
        if self.review_policy not in {"require", "warn", "full-page"}:
            raise InputError("review policy must be require, warn or full-page")
        if self.framing not in {"adaptive", "legacy"}:
            raise InputError("framing must be adaptive or legacy")
        if self.inference_backend not in {"onnx-cpu", "ncnn-cpu", "ncnn-vulkan", "auto"}:
            raise InputError("invalid inference backend")
        if self.port <= 0 or self.port > 65535:
            raise InputError(f"invalid port {self.port}")
        try:
            self.metadata.validate()
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        self.cwa.validate()
        if self.scan_interval_seconds < 5:
            raise InputError("scan interval must be at least 5 seconds")
        ids = set()
        paths = set()
        for lib in self.libraries:
            lib.validate()
            if lib.id in ids:
                raise InputError(f"duplicate library id {lib.id!r}")
            if str(lib.path) in paths:
                raise InputError(f"duplicate library path {lib.path}")
            ids.add(lib.id)
            paths.add(str(lib.path))

    def ensure_dirs(self) -> None:
        for path in (self.config_dir, self.output_dir, self.metadata_dir, self.work_dir,
                     self.logs_dir, self.backups_dir):
            path.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_dir": str(self.config_dir),
            "output_dir": str(self.output_dir),
            "metadata_dir": str(self.metadata_dir),
            "work_dir": str(self.work_dir),
            "model_dir": str(self.model_dir),
            "detector": self.detector,
            "inference_backend": self.inference_backend,
            "inference_device": self.inference_device,
            "allow_software_vulkan": self.allow_software_vulkan,
            "inference_fallback_cpu": self.inference_fallback_cpu,
            "host": self.host,
            "port": self.port,
            "scan_interval_seconds": self.scan_interval_seconds,
            "stability_seconds": self.stability_seconds,
            "min_file_age_seconds": self.min_file_age_seconds,
            "max_attempts": self.max_attempts,
            "work_retention_hours": self.work_retention_hours,
            "preview_max_width": self.preview_max_width,
            "automation_enabled": self.automation_enabled,
            "review_policy": self.review_policy,
            "framing": self.framing,
            "session_hours": self.session_hours,
            "secure_cookies": self.secure_cookies,
            "worker_paused": self.worker_paused,
            # Legacy token auth is environment-only; never persist it.
            "auth_token": "",
            "profile": self.profile,
            "log_level": self.log_level,
            "metadata": self.metadata.to_dict(),
            "cwa": self.cwa.to_dict(),
            "libraries": [lib.to_dict() for lib in self.libraries],
        }

    def save(self) -> Path:
        self.validate()
        self.ensure_dirs()
        path = self.settings_path
        fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.to_dict(), fh, indent=2)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServiceSettings:
        libraries = [LibraryConfig.from_dict(x) for x in data.get("libraries", [])]
        if not libraries:
            libraries = [_default_library()]
        settings = cls(
            config_dir=Path(data.get("config_dir", _env("PANELFORGE_CONFIG", "/config"))),
            output_dir=Path(data.get("output_dir", _env("PANELFORGE_OUTPUT", "/output"))),
            metadata_dir=Path(data.get("metadata_dir", _env("PANELFORGE_METADATA", "/metadata"))),
            work_dir=Path(data.get("work_dir", _env("PANELFORGE_WORK", "/work"))),
            model_dir=Path(data.get("model_dir", _env("PANELFORGE_MODEL_DIR", "/models"))),
            detector=str(data.get("detector", _env("PANELFORGE_DETECTOR", "multipass"))),
            inference_backend=str(data.get("inference_backend", _env("PANELFORGE_INFERENCE_BACKEND", "onnx-cpu"))),
            inference_device=(int(data["inference_device"]) if data.get("inference_device") is not None else None),
            allow_software_vulkan=bool(data.get("allow_software_vulkan", os.environ.get("PANELFORGE_ALLOW_SOFTWARE_VULKAN", "").lower() in {"1","true","yes"})),
            inference_fallback_cpu=bool(data.get("inference_fallback_cpu", True)),
            host=str(data.get("host", _env("PANELFORGE_HOST", "0.0.0.0"))),
            port=int(data.get("port", _env("PANELFORGE_PORT", str(DEFAULT_PORT)))),
            scan_interval_seconds=int(data.get("scan_interval_seconds", DEFAULT_SCAN_INTERVAL)),
            stability_seconds=float(data.get("stability_seconds", 2.0)),
            min_file_age_seconds=int(data.get("min_file_age_seconds", 60)),
            max_attempts=int(data.get("max_attempts", 3)),
            work_retention_hours=int(data.get("work_retention_hours", 48)),
            preview_max_width=int(data.get("preview_max_width", 900)),
            automation_enabled=bool(data.get("automation_enabled", False)),
            review_policy=str(data.get("review_policy", os.environ.get("PANELFORGE_REVIEW_POLICY", "require"))),
            framing=str(data.get("framing", os.environ.get("PANELFORGE_FRAMING", "adaptive"))),
            session_hours=int(data.get("session_hours", os.environ.get("PANELFORGE_SESSION_HOURS", "12"))),
            secure_cookies=bool(data.get("secure_cookies", os.environ.get("PANELFORGE_SECURE_COOKIES", "").lower() in {"1", "true", "yes"})),
            worker_paused=bool(data.get("worker_paused", False)),
            auth_token=str(data.get("auth_token", _env("PANELFORGE_AUTH_TOKEN", ""))),
            profile=str(data.get("profile", "default")),
            log_level=str(data.get("log_level", _env("PANELFORGE_LOG_LEVEL", "INFO"))),
            metadata=MetadataConfig.from_dict(data.get("metadata")),
            cwa=CwaConfig.from_dict(data.get("cwa")),
            libraries=libraries,
        )
        settings.validate()
        return settings

    @classmethod
    def load(cls, config_dir: Path | str | None = None) -> ServiceSettings:
        config_dir = Path(config_dir or _env("PANELFORGE_CONFIG", "/config")).expanduser()
        path = config_dir / SETTINGS_FILE
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise InputError(f"cannot read {path}: {exc}") from exc
            settings = cls.from_dict(data)
            # Container/deployment environment overrides the persisted values;
            # the file remains the source for libraries and policies.
            if os.environ.get("PANELFORGE_AUTH_TOKEN"):
                settings.auth_token = os.environ["PANELFORGE_AUTH_TOKEN"]
            if os.environ.get("PANELFORGE_PORT"):
                try:
                    settings.port = int(os.environ["PANELFORGE_PORT"])
                except ValueError:
                    pass
            if os.environ.get("PANELFORGE_HOST"):
                settings.host = os.environ["PANELFORGE_HOST"]
            for attr, env in (("output_dir", "PANELFORGE_OUTPUT"),
                              ("metadata_dir", "PANELFORGE_METADATA"),
                              ("work_dir", "PANELFORGE_WORK")):
                if os.environ.get(env):
                    setattr(settings, attr, Path(os.environ[env]))
            if os.environ.get("PANELFORGE_CWA_ENABLED"):
                settings.cwa.enabled = os.environ["PANELFORGE_CWA_ENABLED"].lower() in {"1", "true", "yes", "on"}
            for attr, env in (("ingest_dir", "PANELFORGE_CWA_INGEST_DIR"),
                              ("handoff_dir", "PANELFORGE_CWA_HANDOFF_DIR"),
                              ("calibre_config_dir", "PANELFORGE_CWA_CALIBRE_CONFIG_DIR")):
                if os.environ.get(env):
                    setattr(settings.cwa, attr, Path(os.environ[env]))
            if os.environ.get("PANELFORGE_CWA_PLUGIN_DIR"):
                settings.cwa.plugin_dir_in_cwa = os.environ["PANELFORGE_CWA_PLUGIN_DIR"]
            settings.validate()
            return settings
        settings = cls(config_dir=config_dir, libraries=[_default_library()])
        settings.save()
        return settings


def _default_library() -> LibraryConfig:
    return LibraryConfig(
        id="manga",
        path=Path(_env("PANELFORGE_INPUT_MANGA", "/input/manga")),
        default_direction="rtl",
        automation="manual",
    )
