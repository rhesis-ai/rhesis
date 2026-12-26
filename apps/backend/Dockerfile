# syntax=docker/dockerfile:1
#
# Unified backend + worker + migrate images (multi-stage). Repository root is the build context.
#
#   docker build --target backend  -t rhesis-backend:latest  -f apps/backend/Dockerfile .
#   docker build --target worker   -t rhesis-worker:latest   -f apps/backend/Dockerfile .
#   docker build --target migrate  -t rhesis-migrate:latest   -f apps/backend/Dockerfile .
#
# For a clean build: add --no-cache --pull as needed.

# =============================================================================
# base-build: shared Python builder + Rust + uv + monorepo libs
# =============================================================================
FROM mirror.gcr.io/library/python:3.12.8-slim AS base-build
COPY --from=mirror.gcr.io/astral/uv:0.11.19 /uv /uvx /bin/

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    --allow-unauthenticated \
    -o Acquire::Retries=3 \
    -o Acquire::http::Timeout=10 \
    -o Acquire::https::Timeout=10 \
    build-essential \
    libpq-dev \
    python3-dev \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y

ENV PATH="/root/.cargo/bin:$PATH"

COPY sdk /app/sdk/
# Hatch force-includes skill refs into the SDK wheel (see sdk/pyproject.toml).
COPY skills /app/skills/
COPY penelope /app/penelope/
COPY packages/rhesis /app/packages/rhesis/
# Hatch force-includes skill refs into the SDK wheel (see sdk/pyproject.toml).
COPY skills/rhesis/references /app/skills/rhesis/references/
# EE source. Deployed images always carry the EE code; runtime activation is
# decided by the license provider + RHESIS_LICENSE env var, mirroring the
# QUICK_START pattern (always-on code, env-flipped behavior). The migrate
# lane below intentionally skips this to keep the migration image lean.
COPY ee/backend /app/ee/backend/
# sdk/pyproject.toml force-includes this path into the wheel (skill_refs for
# the architect agent); uv sync fails building rhesis-sdk without it on disk.
# base-runtime also copies /app/skills forward (see below) since rhesis-sdk is
# installed editable and resolves skill refs from this path at runtime, not
# from the force-included wheel copy.
COPY skills/rhesis/references /app/skills/rhesis/references/

# =============================================================================
# build-core: core-only venv (migrations / slim jobs) — no rhesis-sdk / torch / ee
# =============================================================================
FROM base-build AS build-core

# Match monorepo layout so [tool.uv.sources] path deps resolve without rewriting.
WORKDIR /app/apps/backend

COPY apps/backend/pyproject.toml apps/backend/uv.lock apps/backend/README.md ./

RUN mkdir -p src/rhesis/backend
COPY apps/backend/src/rhesis/__init__.py src/rhesis/__init__.py
COPY apps/backend/src/rhesis/backend/__init__.py src/rhesis/backend/__init__.py

ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_MANAGED_PYTHON=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=cache,target=/root/.cargo/registry \
    uv sync

COPY apps/backend/src ./src

# =============================================================================
# build-backend: full backend venv (API + worker)
# =============================================================================
FROM base-build AS build-backend

WORKDIR /app/apps/backend

COPY apps/backend/pyproject.toml apps/backend/uv.lock apps/backend/README.md ./

RUN mkdir -p src/rhesis/backend
COPY apps/backend/src/rhesis/__init__.py src/rhesis/__init__.py
COPY apps/backend/src/rhesis/backend/__init__.py src/rhesis/backend/__init__.py

ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_MANAGED_PYTHON=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1

# garak declares torch and transformers but imports both lazily, only inside its
# HuggingFace generators and HFDetector. Nothing here takes those paths: the backend
# reads garak's probe catalogue and its string/trigger detectors, and ToxicCommentModel
# is redirected to the Toxicity metric before it loads. Skip both.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=cache,target=/root/.cargo/registry \
    uv sync --extra all --extra cpu --extra ee --no-install-package torch \
    --no-install-package transformers

COPY apps/backend/src ./src

# =============================================================================
# base-runtime: shared slim runtime + uv + rhesis-user + full backend payload
# =============================================================================
FROM mirror.gcr.io/library/python:3.12.8-slim AS base-runtime
COPY --from=mirror.gcr.io/astral/uv:0.11.19 /uv /uvx /bin/

WORKDIR /app/apps/backend

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    --allow-unauthenticated \
    -o Acquire::Retries=3 \
    -o Acquire::http::Timeout=10 \
    -o Acquire::https::Timeout=10 \
    libpq5 \
    curl \
    git \
    # Unicode text in report PDFs (services/report/pdf_kit.py).
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# PYTHONHASHSEED is pinned for every stage that runs Python, not just the worker.
# Around 40 garak probes build their corpus from a set and then sample it down, and
# a set of strings iterates in hash-seed order, so an unpinned process draws a
# different sample on each start. The backend serves the probe listing and fills the
# probe cache while the worker does the import: when the two disagree, the drawer
# advertises one prompt count and the import produces another, and a later sync sees
# changes nobody made.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=0

RUN adduser --disabled-password --gecos '' rhesis-user && \
    chown rhesis-user:rhesis-user /app

COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/apps/backend/.venv .venv
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/apps/backend/src src
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/sdk /app/sdk
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/penelope /app/penelope
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/packages/rhesis /app/packages/rhesis
# rhesis-sdk is installed editable, so prompt_loader.py resolves skill refs by
# walking up from its real source path (/app/sdk/src/...) rather than from
# hatchling's force-included wheel copy. That walk only succeeds if
# /app/skills/rhesis/references exists in the runtime image too.
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/skills/rhesis/references /app/skills/rhesis/references
# EE editable install resolves via a .pth file pointing at /app/ee/backend/src,
# so the source tree must exist in the runtime image too. License-based gating
# decides at runtime which features the bootstrap actually mounts.
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/ee/backend /app/ee/backend
COPY --from=build-backend --chown=rhesis-user:rhesis-user /app/apps/backend/pyproject.toml pyproject.toml

RUN find /app -name ".env" -type f -delete

EXPOSE 8080

# =============================================================================
# migrate: core-only venv + Alembic (Cloud Run migration job)
# =============================================================================
FROM mirror.gcr.io/library/python:3.12.8-slim AS migrate
COPY --from=mirror.gcr.io/astral/uv:0.11.19 /uv /uvx /bin/

WORKDIR /app/apps/backend

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    --allow-unauthenticated \
    -o Acquire::Retries=3 \
    -o Acquire::http::Timeout=10 \
    -o Acquire::https::Timeout=10 \
    libpq5 \
    curl \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN adduser --disabled-password --gecos '' rhesis-user && \
    chown rhesis-user:rhesis-user /app

COPY --from=build-core --chown=rhesis-user:rhesis-user /app/apps/backend/.venv .venv
COPY --from=build-core --chown=rhesis-user:rhesis-user /app/apps/backend/src src
COPY --from=build-core --chown=rhesis-user:rhesis-user /app/packages/rhesis /app/packages/rhesis
COPY --from=build-core --chown=rhesis-user:rhesis-user /app/apps/backend/pyproject.toml pyproject.toml

RUN find /app -name ".env" -type f -delete

COPY --chown=rhesis-user:rhesis-user --chmod=755 apps/backend/migrate.sh ./migrate.sh

USER rhesis-user

ENV PYTHONPATH=/app/apps/backend/src \
    PATH="/app/apps/backend/.venv/bin:$PATH"

CMD ["./migrate.sh"]

# =============================================================================
# backend: Bun/npx, postgresql-client, FastAPI entrypoint
# =============================================================================
FROM base-runtime AS backend

COPY --from=oven/bun:1.4.4@sha256:1d22548f177f4ff38e0c15baa3c2c46c6c2060ba2d1bc573bb4720b407548f1d /usr/local/bin/bun /usr/local/bin/bun
COPY --from=oven/bun:1.4.4@sha256:1d22548f177f4ff38e0c15baa3c2c46c6c2060ba2d1bc573bb4720b407548f1d /usr/local/bin/bunx /usr/local/bin/bunx

RUN printf '#!/bin/sh\n\
args=""\n\
for arg in "$@"; do\n\
  case "$arg" in\n\
    -y|--yes)\n\
      ;;\n\
    *)\n\
      args="$args $arg"\n\
      ;;\n\
  esac\n\
done\n\
exec bunx --silent $args\n' > /usr/local/bin/npx && chmod +x /usr/local/bin/npx

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    --allow-unauthenticated \
    -o Acquire::Retries=3 \
    -o Acquire::http::Timeout=10 \
    -o Acquire::https::Timeout=10 \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

COPY --chown=rhesis-user:rhesis-user --chmod=755 apps/backend/migrate.sh ./migrate.sh
COPY --chown=rhesis-user:rhesis-user --chmod=755 apps/backend/start.sh ./start.sh

# Pre-create the logs directory so rhesis-user can write to it at runtime.
# logging_config.py creates logs/ relative to the working directory for
# local/development environments; without this the mkdir call fails with
# PermissionError because the working directory is owned by root.
RUN mkdir -p logs && chown rhesis-user:rhesis-user logs

USER rhesis-user

ENV PYTHONPATH=/app/apps/backend/src \
    PATH="/app/apps/backend/.venv/bin:/usr/local/bin:$PATH"

CMD ["./start.sh"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1

# =============================================================================
# worker: jq/procps, Celery entrypoint
# =============================================================================
FROM base-runtime AS worker

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    --allow-unauthenticated \
    -o Acquire::Retries=3 \
    -o Acquire::http::Timeout=10 \
    -o Acquire::https::Timeout=10 \
    jq \
    procps \
    ncdu \
    && rm -rf /var/lib/apt/lists/* && \
    mkdir -p /var/log/celery && \
    chown rhesis-user:rhesis-user /var/log/celery

COPY --chown=rhesis-user:rhesis-user --chmod=755 apps/worker/start.sh /app/start.sh
COPY --chown=rhesis-user:rhesis-user --chmod=755 apps/worker/health_server.py /app/health_server.py

USER rhesis-user

# PYTHONHASHSEED comes from base-runtime.
ENV PYTHONMALLOC=malloc \
    MALLOC_TRIM_THRESHOLD_=100000 \
    MALLOC_MMAP_THRESHOLD_=131072 \
    MALLOC_TOP_PAD_=131072 \
    PATH="/app/apps/backend/.venv/bin:$PATH" \
    PYTHONPATH=/app/apps/backend/src \
    CELERY_OPTIMIZATION=fair \
    CELERY_DISABLE_RATE_LIMITS=True \
    CELERY_TASK_ALWAYS_EAGER=False \
    CELERY_TASK_EAGER_PROPAGATES=False \
    CELERY_WORKER_CONCURRENCY=2 \
    CELERY_WORKER_PREFETCH_MULTIPLIER=1 \
    LOG_LEVEL=INFO \
    CELERY_WORKER_OPTS="--without-gossip --without-mingle --without-heartbeat"

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -f http://localhost:8080/health/basic || exit 1

CMD ["/app/start.sh"]
