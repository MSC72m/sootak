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

# Build deps for packages that need compilation.
#
# The Debian CDN (deb.debian.org) is slow and intermittently returns 503 from
# this host. Without using any package mirror we harden apt so the build
# survives the flaky CDN:
#   * prefer the https path (Fastly) which tends to be healthier than plain http,
#   * raise apt's own retry count and connection timeouts, and
#   * wrap update+install in a bounded shell retry loop with backoff and
#     `--fix-missing` so partial/aborted fetches recover instead of failing.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    set -eux; \
    if [ "$USE_MIRROR" != "true" ]; then \
      sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    printf 'Acquire::Retries "10";\nAcquire::http::Timeout "60";\nAcquire::https::Timeout "60";\nAcquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/99-flaky-cdn; \
    n=0; \
    until [ "$n" -ge 5 ]; do \
      if apt-get update && \
         apt-get install -y --no-install-recommends \
           build-essential \
           gcc \
           pkg-config \
           python3-dev \
           libffi-dev \
           libssl-dev; then \
        break; \
      fi; \
      n=$((n + 1)); \
      echo "apt build-deps step failed (attempt ${n}/5); backing off before retry"; \
      sleep 10; \
      apt-get update --fix-missing || true; \
    done; \
    if [ "$n" -ge 5 ]; then echo "apt build-deps step failed after retries" >&2; exit 1; fi; \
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

# NOTE: The runtime stage no longer runs apt at all (ffmpeg is copied as a static
# binary below), so there is nothing to point at a mirror here. The mirror ARGs
# are retained dormant for parity with the builder stage / opt-in compatibility.

# ffmpeg is provided as a self-contained, statically linked binary copied from a
# well-known prebuilt image (mwader/static-ffmpeg). This removes the large ffmpeg
# apt dependency tree entirely and avoids the flaky Debian CDN for the runtime
# stage. The app invokes the `ffmpeg` binary via PATH (settings.ffmpeg_binary,
# default "ffmpeg"); ffprobe is copied too for completeness. No apt is needed in
# this stage as a result.
COPY --from=mwader/static-ffmpeg:7.0 /ffmpeg /usr/local/bin/ffmpeg
COPY --from=mwader/static-ffmpeg:7.0 /ffprobe /usr/local/bin/ffprobe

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

# Run as an unprivileged user (the app only needs read access to /app and
# write access to /tmp for media temp files).
RUN groupadd --system sootak && useradd --system --gid sootak --home-dir /app sootak \
    && chown -R sootak:sootak /app
USER sootak

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=4)" || exit 1

CMD ["uvicorn", "sootak.app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
