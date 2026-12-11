# syntax=docker/dockerfile:1
# LLM Ark: one multi-stage image. No runtime front-end build, no external services.
# Base images are pinned by digest (multi-arch index); refresh with scripts/pin-digests.sh.

ARG NODE_IMAGE=node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0

FROM ${UV_IMAGE} AS uv

# ---- front end: built once, served as static files ---------------------------------------
FROM ${NODE_IMAGE} AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --ignore-scripts
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/public ./public
COPY frontend/src ./src
RUN npm run build

# ---- back end: locked Python environment ----------------------------------------------------
FROM ${PYTHON_IMAGE} AS backend
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src/backend
COPY vendor/model-mirror /src/vendor/model-mirror
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/llm_ark ./llm_ark
RUN uv sync --locked --no-dev --no-editable

# ---- runtime -------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.title="LLM Ark" \
      org.opencontainers.image.description="Self-hosted Hugging Face model archive. Keep the weights when the cloud goes dark." \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/cheesejaguar/llm-ark"
COPY --from=backend /opt/venv /opt/venv
COPY --from=frontend /src/frontend/dist /opt/llm-ark/static
COPY LICENSE NOTICE.md /opt/llm-ark/
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LLM_ARK_STATIC_DIR=/opt/llm-ark/static \
    LLM_ARK_CONFIG_DIR=/config \
    LLM_ARK_ARCHIVE_DIR=/archive \
    LLM_ARK_RUNTIME_DIR=/tmp/llm-ark \
    HOME=/tmp/llm-ark/home \
    LLM_ARK_HOST=0.0.0.0 \
    LLM_ARK_PORT=8275
# Unraid's default "nobody:users". Override with `--user` / compose `user:`; files are never chowned.
USER 99:100
EXPOSE 8275
# App responsiveness only. Storage readiness is reported separately at /api/health/storage so a
# missing share leaves a usable UI with paused jobs instead of a restart loop.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8275/api/health', timeout=4)"]
ENTRYPOINT ["llm-ark"]
CMD ["serve"]
