# 0009 — Optional ONNX/NCNN model inference

- Status: implemented and locally benchmarked; AMD iGPU and device acceptance pending
- Date: 2026-12-02

## Context

The Unraid host exposes an AMD Radeon 610M (Granite Ridge, `1002:13c0`) through
`/dev/dri/renderD128`, amdgpu and Mesa RADV. A specialist comic panel model
can improve accuracy beyond the conventional CV hybrid, but hardware
acceleration must not change detections or hide the software-rendering case.

## Decision

- Keep the conventional CV hybrid (`--detector kumiko`) as the default.
- Optional `--detector model` uses a pinned, licensed specialist model.
- ONNX Runtime CPU is the accuracy and parity baseline.
- NCNN CPU and NCNN Vulkan are equivalent runtimes sharing preprocessing,
  decoding, NMS, duplicate suppression and coordinate mapping.
- Model weights are bundled in the image under `/models`; no runtime download.
- Vulkan uses optional `/dev/dri/renderD128`; never privileged, ROCm or
  `/dev/kfd`, and no host driver installation.
- Lavapipe/SwiftShader is classified as software; it is used only when
  explicitly allowed, otherwise the backend falls back to CPU.
- Doctor and the System page report the selected backend, GPU, fallback reason,
  render node and model identity.
- Model id, revision, hashes, backend, device and inference settings are
  recorded in detection metadata.

## Evidence

Local benchmark (NVIDIA RTX 2070 SUPER, not the target AMD GPU), 98 pages:
ONNX CPU 92.4 ms/page, NCNN CPU 95.9 ms/page, NCNN Vulkan 88.7 ms/page.
NCNN CPU parity is exact; Vulkan has exact counts/order and mean IoU
0.991–0.996 with max coordinate delta 0.01 page. Annotated-page accuracy:
27/27 matched, 0 merged/split/missed, mean IoU 0.842 vs 0.946 for CV.

## Consequences

- The model path adds optional runtime dependencies to the image; the CV
  default still works if a model file or GPU is absent.
- Actual AMD Radeon 610M numbers and any physical-Kindle model output must be
  measured separately; local NVIDIA and Lavapipe results are not substitutes.
- Model licence/data attribution must remain in the image and documentation.
