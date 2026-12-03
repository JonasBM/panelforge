"""Optional ONNX / NCNN inference backend for panel models.

The conventional CV detector remains the default. This module provides an
explicit model path with two equivalent runtimes:

* ONNX Runtime CPU — the accuracy and parity baseline.
* NCNN CPU / Vulkan — the optional accelerated runtime.

Both backends use the same letterbox preprocessing, model head, confidence
threshold, NMS and coordinate mapping, so a backend change must not change the
detected panels. Model weights are never downloaded at runtime; a local model
directory with a pinned manifest is required.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..errors import InputError

MODEL_SCHEMA = "panelforge.inference-model"
DEFAULT_MODEL_SUBDIR = "panelforge-panel-yolo26n"
DEFAULT_BACKEND = "onnx-cpu"
BACKENDS = {"onnx-cpu", "ncnn-cpu", "ncnn-vulkan"}
SOFTWARE_DRIVER_HINTS = ("llvmpipe", "lavapipe", "swiftshader", "software rasterizer")


@dataclass
class ModelSpec:
    root: Path
    data: dict[str, Any]

    @property
    def id(self) -> str:
        return str(self.data.get("id", "unknown"))

    @property
    def version(self) -> str:
        return str(self.data.get("source_revision", self.data.get("version", "unknown")))

    @property
    def input_size(self) -> int:
        return int(self.data.get("input", {}).get("size", 640))

    @property
    def confidence(self) -> float:
        return float(self.data.get("defaults", {}).get("confidence", 0.25))

    @property
    def iou(self) -> float:
        return float(self.data.get("defaults", {}).get("iou", 0.5))

    @property
    def panel_class(self) -> int:
        return int(self.data.get("defaults", {}).get("panel_class", 0))

    @property
    def onnx_path(self) -> Path:
        return self.root / self.data["files"]["onnx"]["path"]

    @property
    def ncnn_param(self) -> Path:
        return self.root / self.data["files"]["ncnn_param"]["path"]

    @property
    def ncnn_bin(self) -> Path:
        return self.root / self.data["files"]["ncnn_bin"]["path"]

    @property
    def weights_sha256(self) -> str:
        return str(self.data.get("source_weights_sha256", ""))

    @property
    def onnx_sha256(self) -> str:
        return str(self.data["files"]["onnx"]["sha256"])

    @property
    def ncnn_sha256(self) -> str:
        files = self.data["files"]
        h = hashlib.sha256()
        for key in ("ncnn_param", "ncnn_bin"):
            h.update(bytes.fromhex(files[key]["sha256"]))
        return h.hexdigest()

    def metadata(self, *, backend: str, device: dict[str, Any] | None,
                 settings: dict[str, Any]) -> dict[str, Any]:
        return {
            "model_id": self.id,
            "model_version": self.version,
            "model_license": self.data.get("license"),
            "weights_sha256": self.weights_sha256,
            "onnx_sha256": self.onnx_sha256,
            "ncnn_sha256": self.ncnn_sha256,
            "backend": backend,
            "device": device,
            "settings": settings,
        }


def default_model_dir() -> Path:
    return Path(os.environ.get("PANELFORGE_MODEL_DIR", "/models")).expanduser()


def resolve_model_dir(path: Path | str | None = None) -> Path:
    root = Path(path).expanduser() if path else default_model_dir()
    candidates = [root, root / DEFAULT_MODEL_SUBDIR]
    for candidate in candidates:
        if (candidate / "manifest.json").is_file():
            return candidate
    # Development fallback next to the source tree, never a host path.
    repo = Path(__file__).resolve().parents[3] / "models" / DEFAULT_MODEL_SUBDIR
    if (repo / "manifest.json").is_file():
        return repo
    raise InputError(
        f"no inference model manifest found under {root} or {repo}; "
        "set --model-dir/PANELFORGE_MODEL_DIR to a directory containing manifest.json"
    )


def load_model(path: Path | str | None = None, *, verify: bool = True) -> ModelSpec:
    root = resolve_model_dir(path)
    data = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if data.get("schema") != MODEL_SCHEMA:
        raise InputError(f"unsupported model manifest schema in {root}")
    files = data.get("files") or {}
    for entry in files.values():
        file_path = root / entry.get("path", "")
        if not file_path.is_file():
            raise InputError(f"model file missing: {file_path}")
        if verify and entry.get("sha256"):
            digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
            if digest != entry["sha256"]:
                raise InputError(
                    f"model file checksum mismatch for {file_path}: "
                    f"expected {entry['sha256']}, got {digest}"
                )
    return ModelSpec(root=root, data=data)


@dataclass
class Preprocessed:
    pixels: np.ndarray  # uint8 HWC RGB, letterboxed
    scale: float
    pad_x: int
    pad_y: int
    original_size: tuple[int, int]


def preprocess(image: Image.Image, size: int, fill: int = 114) -> Preprocessed:
    image = image.convert("RGB")
    width, height = image.size
    scale = min(size / width, size / height)
    resized_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    resized = image.resize(resized_size, Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (size, size), (fill, fill, fill))
    pad_x = (size - resized_size[0]) // 2
    pad_y = (size - resized_size[1]) // 2
    canvas.paste(resized, (pad_x, pad_y))
    return Preprocessed(
        pixels=np.asarray(canvas, dtype=np.uint8),
        scale=scale,
        pad_x=pad_x,
        pad_y=pad_y,
        original_size=(width, height),
    )


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    if len(boxes) == 0:
        return []
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        index = int(order[0])
        keep.append(index)
        if order.size == 1:
            break
        rest = order[1:]
        xx0 = np.maximum(boxes[index, 0], boxes[rest, 0])
        yy0 = np.maximum(boxes[index, 1], boxes[rest, 1])
        xx1 = np.minimum(boxes[index, 2], boxes[rest, 2])
        yy1 = np.minimum(boxes[index, 3], boxes[rest, 3])
        inter = np.maximum(0.0, xx1 - xx0) * np.maximum(0.0, yy1 - yy0)
        area_i = (boxes[index, 2] - boxes[index, 0]) * (boxes[index, 3] - boxes[index, 1])
        area_r = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        iou = inter / np.maximum(area_i + area_r - inter, 1e-9)
        order = rest[iou <= iou_threshold]
    return keep


def _normalise(boxes: np.ndarray, preprocessed: Preprocessed) -> np.ndarray:
    width, height = preprocessed.original_size
    boxes = (boxes - np.array([preprocessed.pad_x, preprocessed.pad_y] * 2)) / max(
        preprocessed.scale, 1e-9
    )
    boxes[:, 0::2] = np.clip(boxes[:, 0::2], 0, width)
    boxes[:, 1::2] = np.clip(boxes[:, 1::2], 0, height)
    return boxes


def _to_xyxy(boxes_xywh: np.ndarray) -> np.ndarray:
    return np.stack(
        [
            boxes_xywh[:, 0] - boxes_xywh[:, 2] / 2,
            boxes_xywh[:, 1] - boxes_xywh[:, 3] / 2,
            boxes_xywh[:, 0] + boxes_xywh[:, 2] / 2,
            boxes_xywh[:, 1] + boxes_xywh[:, 3] / 2,
        ],
        axis=1,
    )


def _dedupe_containers(
    boxes: np.ndarray, scores: np.ndarray
) -> tuple[list[int], list[int]]:
    order = np.argsort(-((boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])))
    kept: list[int] = []
    suppressed: list[int] = []
    for index in order:
        box = boxes[index]
        area = (box[2] - box[0]) * (box[3] - box[1])
        duplicate = False
        for other_index in kept:
            other = boxes[other_index]
            other_area = (other[2] - other[0]) * (other[3] - other[1])
            inter = max(0.0, min(box[2], other[2]) - max(box[0], other[0])) * max(
                0.0, min(box[3], other[3]) - max(box[1], other[1])
            )
            if other_area > 0 and area < 0.75 * other_area and inter / area > 0.90:
                duplicate = True
                break
        (suppressed if duplicate else kept).append(int(index))
    kept.sort()
    suppressed.sort()
    return kept, suppressed


def _records(boxes: np.ndarray, scores: np.ndarray, preprocessed: Preprocessed,
             limit: int | None = None) -> list[dict[str, Any]]:
    boxes = _normalise(boxes, preprocessed)
    records = [
        {
            "x": float(box[0]) / preprocessed.original_size[0],
            "y": float(box[1]) / preprocessed.original_size[1],
            "w": float(box[2] - box[0]) / preprocessed.original_size[0],
            "h": float(box[3] - box[1]) / preprocessed.original_size[1],
            "confidence": float(score),
        }
        for box, score in zip(boxes, scores, strict=True)
        if box[2] > box[0] and box[3] > box[1]
    ]
    records.sort(key=lambda item: -item["confidence"])
    return records[:limit] if limit else records


def decode_proposals(
    output: np.ndarray,
    spec: ModelSpec,
    preprocessed: Preprocessed,
    *,
    confidence: float | None = None,
    iou: float | None = None,
    text_confidence: float = 0.15,
    proposal_confidence: float = 0.05,
) -> dict[str, Any]:
    """Decode panels and text, retaining proposals and NMS/dedupe diagnostics."""
    confidence = spec.confidence if confidence is None else confidence
    iou = spec.iou if iou is None else iou
    array = np.asarray(output, dtype=np.float32)
    if array.ndim == 3:
        array = array[0]
    if array.ndim != 2:
        raise InputError(f"unexpected model output shape {array.shape}")
    if array.shape[0] > array.shape[1]:
        array = array.T
    boxes_xywh = array[:4].T
    scores = array[4:].T
    if scores.shape[1] <= spec.panel_class:
        raise InputError("model has no panel class in its output")
    panel_scores = scores[:, spec.panel_class]

    raw_mask = panel_scores >= proposal_confidence
    raw_boxes = _to_xyxy(boxes_xywh[raw_mask])
    raw_scores = panel_scores[raw_mask]

    mask = panel_scores >= confidence
    boxes = _to_xyxy(boxes_xywh[mask])
    panel_scores = panel_scores[mask]
    nms_keep = _nms(boxes, panel_scores, iou)
    nms_suppressed = [i for i in range(len(boxes)) if i not in set(nms_keep)]
    nms_boxes = boxes[nms_keep]
    nms_scores = panel_scores[nms_keep]
    kept, deduped = _dedupe_containers(nms_boxes, nms_scores)
    final_boxes = nms_boxes[kept]
    final_scores = nms_scores[kept]

    text_records: list[dict[str, Any]] = []
    text_class = None
    classes = spec.data.get("classes") or []
    if "text" in classes:
        text_class = classes.index("text")
    if text_class is not None and text_class < scores.shape[1]:
        text_scores = scores[:, text_class]
        text_mask = text_scores >= text_confidence
        text_boxes = _to_xyxy(boxes_xywh[text_mask])
        text_scores = text_scores[text_mask]
        text_keep = _nms(text_boxes, text_scores, iou)
        text_records = _records(text_boxes[text_keep], text_scores[text_keep], preprocessed)

    return {
        "panels": _records(final_boxes, final_scores, preprocessed),
        "text_boxes": text_records,
        "raw_proposals": _records(raw_boxes, raw_scores, preprocessed, limit=300),
        "nms_suppressed": _normalise(
            boxes[nms_suppressed], preprocessed
        ).tolist() if nms_suppressed else [],
        "dedupe_suppressed": _normalise(
            nms_boxes[deduped], preprocessed
        ).tolist() if deduped else [],
        "diagnostics": {
            "proposal_count": len(raw_boxes),
            "above_confidence": len(boxes),
            "nms_kept": len(nms_boxes),
            "nms_suppressed": len(nms_suppressed),
            "dedupe_suppressed": len(deduped),
            "final_panels": len(final_boxes),
            "text_boxes": len(text_records),
            "confidence": confidence,
            "iou": iou,
            "proposal_confidence": proposal_confidence,
            "text_confidence": text_confidence,
        },
    }


def decode(
    output: np.ndarray,
    spec: ModelSpec,
    preprocessed: Preprocessed,
    *,
    confidence: float | None = None,
    iou: float | None = None,
) -> list[dict[str, Any]]:
    """Decode the raw YOLO head into page-normalised panel rectangles."""
    return decode_proposals(
        output, spec, preprocessed, confidence=confidence, iou=iou
    )["panels"]


class _OnnxBackend:
    name = "onnx-cpu"

    def __init__(self, spec: ModelSpec, *, threads: int = 1) -> None:
        try:
            import onnxruntime as ort
        except Exception as exc:  # pragma: no cover - optional dependency
            raise InputError(f"ONNX Runtime is not available: {exc}") from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, threads)
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(spec.onnx_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name
        self.spec = spec

    def infer(self, preprocessed: Preprocessed) -> np.ndarray:
        array = preprocessed.pixels.transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        return np.asarray(self.session.run(None, {self.input_name: array})[0][0])


class _NcnnBackend:
    name = "ncnn-cpu"

    def __init__(
        self,
        spec: ModelSpec,
        *,
        use_vulkan: bool = False,
        device_index: int = 0,
        threads: int = 1,
    ) -> None:
        try:
            import ncnn
        except Exception as exc:  # pragma: no cover - optional dependency
            raise InputError(f"NCNN is not available: {exc}") from exc
        self.ncnn = ncnn
        self.spec = spec
        self.net = ncnn.Net()
        self.net.opt.use_vulkan_compute = bool(use_vulkan)
        self.net.opt.num_threads = max(1, threads)
        if use_vulkan:
            self.net.set_vulkan_device(int(device_index))
        self.net.load_param(str(spec.ncnn_param))
        self.net.load_model(str(spec.ncnn_bin))
        self.input_name = self.net.input_names()[0]
        self.output_name = self.net.output_names()[0]
        self.name = "ncnn-vulkan" if use_vulkan else "ncnn-cpu"

    def infer(self, preprocessed: Preprocessed) -> np.ndarray:
        pixels = preprocessed.pixels
        mat = self.ncnn.Mat.from_pixels(
            pixels, self.ncnn.Mat.PixelType.PIXEL_RGB, pixels.shape[1], pixels.shape[0]
        )
        mat.substract_mean_normalize([0, 0, 0], [1 / 255, 1 / 255, 1 / 255])
        with self.net.create_extractor() as extractor:
            extractor.input(self.input_name, mat)
            return np.asarray(extractor.extract(self.output_name)[1])


def _gpu_info() -> list[dict[str, Any]]:
    try:
        import ncnn
    except Exception:
        return []
    try:
        count = int(ncnn.get_gpu_count())
    except Exception:
        return []
    devices: list[dict[str, Any]] = []
    for index in range(count):
        try:
            info = ncnn.get_gpu_info(index)

            def value(name: str, info=info) -> Any:
                attribute = getattr(info, name)
                return attribute() if callable(attribute) else attribute

            name = str(value("device_name"))
            driver = name.casefold()
            software = any(hint in driver for hint in SOFTWARE_DRIVER_HINTS) or int(
                value("type") or 0
            ) == 4
            devices.append(
                {
                    "index": index,
                    "name": name,
                    "type": int(value("type") or 0),
                    "vendor_id": int(value("vendor_id") or 0),
                    "device_id": int(value("device_id") or 0),
                    "software": software,
                }
            )
        except Exception:  # noqa: S112 - one bad device must not hide the rest
            continue
    return devices


def inference_status(
    model_dir: Path | str | None = None,
    *,
    requested_backend: str | None = None,
    allow_software_vulkan: bool | None = None,
    fallback_cpu: bool | None = None,
    device_index: int | None = None,
) -> dict[str, Any]:
    """Non-failing capability report used by doctor and the System page."""
    status: dict[str, Any] = {
        "onnxruntime": None,
        "ncnn": None,
        "vulkan_devices": [],
        "render_node": None,
        "model": None,
    }
    try:
        import onnxruntime as ort

        status["onnxruntime"] = {
            "version": ort.__version__,
            "providers": list(ort.get_available_providers()),
        }
    except Exception as exc:
        status["onnxruntime"] = {"error": str(exc)}
    try:
        import ncnn

        status["ncnn"] = {
            "version": getattr(ncnn, "__version__", None),
            "gpu_count": int(ncnn.get_gpu_count()),
            "vulkan": bool(int(ncnn.get_gpu_count()) > 0),
        }
        status["vulkan_devices"] = _gpu_info()
    except Exception as exc:
        status["ncnn"] = {"error": str(exc)}
    render = Path("/dev/dri/renderD128")
    if render.exists():
        try:
            readable = os.access(render, os.R_OK | os.W_OK)
        except OSError:
            readable = False
        status["render_node"] = {"path": str(render), "accessible": readable}
    try:
        spec = load_model(model_dir, verify=False)
        status["model"] = {
            "id": spec.id,
            "version": spec.version,
            "path": str(spec.root),
            "license": spec.data.get("license"),
            "onnx_sha256": spec.onnx_sha256,
            "ncnn_sha256": spec.ncnn_sha256,
        }
    except Exception as exc:
        status["model"] = {"error": str(exc)}

    requested = requested_backend or os.environ.get(
        "PANELFORGE_INFERENCE_BACKEND", DEFAULT_BACKEND
    )
    allow_software = (
        allow_software_vulkan
        if allow_software_vulkan is not None
        else os.environ.get("PANELFORGE_ALLOW_SOFTWARE_VULKAN", "").lower()
        in {"1", "true", "yes"}
    )
    fallback_cpu = (
        fallback_cpu
        if fallback_cpu is not None
        else os.environ.get("PANELFORGE_INFERENCE_FALLBACK_CPU", "1").lower()
        not in {"0", "false", "no"}
    )
    devices = status.get("vulkan_devices") or []
    hardware = [d for d in devices if not d.get("software")]
    software = [d for d in devices if d.get("software")]
    resolved = "onnx-cpu"
    device = None
    reason = None
    if requested == "ncnn-cpu":
        resolved = "ncnn-cpu"
    elif requested == "ncnn-vulkan":
        if device_index is not None:
            configured = [d for d in devices if d["index"] == device_index]
            if configured:
                hardware = [d for d in configured if not d["software"]]
                software = [d for d in configured if d["software"]]
        if hardware:
            resolved = "ncnn-vulkan"
            device = hardware[0]
        elif software and allow_software:
            resolved = "ncnn-vulkan"
            device = software[0]
            reason = "software Vulkan (Lavapipe/SwiftShader) explicitly allowed"
        else:
            reason = "no hardware Vulkan device; falling back to ONNX CPU"
            if not fallback_cpu:
                resolved = "unavailable"
    status["selected"] = {
        "requested_backend": requested,
        "backend": resolved,
        "device": device,
        "fallback_reason": reason,
        "software_vulkan_allowed": allow_software,
        "software_vulkan_available": bool(software),
    }
    return status


@dataclass
class BackendChoice:
    backend: Any
    requested: str
    resolved: str
    device: dict[str, Any] | None
    fallback_reason: str | None = None
    warnings: list[str] = field(default_factory=list)


def choose_backend(
    spec: ModelSpec,
    requested: str = DEFAULT_BACKEND,
    *,
    device_index: int | None = None,
    allow_software_vulkan: bool = False,
    fallback_cpu: bool = True,
    threads: int = 1,
) -> BackendChoice:
    requested = (requested or DEFAULT_BACKEND).strip().lower()
    if requested not in BACKENDS and requested != "auto":
        raise InputError(f"unknown inference backend {requested!r}")
    if requested == "auto":
        requested = DEFAULT_BACKEND
    warnings: list[str] = []

    def cpu(reason: str | None = None) -> BackendChoice:
        try:
            backend = _OnnxBackend(spec, threads=threads)
            return BackendChoice(backend, requested, "onnx-cpu", None, reason, warnings)
        except Exception as exc:
            if requested == "onnx-cpu":
                raise
            warnings.append(f"ONNX CPU fallback failed: {exc}")
            backend = _NcnnBackend(spec, threads=threads)
            return BackendChoice(backend, requested, "ncnn-cpu", None, reason, warnings)

    if requested in {"onnx-cpu", "ncnn-cpu"}:
        backend = (
            _OnnxBackend(spec, threads=threads)
            if requested == "onnx-cpu"
            else _NcnnBackend(spec, threads=threads)
        )
        return BackendChoice(backend, requested, requested, None)

    devices = _gpu_info()
    hardware = [d for d in devices if not d["software"]]
    software = [d for d in devices if d["software"]]
    candidates = hardware + software if allow_software_vulkan else hardware
    def unavailable(reason: str) -> BackendChoice:
        if fallback_cpu:
            return cpu(reason)
        raise InputError(reason)

    if device_index is not None:
        candidates = [d for d in devices if d["index"] == device_index]
        if not candidates:
            return unavailable(f"Vulkan device {device_index} not found")
        if candidates[0]["software"] and not allow_software_vulkan:
            return unavailable(f"Vulkan device {device_index} is software rendering")
    if not candidates:
        return unavailable("no hardware Vulkan device detected")
    device = candidates[0]
    try:
        backend = _NcnnBackend(
            spec,
            use_vulkan=True,
            device_index=int(device["index"]),
            threads=threads,
        )
        return BackendChoice(backend, requested, "ncnn-vulkan", device)
    except Exception as exc:
        reason = f"Vulkan initialization failed: {exc}"
        if fallback_cpu:
            return cpu(reason)
        raise InputError(reason) from exc
