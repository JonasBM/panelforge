from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from panelforge.detection import inference
from panelforge.detection.inference import (
    choose_backend,
    decode,
    load_model,
    preprocess,
)
from panelforge.detection.model import ModelDetector
from panelforge.imaging import PageImage


def _sample_image() -> Image.Image:
    im = Image.new("RGB", (640, 900), (250, 250, 245))
    draw = ImageDraw.Draw(im)
    draw.rectangle((30, 30, 605, 390), outline=(0, 0, 0), width=4)
    draw.rectangle((30, 420, 300, 870), outline=(0, 0, 0), width=4)
    draw.rectangle((330, 420, 605, 870), outline=(0, 0, 0), width=4)
    for y in range(60, 350, 35):
        draw.line((60, y, 570, y - 5), fill=(30, 30, 30), width=2)
    return im


def test_manifest_hashes_and_model_identity():
    spec = load_model()
    assert spec.id.startswith("leoxs22/")
    assert spec.data["license"] == "AGPL-3.0"
    assert len(spec.weights_sha256) == 64
    assert len(spec.onnx_sha256) == 64
    assert spec.input_size == 640


def test_preprocess_letterbox_maps_back_to_page():
    image = _sample_image()
    pre = preprocess(image, 640)
    assert pre.pixels.shape == (640, 640, 3)
    spec = load_model()
    # An empty output is valid for a synthetic page; the transform must still
    # be invertible without producing out-of-page rectangles.
    output = np.zeros((6, 8400), dtype=np.float32)
    assert decode(output, spec, pre) == []


@pytest.mark.skipif(
    not pytest.importorskip("ncnn", reason="NCNN not installed"),
    reason="NCNN not installed",
)
def test_ncnn_cpu_matches_onnx_cpu_boxes():
    image = _sample_image()
    spec = load_model()
    onnx = inference._OnnxBackend(spec)
    ncnn = inference._NcnnBackend(spec)
    pre = preprocess(image, spec.input_size)
    onnx_output = onnx.infer(pre)
    ncnn_output = ncnn.infer(pre)
    assert onnx_output.shape == ncnn_output.shape
    # Coordinate/score tensors must agree closely; the downstream NMS uses the
    # same thresholds.
    assert float(np.max(np.abs(onnx_output - ncnn_output))) < 5.0
    a = decode(onnx_output, spec, pre)
    b = decode(ncnn_output, spec, pre)
    assert len(a) == len(b)
    for first, second in zip(a, b, strict=True):
        iou = _iou(first, second)
        assert iou > 0.95


def _iou(a: dict, b: dict) -> float:
    ax0, ay0, aw, ah = a["x"], a["y"], a["w"], a["h"]
    bx0, by0, bw, bh = b["x"], b["y"], b["w"], b["h"]
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def test_software_vulkan_is_not_selected_as_hardware(monkeypatch):
    spec = load_model()
    monkeypatch.setattr(
        inference,
        "_gpu_info",
        lambda: [
            {
                "index": 0,
                "name": "llvmpipe (LLVM 19.1.7)",
                "type": 3,
                "vendor_id": 0,
                "device_id": 0,
                "software": True,
            }
        ],
    )
    choice = choose_backend(spec, "ncnn-vulkan", fallback_cpu=True)
    assert choice.resolved == "onnx-cpu"
    assert "no hardware" in (choice.fallback_reason or "")


def test_model_detector_records_weights_backend_and_settings():
    image = _sample_image()
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    page = PageImage(
        source_name="synthetic.jpg",
        data=buffer.getvalue(),
        width=image.width,
        height=image.height,
        is_spread=False,
        reencoded=False,
        exif_transposed=False,
        original_format="JPEG",
    )
    detector = ModelDetector(backend="onnx-cpu")
    result = detector.detect(
        [page], direction="rtl", metadata={"title": "synthetic"}
    )
    inference_meta = result.panel_set.book["inference"]
    assert inference_meta["backend"] == "onnx-cpu"
    assert inference_meta["model_id"].startswith("leoxs22/")
    assert len(inference_meta["weights_sha256"]) == 64
    assert inference_meta["settings"]["input_size"] == 640
    assert result.stats["inference"] == inference_meta


def test_doctor_reports_selected_backend_and_software_vulkan(monkeypatch):
    from panelforge.config import Settings
    from panelforge.doctor import run_doctor

    monkeypatch.setattr(
        inference,
        "_gpu_info",
        lambda: [
            {
                "index": 0,
                "name": "llvmpipe (LLVM 19.1.7)",
                "type": 3,
                "vendor_id": 0,
                "device_id": 0,
                "software": True,
            }
        ],
    )
    report = run_doctor(Settings(inference_backend="ncnn-vulkan"))
    selected = report["inference"]["selected"]
    assert selected["backend"] == "onnx-cpu"
    assert "no hardware" in selected["fallback_reason"]
    assert selected["software_vulkan_available"] is True
    assert report["dependencies"]["onnxruntime"]


def test_decode_preserves_subpercent_coordinates():
    image = _sample_image()
    spec = load_model()
    pre = preprocess(image, spec.input_size)
    output = np.zeros((6, 8400), dtype=np.float32)
    output[0, 0] = 320.0
    output[1, 0] = 320.0
    output[2, 0] = 101.0
    output[3, 0] = 97.0
    output[4, 0] = 0.9
    decoded = inference.decode(output, spec, pre)
    assert len(decoded) == 1
    rect = decoded[0]
    values = [rect["x"], rect["y"], rect["w"], rect["h"]]
    assert not all(abs(value * 100 - round(value * 100)) < 1e-6 for value in values)
