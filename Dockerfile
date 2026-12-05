# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS builder

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN pip install --no-cache-dir uv==0.9.7

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN uv venv /opt/venv --python 3.12 \
 && uv pip install --python /opt/venv/bin/python .

FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="PanelForge" \
      org.opencontainers.image.description="Comic panels to native Kindle KFX Guided View" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/JonasBM/panelforge"

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TMPDIR=/work/tmp \
    HOME=/tmp \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    PUID=99 \
    PGID=100 \
    UMASK=002 \
    PANELFORGE_CONFIG=/config \
    PANELFORGE_OUTPUT=/panelforge/Books \
    PANELFORGE_METADATA=/panelforge/Metadata \
    PANELFORGE_CWA_EXCHANGE_DIR=/exchange \
    PANELFORGE_WORK=/work \
    PANELFORGE_INPUT_MANGA=/input/manga \
    PANELFORGE_PORT=8080 \
    PANELFORGE_MODEL_DIR=/models \
    PANELFORGE_DETECTOR=multipass \
    PANELFORGE_REVIEW_POLICY=require \
    PANELFORGE_INFERENCE_BACKEND=onnx-cpu

RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata libvulkan1 mesa-vulkan-drivers \
 && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
COPY models /models
COPY LICENSE /usr/share/doc/panelforge/LICENSE
COPY NOTICE /usr/share/doc/panelforge/NOTICE
COPY third_party/calibre_kfx_output/COPYING /usr/share/doc/panelforge/COPYING.kfxlib
COPY third_party/calibre_kfx_output/README.md /usr/share/doc/panelforge/README.kfxlib
COPY third_party/kumiko/README.md /usr/share/doc/panelforge/README.kumiko
COPY models/panelforge-panel-yolo26n/NOTICE /usr/share/doc/panelforge/NOTICE.panel-model
COPY src/panelforge/_vendor/kumiko/LICENSE /usr/share/doc/panelforge/COPYING.kumiko
COPY docker/entrypoint.py /usr/local/bin/panelforge-entrypoint
RUN chmod 0755 /usr/local/bin/panelforge-entrypoint

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PANELFORGE_PORT','8080')+'/health', timeout=4)"

# The entrypoint drops root privileges to PUID/PGID. When the container is
# started with --user, it detects a non-root UID and does not attempt to drop.
ENTRYPOINT ["/usr/local/bin/panelforge-entrypoint"]
CMD ["panelforge", "serve"]
