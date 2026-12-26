# syntax=docker/dockerfile:1.7

# ---------------------------------------------------------------------------
# Stage 1: Builder — install production Python deps via uv & pre-bake ONNX model
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS builder

ARG EMBEDDING_MODEL=intfloat/multilingual-e5-small

COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /usr/local/bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    FASTEMBED_CACHE_DIR=/app/.cache/fastembed \
    EMBEDDING_MODEL=${EMBEDDING_MODEL}

COPY pyproject.toml uv.lock ./

# Production dependencies (+ optional redis client for multi-replica profile), no dev deps
RUN uv sync --frozen --no-dev --extra redis --no-install-project

# Pre-download local ONNX embedding model so container boots offline at $0
RUN <<'EOF'
set -e
mkdir -p /app/.cache/fastembed
/app/.venv/bin/python - <<'PY'
import os
from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource, PoolingType

model_name = os.environ["EMBEDDING_MODEL"]
cache_dir = os.environ["FASTEMBED_CACHE_PATH"]
supported = {str(m.get("model", "")).lower() for m in TextEmbedding.list_supported_models()}

if model_name.lower() == "intfloat/multilingual-e5-small" and model_name.lower() not in supported:
    TextEmbedding.add_custom_model(
        model="intfloat/multilingual-e5-small",
        pooling=PoolingType.MEAN,
        normalization=True,
        sources=ModelSource(hf="Xenova/multilingual-e5-small"),
        dim=384,
        model_file="onnx/model_quantized.onnx",
        description="Multilingual E5 Small (int8 quantized ONNX, 384-dim, VI/EN)",
        license="mit",
        size_in_gb=0.12,
    )

embedder = TextEmbedding(model_name=model_name, cache_dir=cache_dir)
vecs = list(embedder.embed(["warmup"]))
print(f"Pre-baked ONNX model {model_name} (dim={len(vecs[0])}) in {cache_dir}")
PY
EOF

# ---------------------------------------------------------------------------
# Stage 2: Runtime — minimal python:3.12-slim, zero Node.js, non-root user
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

ARG EMBEDDING_MODEL=intfloat/multilingual-e5-small

RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --create-home --home-dir /home/appuser --shell /sbin/nologin appuser && \
    mkdir -p /app /data && \
    chown -R appuser:appuser /app /data

WORKDIR /app

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    DATABASE_PATH=/data/support-agent.db \
    EMBEDDING_PROVIDER=local \
    EMBEDDING_MODEL=${EMBEDDING_MODEL} \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    FASTEMBED_CACHE_DIR=/app/.cache/fastembed

COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv
COPY --from=builder --chown=appuser:appuser /app/.cache/fastembed /app/.cache/fastembed

COPY --chown=appuser:appuser pyproject.toml ./
COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser migrations ./migrations
COPY --chown=appuser:appuser static ./static
COPY --chown=appuser:appuser kb ./kb
COPY --chown=appuser:appuser kb-hot ./kb-hot
COPY --chown=appuser:appuser scripts ./scripts

USER appuser

VOLUME ["/data"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=3)"]

# --no-proxy-headers: only TRUSTED_PROXIES decides whose forwarded-IP headers count.
CMD ["sh", "-c", "exec uvicorn app.main:app --no-proxy-headers --host ${HOST:-0.0.0.0} --port ${PORT:-8000}"]
