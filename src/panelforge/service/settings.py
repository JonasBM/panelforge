"""Persistent service configuration.

Docker configuration owns deployment infrastructure (mounts, port, identity,
timezone, limits). Application behaviour is stored in ``settings.json`` and
edited through the WebUI; legacy environment variables only seed a missing
file. Runtime secrets are never persisted.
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
DEFAULT_CONFIG_DIR = "/config"
DEFAULT_OUTPUT_DIR = "/panelforge/Books"
DEFAULT_METADATA_DIR = "/panelforge/Metadata"
DEFAULT_WORK_DIR = "/work"
DEFAULT_MODEL_DIR = "/models"
DEFAULT_INPUT_DIR = "/input/manga"
DEFAULT_EXCHANGE_DIR = "/exchange"
DEFAULT_DETECTOR = "multipass"
DEFAULT_REVIEW_POLICY = "require"
DEFAULT_FRAMING = "adaptive"
DEFAULT_INFERENCE_BACKEND = "onnx-cpu"
DEFAULT_SESSION_HOURS = 12
DEFAULT_HOST = "0.0.0.0"
DEFAULT_LOG_LEVEL = "INFO"


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _path(value: str) -> Path:
    return Path(value).expanduser()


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
    """Optional PanelForge -> Calibre-Web-Automated exchange."""

    enabled: bool = False
    exchange_dir: Path = field(default_factory=lambda: _path(DEFAULT_EXCHANGE_DIR))
    retry_minutes: int = 15
    max_attempts: int = 4
    readiness_max_age_hours: int = 24

    def validate(self) -> None:
        if self.retry_minutes < 1 or self.retry_minutes > 24 * 60:
            raise InputError("CWA retry interval must be between 1 and 1440 minutes")
        if self.max_attempts < 1 or self.max_attempts > 50:
            raise InputError("CWA max attempts must be between 1 and 50")
        if self.readiness_max_age_hours < 1 or self.readiness_max_age_hours > 24 * 30:
            raise InputError("CWA readiness max age must be between 1 and 720 hours")
        if self.enabled and not str(self.exchange_dir).startswith("/"):
            raise InputError("CWA exchange directory must be an absolute container path")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "exchange_dir": str(self.exchange_dir),
            "retry_minutes": self.retry_minutes,
            "max_attempts": self.max_attempts,
            "readiness_max_age_hours": self.readiness_max_age_hours,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CwaConfig:
        data = data or {}
        # RC6 had a CWA config/plugin installer and separate handoff mapping.
        # Those settings are intentionally not carried forward: the new adapter
        # is administrator-owned and the only shared mount is /exchange.
        legacy = "handoff_dir" in data or "calibre_config_dir" in data or "plugin_dir_in_cwa" in data
        return cls(
            enabled=False if legacy else bool(data.get("enabled", False)),
            exchange_dir=Path(data.get("exchange_dir") or DEFAULT_EXCHANGE_DIR),
            retry_minutes=int(data.get("retry_minutes", 15)),
            max_attempts=int(data.get("max_attempts", 4)),
            readiness_max_age_hours=int(data.get("readiness_max_age_hours", 24)),
        )


@dataclass
class ServiceSettings:
    config_dir: Path = field(default_factory=lambda: _path(DEFAULT_CONFIG_DIR))
    output_dir: Path = field(default_factory=lambda: _path(DEFAULT_OUTPUT_DIR))
    metadata_dir: Path = field(default_factory=lambda: _path(DEFAULT_METADATA_DIR))
    work_dir: Path = field(default_factory=lambda: _path(DEFAULT_WORK_DIR))
    model_dir: Path = field(default_factory=lambda: _path(DEFAULT_MODEL_DIR))
    detector: str = DEFAULT_DETECTOR
    inference_backend: str = DEFAULT_INFERENCE_BACKEND
    inference_device: int | None = None
    allow_software_vulkan: bool = False
    inference_fallback_cpu: bool = True
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    scan_interval_seconds: int = DEFAULT_SCAN_INTERVAL
    stability_seconds: float = 2.0
    min_file_age_seconds: int = 60
    max_attempts: int = 3
    work_retention_hours: int = 48
    preview_max_width: int = 900
    automation_enabled: bool = False
    review_policy: str = DEFAULT_REVIEW_POLICY
    framing: str = DEFAULT_FRAMING
    session_hours: int = DEFAULT_SESSION_HOURS
    secure_cookies: bool = False
    worker_paused: bool = False
    # Legacy token authentication is deployment-injected and never persisted.
    auth_token: str = ""
    profile: str = "default"
    log_level: str = DEFAULT_LOG_LEVEL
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
            config_dir=Path(data.get("config_dir", DEFAULT_CONFIG_DIR)),
            output_dir=Path(data.get("output_dir", DEFAULT_OUTPUT_DIR)),
            metadata_dir=Path(data.get("metadata_dir", DEFAULT_METADATA_DIR)),
            work_dir=Path(data.get("work_dir", DEFAULT_WORK_DIR)),
            model_dir=Path(data.get("model_dir", DEFAULT_MODEL_DIR)),
            detector=str(data.get("detector", DEFAULT_DETECTOR)),
            inference_backend=str(data.get("inference_backend", DEFAULT_INFERENCE_BACKEND)),
            inference_device=(int(data["inference_device"]) if data.get("inference_device") is not None else None),
            allow_software_vulkan=bool(data.get("allow_software_vulkan", False)),
            inference_fallback_cpu=bool(data.get("inference_fallback_cpu", True)),
            host=str(data.get("host", DEFAULT_HOST)),
            port=int(data.get("port", DEFAULT_PORT)),
            scan_interval_seconds=int(data.get("scan_interval_seconds", DEFAULT_SCAN_INTERVAL)),
            stability_seconds=float(data.get("stability_seconds", 2.0)),
            min_file_age_seconds=int(data.get("min_file_age_seconds", 60)),
            max_attempts=int(data.get("max_attempts", 3)),
            work_retention_hours=int(data.get("work_retention_hours", 48)),
            preview_max_width=int(data.get("preview_max_width", 900)),
            automation_enabled=bool(data.get("automation_enabled", False)),
            review_policy=str(data.get("review_policy", DEFAULT_REVIEW_POLICY)),
            framing=str(data.get("framing", DEFAULT_FRAMING)),
            session_hours=int(data.get("session_hours", DEFAULT_SESSION_HOURS)),
            secure_cookies=bool(data.get("secure_cookies", False)),
            worker_paused=bool(data.get("worker_paused", False)),
            # Secrets are runtime-injected, never loaded from settings.json.
            auth_token=os.environ.get("PANELFORGE_AUTH_TOKEN", ""),
            profile=str(data.get("profile", "default")),
            log_level=str(data.get("log_level", DEFAULT_LOG_LEVEL)),
            metadata=MetadataConfig.from_dict(data.get("metadata")),
            cwa=CwaConfig.from_dict(data.get("cwa")),
            libraries=libraries,
        )
        settings.validate()
        return settings

    @classmethod
    def load(cls, config_dir: Path | str | None = None) -> ServiceSettings:
        config_dir = Path(config_dir or _env("PANELFORGE_CONFIG", DEFAULT_CONFIG_DIR)).expanduser()
        path = config_dir / SETTINGS_FILE
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise InputError(f"cannot read {path}: {exc}") from exc
            settings = cls.from_dict(data)
            # settings.json is authoritative for application behaviour. Only
            # runtime secrets are injected from the environment on every load.
            settings.auth_token = os.environ.get("PANELFORGE_AUTH_TOKEN", "")
            settings.metadata.mangarr_api_key = os.environ.get(
                "PANELFORGE_MANGARR_API_KEY", ""
            )

            # RC6 installations used separate /output and /metadata mounts.
            # When those container paths are no longer mounted but the new
            # consolidated parent exists, switch the persisted paths without
            # moving any files. If the old paths still exist, keep them.
            if (str(settings.output_dir) == "/output"
                    and not Path("/output").exists()
                    and Path("/panelforge/Books").is_dir()):
                settings.output_dir = Path("/panelforge/Books")
            if (str(settings.metadata_dir) == "/metadata"
                    and not Path("/metadata").exists()
                    and Path("/panelforge/Metadata").is_dir()):
                settings.metadata_dir = Path("/panelforge/Metadata")
            settings.validate()
            return settings
        settings = cls(config_dir=config_dir, libraries=[_default_library()])
        _apply_environment_seed(settings)
        settings.auth_token = os.environ.get("PANELFORGE_AUTH_TOKEN", "")
        settings.metadata.mangarr_api_key = os.environ.get(
            "PANELFORGE_MANGARR_API_KEY", ""
        )
        settings.validate()
        settings.save()
        return settings


def _apply_environment_seed(settings: ServiceSettings) -> None:
    """Seed a brand-new installation from legacy environment variables.

    Environment compatibility is intentionally limited to the first start,
    before settings.json exists. Once saved, the WebUI/settings file is the sole
    source of application behaviour; a later environment change cannot override
    it. Runtime secrets are handled separately by ``load``/``from_dict``.
    """
    if os.environ.get("PANELFORGE_OUTPUT"):
        settings.output_dir = _path(os.environ["PANELFORGE_OUTPUT"])
    if os.environ.get("PANELFORGE_METADATA"):
        settings.metadata_dir = _path(os.environ["PANELFORGE_METADATA"])
    if os.environ.get("PANELFORGE_WORK"):
        settings.work_dir = _path(os.environ["PANELFORGE_WORK"])
    if os.environ.get("PANELFORGE_MODEL_DIR"):
        settings.model_dir = _path(os.environ["PANELFORGE_MODEL_DIR"])
    if os.environ.get("PANELFORGE_DETECTOR"):
        settings.detector = os.environ["PANELFORGE_DETECTOR"]
    if os.environ.get("PANELFORGE_INFERENCE_BACKEND"):
        settings.inference_backend = os.environ["PANELFORGE_INFERENCE_BACKEND"]
    if os.environ.get("PANELFORGE_INFERENCE_DEVICE", "").isdigit():
        settings.inference_device = int(os.environ["PANELFORGE_INFERENCE_DEVICE"])
    if "PANELFORGE_ALLOW_SOFTWARE_VULKAN" in os.environ:
        settings.allow_software_vulkan = _env_flag("PANELFORGE_ALLOW_SOFTWARE_VULKAN")
    if "PANELFORGE_INFERENCE_FALLBACK_CPU" in os.environ:
        settings.inference_fallback_cpu = _env_flag(
            "PANELFORGE_INFERENCE_FALLBACK_CPU", True
        )
    if os.environ.get("PANELFORGE_REVIEW_POLICY"):
        settings.review_policy = os.environ["PANELFORGE_REVIEW_POLICY"]
    if os.environ.get("PANELFORGE_FRAMING"):
        settings.framing = os.environ["PANELFORGE_FRAMING"]
    if os.environ.get("PANELFORGE_SESSION_HOURS"):
        try:
            settings.session_hours = int(os.environ["PANELFORGE_SESSION_HOURS"])
        except ValueError:
            pass
    if "PANELFORGE_SECURE_COOKIES" in os.environ:
        settings.secure_cookies = _env_flag("PANELFORGE_SECURE_COOKIES")
    if os.environ.get("PANELFORGE_LOG_LEVEL"):
        settings.log_level = os.environ["PANELFORGE_LOG_LEVEL"]
    if os.environ.get("PANELFORGE_HOST"):
        settings.host = os.environ["PANELFORGE_HOST"]
    if os.environ.get("PANELFORGE_PORT", "").isdigit():
        settings.port = int(os.environ["PANELFORGE_PORT"])
    if os.environ.get("PANELFORGE_INPUT_MANGA") and settings.libraries:
        settings.libraries[0].path = _path(os.environ["PANELFORGE_INPUT_MANGA"])
    if "PANELFORGE_METADATA_ENRICH" in os.environ:
        settings.metadata.enabled = _env_flag("PANELFORGE_METADATA_ENRICH")
    if os.environ.get("PANELFORGE_MANGARR_URL"):
        settings.metadata.mangarr_url = os.environ["PANELFORGE_MANGARR_URL"]
    if "PANELFORGE_CWA_ENABLED" in os.environ:
        settings.cwa.enabled = _env_flag("PANELFORGE_CWA_ENABLED")
    if os.environ.get("PANELFORGE_CWA_EXCHANGE_DIR"):
        settings.cwa.exchange_dir = _path(os.environ["PANELFORGE_CWA_EXCHANGE_DIR"])


def _default_library() -> LibraryConfig:
    return LibraryConfig(
        id="manga",
        path=_path(DEFAULT_INPUT_DIR),
        default_direction="rtl",
        automation="manual",
    )
