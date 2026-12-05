"""Runtime configuration.

Container paths are defaults, never hardcoded into processing logic. Every
path can be overridden by an environment variable or a CLI flag.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default)).expanduser()


@dataclass
class Settings:
    config_dir: Path = field(default_factory=lambda: _env_path("PANELFORGE_CONFIG", "/config"))
    input_dir: Path = field(default_factory=lambda: _env_path("PANELFORGE_INPUT", "/input"))
    output_dir: Path = field(default_factory=lambda: _env_path("PANELFORGE_OUTPUT", "/panelforge/Books"))
    cache_dir: Path = field(default_factory=lambda: _env_path("PANELFORGE_CACHE", "/cache"))
    tmp_dir: Path = field(default_factory=lambda: _env_path("PANELFORGE_TMP", "/tmp"))
    jobs: int = field(default_factory=lambda: int(os.environ.get("PANELFORGE_JOBS", "1")))
    model_dir: Path = field(default_factory=lambda: _env_path("PANELFORGE_MODEL_DIR", "/models"))
    inference_backend: str = field(default_factory=lambda: os.environ.get("PANELFORGE_INFERENCE_BACKEND", "onnx-cpu"))
    inference_device: int | None = field(default_factory=lambda: int(os.environ["PANELFORGE_INFERENCE_DEVICE"]) if os.environ.get("PANELFORGE_INFERENCE_DEVICE", "").isdigit() else None)
    allow_software_vulkan: bool = field(default_factory=lambda: os.environ.get("PANELFORGE_ALLOW_SOFTWARE_VULKAN", "").lower() in {"1","true","yes"})
    inference_fallback_cpu: bool = field(default_factory=lambda: os.environ.get("PANELFORGE_INFERENCE_FALLBACK_CPU", "1").lower() not in {"0","false","no"})
    log_level: str = field(default_factory=lambda: os.environ.get("PANELFORGE_LOG_LEVEL", "INFO"))

    def writable_paths(self) -> dict[str, Path]:
        return {
            "config": self.config_dir,
            "output": self.output_dir,
            "cache": self.cache_dir,
            "tmp": self.tmp_dir,
        }

    def to_dict(self) -> dict[str, str | int]:
        return {
            "config_dir": str(self.config_dir),
            "input_dir": str(self.input_dir),
            "output_dir": str(self.output_dir),
            "cache_dir": str(self.cache_dir),
            "tmp_dir": str(self.tmp_dir),
            "jobs": self.jobs,
            "model_dir": str(self.model_dir),
            "inference_backend": self.inference_backend,
            "inference_device": self.inference_device,
            "allow_software_vulkan": self.allow_software_vulkan,
            "inference_fallback_cpu": self.inference_fallback_cpu,
            "log_level": self.log_level,
        }
