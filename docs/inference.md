# Optional model inference (ONNX CPU / NCNN Vulkan)

Date: 2026-12-02. Optional to the accepted CV path; automatic model KFX is not
device-tested.

## 1. Model

| Field | Value |
|---|---|
| Model | `leoxs22/manga-panel-detector-yolo26n` |
| Task | Manga panel + text detection (YOLO26-nano) |
| Parameters | ~2.4 M; 5.3 GFLOPs |
| Input | RGB, 640×640, letterbox, /255 |
| Output | Raw `[1,6,8400]`: cx, cy, w, h, panel score, text score |
| Source revision | `40a2854663d537563cfb95c370288a84c6505b9a` |
| Weights SHA-256 | `73e0fb587ea3afe0d17aa9f0c3b1f5a8001b3ecbc3c77091e0730654b0da9146` |
| License | **AGPL-3.0** (the model card was corrected from an earlier Apache-2.0 listing) |
| Dataset | Manga109-s; published/distributed results must indicate its use |
| Artifacts | `models/panelforge-panel-yolo26n/` — ONNX `7520bd4a…`, NCNN param/bin |

The model is bundled in the image under `/models`; there is **no runtime model
download**. Attribution is in `models/panelforge-panel-yolo26n/NOTICE`.

## 2. Backends

- `onnx-cpu` — **baseline**, ONNX Runtime CPU, one thread by default.
- `ncnn-cpu` — NCNN CPU, for parity/reference.
- `ncnn-vulkan` — NCNN Vulkan; selected GPU is reported.
- `auto` — currently resolves to the ONNX CPU baseline.

Both backends share letterboxing, raw-head decoding, confidence 0.25, NMS IoU
0.5, duplicate/container suppression, full-precision coordinates, reading
order and post-processing. Boxes are no longer quantised to a 1% page grid. Detection settings and model hashes are written to
the detection report and the `book.inference` metadata.

## 3. Accuracy before acceleration

On the four manually annotated feedback pages (27 expected panels):

| Metric | CV black-box reference | ONNX model | Hybrid |
|---|---:|---:|---:|
| Matched | 27/27 | **27/27** | **27/27** |
| Merged / split / missed | 0 / 0 / 0 | **0 / 0 / 0** | **0 / 0 / 0** |
| Mean IoU | 0.946 | **0.842** | **0.848** |

The model matches the expected panel count and order on every feedback page.
On the expanded nine-page local annotation set, standalone YOLO26 scores 44/47
(1 merged, 3 missed, mean IoU 0.885); the hybrid scores 47/47 with no
merged/split/missed panels and mean IoU 0.920. See
[hybrid-detection.md](hybrid-detection.md). The annotation set is small and
partly tuning data, not a general benchmark. The conventional
gutter/refinement detector stays the default (`multipass` in the service)
until a model/hybrid KFX passes the physical test.

## 4. Local engine benchmark

Command (also available as `panelforge inference-benchmark` inside the image):

```bash
panelforge inference-benchmark /input/manga \
  --backends onnx-cpu,ncnn-cpu,ncnn-vulkan \
  --direction rtl --output /work/inference-benchmark
```

Local development host, 5 chapters / 98 pages, one thread per backend. The GPU
here is an NVIDIA RTX 2070 SUPER, **not** the target AMD Radeon 610M; these
numbers validate the backend/parity plumbing, not AMD performance.

| Backend | Panels | ms/page |
|---|---:|---:|
| ONNX CPU (baseline) | 579 | 154.1 |
| NCNN CPU | 579 | 156.4 |
| NCNN Vulkan (pre-full-precision build) | 570 | 88.7 |

Peak process RSS: 335.1 MiB for the ONNX CPU run (373.4 MiB for the joint
ONNX/NCNN CPU benchmark). The Vulkan row is retained from the earlier local
NVIDIA measurement; it was taken with 2-decimal box quantisation and is **not**
a parity claim for the full-precision build. Actual AMD Radeon 610M numbers
remain pending.

Parity vs ONNX:

- **NCNN CPU (full precision):** exact counts and order on all 98 pages; mean
  IoU 1.000, max coordinate delta 2×10⁻⁶.
- **NCNN Vulkan:** the earlier quantised-build result was exact counts/order
  with mean IoU 0.991–0.996 and max delta 0.01. Re-run this parity check on the
  target AMD host before treating Vulkan and ONNX as interchangeable.

NCNN-vulkan falls back to ONNX CPU when no hardware Vulkan device is present
and `--allow-software-vulkan` is not set. In a container with only Mesa
Lavapipe, doctor reports the device as **software** and the fallback reason;
Lavapipe is never reported as hardware acceleration. Setting
`--allow-software-vulkan` permits it explicitly.

## 5. GPU access

The image installs Vulkan userspace (`libvulkan1`, `mesa-vulkan-drivers`,
including AMD RADV and Lavapipe). It does **not** need privileged mode, ROCm,
`/dev/kfd`, or host software installation.

Optional render-device mapping (local Docker):

```bash
docker run --device=/dev/dri/renderD128 \
  --group-add "$(stat -c '%g' /dev/dri/renderD128)" \
  ... panelforge:VERSION
```

After the container starts, choose the model/hybrid detector and NCNN Vulkan
backend in **Settings → Detection and inference**. On Unraid, add the device and
group through the **WebUI** container settings; do not use host Docker commands.
Until the render node is accessible to PUID/PGID, the container reports no
hardware Vulkan and stays on CPU. The default template leaves this mapping
absent and inference on `onnx-cpu`.

`doctor --json` / the System page report:

- ONNX Runtime and NCNN versions and providers;
- Vulkan devices, names, vendor/device IDs and software/hardware class;
- selected backend, selected GPU, fallback reason;
- render-node presence/accessibility;
- model id, revision, license and artifact hashes.

## 6. Fallback policy

- Vulkan requested with no hardware device: ONNX CPU (or NCNN CPU if ONNX is
  unavailable).
- Vulkan initialization failure: ONNX CPU.
- Only software Vulkan available: ONNX CPU unless the software-Vulkan setting is
  enabled in Settings (or `--allow-software-vulkan` is passed on the CLI).
- `--no-inference-fallback` disables the CPU fallback and fails instead.
- Detector default is `multipass`; `model` and `hybrid` are opt-in.

## 7. Boundaries

- Actual AMD Radeon 610M benchmark on Unraid is pending; use the CLI benchmark
  in the container after mapping the render device.
- The model and hybrid paths have not been device-tested for Guided View. The
  CV path's Kindle acceptance status is separate.
- Hybrid detection and content-aware viewports are described in
  [hybrid-detection.md](hybrid-detection.md) and decision 0010.
- The conservative multipass audit candidate is described in
  [multipass-detection.md](multipass-detection.md) and decision 0011.
- The model input is fixed at 640×640; higher native resolutions are rejected.
  Localized crops are benchmarked but not merged blindly into the panel set.
- The model card/licence was verified from the Hugging Face model metadata;
  do not redistribute the weights under terms other than those.
- Heavier inference (e.g. the Manjaro VM RTX 2070 SUPER) is not integrated;
  a future worker could use the same model contract.
