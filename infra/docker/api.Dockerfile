# syntax=docker/dockerfile:1.7
# Astra Migrate API image. One image, four roles (see infra/docker/api-entrypoint.sh):
#   api        the HTTP API (uvicorn, port 8000)
#   worker     durable job workers (python -m astra_migrate.jobs)
#   migrate    control-database migrations (alembic upgrade head), run as a one-off job
#   bootstrap  first-time database roles and OpenBao set-up (infra/bootstrap/astra_bootstrap.py)
#
# Build from the repository root:
#   docker build -f infra/docker/api.Dockerfile -t astra-migrate-api:<version> .
# Base images are pinned by digest; refresh them deliberately (docker buildx imagetools inspect <tag>).

ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------- build: resolve the locked environment
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/platform/.venv
WORKDIR /app/platform
# Dependencies first (cached until the lock file changes), then the platform itself.
COPY platform/pyproject.toml platform/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY platform/alembic.ini ./
COPY platform/src ./src
RUN uv sync --frozen --no-dev

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.title="astra-migrate-api" \
      org.opencontainers.image.description="Astra Migrate API, job worker, migration and bootstrap roles"
# The platform resolves relative paths from /app (config.REPO_ROOT); data lives on a mounted volume.
RUN groupadd --system --gid 10001 astra \
 && useradd --system --uid 10001 --gid astra --home-dir /app --no-create-home --shell /usr/sbin/nologin astra \
 && mkdir -p /data \
 && chown astra:astra /data
COPY --from=build --chown=root:root /app/platform /app/platform
COPY --chown=root:root infra/bootstrap/astra_bootstrap.py /app/infra/bootstrap/astra_bootstrap.py
COPY --chown=root:root --chmod=0755 infra/docker/api-entrypoint.sh /usr/local/bin/astra-entrypoint
COPY --chown=root:root --chmod=0755 infra/docker/api-healthcheck.py /usr/local/bin/astra-healthcheck
ENV PATH=/app/platform/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ASTRA_DATA_DIR=/data \
    ASTRA_JOB_WORKERS=0
WORKDIR /app/platform
USER 10001:10001
EXPOSE 8000
# /tmp is the only writable path besides /data (read-only root file system in the clouds).
VOLUME ["/data", "/tmp"]
HEALTHCHECK --interval=30s --timeout=6s --start-period=40s --retries=3 CMD ["python", "/usr/local/bin/astra-healthcheck"]
ENTRYPOINT ["/usr/local/bin/astra-entrypoint"]
CMD ["api"]
