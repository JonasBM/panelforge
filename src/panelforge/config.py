"""CLI runtime defaults.

These are the standard container paths. The service stores its own settings in
``/config/settings.json``; CLI commands accept explicit path arguments where
they need a different location.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    config_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("PANELFORGE_CONFIG", "/config")).expanduser()
    )
    input_dir: Path = Path("/input")
    output_dir: Path = Path("/panelforge/Books")
    cache_dir: Path = Path("/cache")
    tmp_dir: Path = Path("/tmp")
    jobs: int = 1
    model_dir: Path = Path("/models")
    inference_backend: str = "onnx-cpu"
    inference_device: int | None = None
    allow_software_vulkan: bool = False
    inference_fallback_cpu: bool = True
    log_level: str = "INFO"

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
