# syntax=docker/dockerfile:1.7

ARG PYTHON_IMAGE=python:3.13-slim-bookworm
ARG NODE_IMAGE=node:20-alpine

############################
# Frontend builder
############################
FROM ${NODE_IMAGE} AS frontend-builder

WORKDIR /frontend

# Copy frontend package files
COPY src/sootak/modules/miniapp/frontend/package*.json ./

# Install dependencies
RUN npm ci --prefer-offline --no-audit

# Copy frontend source
COPY src/sootak/modules/miniapp/frontend/ ./

# Build frontend
RUN npm run build

############################
# Builder base (stable apt + uv)
############################
FROM ${PYTHON_IMAGE} AS builder-base

ARG USE_MIRROR=false
ARG APT_MIRROR=https://repo.ito.gov.ir/repo/package/Debian/Bookworm-12/
ARG APT_SECURITY_MIRROR=https://repo.ito.gov.ir/repo/package/Debian-security/Bookworm-12/updates/
ARG PYPI_MIRROR=https://package-mirror.liara.ir/repository/pypi/
ARG PYPI_EXTRA_MIRROR=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Optional: replace Debian apt sources with mirror URLs
RUN if [ "$USE_MIRROR" = "true" ]; then \
      if [ -n "$APT_SECURITY_MIRROR" ]; then \
        sed -i "s|^URIs: http://deb.debian.org/debian-security$|URIs: $APT_SECURITY_MIRROR|g" /etc/apt/sources.list.d/debian.sources || true; \
      fi; \
      if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|^URIs: http://deb.debian.org/debian$|URIs: $APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
      fi; \
    fi

# Build deps for packages that need compilation
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get -o Acquire::Check-Valid-Until=false update && \
    apt-get install -y --no-install-recommends \
      build-essential \
      gcc \
      pkg-config \
      python3-dev \
      libffi-dev \
      libssl-dev && \
    rm -rf /var/lib/apt/lists/*

# Install uv (from selected mirror strategy)
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    if [ "$USE_MIRROR" = "true" ] && [ -n "$PYPI_MIRROR" ] && [ -n "$PYPI_EXTRA_MIRROR" ]; then \
      pip install --no-compile -i "$PYPI_MIRROR" --extra-index-url "$PYPI_EXTRA_MIRROR" uv \
      || pip install --no-compile -i "$PYPI_MIRROR" uv; \
    elif [ "$USE_MIRROR" = "true" ] && [ -n "$PYPI_MIRROR" ]; then \
      pip install --no-compile -i "$PYPI_MIRROR" uv; \
    else \
      pip install --no-compile uv; \
    fi

############################
# Builder stage (app deps)
############################
FROM builder-base AS builder

ARG USE_MIRROR=false
ARG PYPI_MIRROR=https://package-mirror.liara.ir/repository/pypi/
ARG PYPI_EXTRA_MIRROR=https://pypi.org/simple

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_NATIVE_TLS=1 \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

RUN uv venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# Copy lock + manifest first for maximal cache reuse
COPY pyproject.toml uv.lock README.md ./

# Install locked third-party dependencies only
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    if [ "$USE_MIRROR" = "true" ] && [ -n "$PYPI_MIRROR" ]; then \
      export UV_DEFAULT_INDEX="$PYPI_MIRROR"; \
      if [ -n "$PYPI_EXTRA_MIRROR" ]; then \
        export UV_INDEX="$PYPI_EXTRA_MIRROR"; \
      fi; \
    fi; \
    uv sync --frozen --no-dev --no-install-project --no-editable

# Copy source later so dependency layer stays cached
COPY . .

# Install project from lockfile (non-editable)
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    if [ "$USE_MIRROR" = "true" ] && [ -n "$PYPI_MIRROR" ]; then \
      export UV_DEFAULT_INDEX="$PYPI_MIRROR"; \
      if [ -n "$PYPI_EXTRA_MIRROR" ]; then \
        export UV_INDEX="$PYPI_EXTRA_MIRROR"; \
      fi; \
    fi; \
    uv sync --frozen --no-dev --no-editable


############################
# Runtime base (stable apt)
############################
FROM ${PYTHON_IMAGE} AS runtime-base

ARG USE_MIRROR=false
ARG APT_MIRROR=https://repo.ito.gov.ir/repo/package/Debian/Bookworm-12/
ARG APT_SECURITY_MIRROR=https://repo.ito.gov.ir/repo/package/Debian-security/Bookworm-12/updates/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Optional: replace Debian apt sources with mirror URLs
RUN if [ "$USE_MIRROR" = "true" ]; then \
      if [ -n "$APT_SECURITY_MIRROR" ]; then \
        sed -i "s|^URIs: http://deb.debian.org/debian-security$|URIs: $APT_SECURITY_MIRROR|g" /etc/apt/sources.list.d/debian.sources || true; \
      fi; \
      if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|^URIs: http://deb.debian.org/debian$|URIs: $APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
      fi; \
    fi

# Runtime-only dependency
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get -o Acquire::Check-Valid-Until=false update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

############################
# Runtime stage
############################
FROM runtime-base AS runtime

ENV PYTHONPATH=/app/src \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

# Copy prepared virtualenv only
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app

# Copy frontend build artifacts from frontend-builder stage
COPY --from=frontend-builder /frontend/dist /app/src/sootak/app/static

CMD ["uvicorn", "sootak.app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
