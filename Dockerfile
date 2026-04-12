# syntax=docker/dockerfile:1.7

############################
# Builder stage (pip-only)
############################
FROM python:3.13-slim AS builder

ARG USE_MIRROR=false
ARG APT_MIRROR=http://mirror.kernel.ir/debian
ARG APT_SECURITY_MIRROR=http://mirror.kernel.ir/debian-security
ARG PYPI_MIRROR=https://repo.ito.gov.ir/python
ARG PYPI_EXTRA_MIRROR=

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Optional: replace Debian apt sources with mirror URLs
RUN if [ "$USE_MIRROR" = "true" ]; then \
      if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://deb.debian.org/debian|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
      fi; \
      if [ -n "$APT_SECURITY_MIRROR" ]; then \
        sed -i "s|http://security.debian.org/debian-security|$APT_SECURITY_MIRROR|g" /etc/apt/sources.list.d/debian.sources || true; \
      fi; \
    fi

# Build deps (only in builder) for any wheels that may need compilation
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && \
    apt-get install -y --no-install-recommends \
      build-essential \
      gcc \
      pkg-config \
      python3-dev \
      libffi-dev \
      libssl-dev && \
    rm -rf /var/lib/apt/lists/*

# Create dedicated venv for copy to runtime
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# Copy dependency descriptor first for max cache reuse
COPY pyproject.toml ./

# Install project dependencies via pip (no uv)
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    if [ "$USE_MIRROR" = "true" ] && [ -n "$PYPI_EXTRA_MIRROR" ]; then \
      pip install --no-compile -i "$PYPI_MIRROR" --extra-index-url "$PYPI_EXTRA_MIRROR" .; \
    elif [ "$USE_MIRROR" = "true" ]; then \
      pip install --no-compile -i "$PYPI_MIRROR" .; \
    else \
      pip install --no-compile .; \
    fi

# Copy source after deps to avoid busting dependency layer cache
COPY . .

# Install project package itself (if needed after source copy)
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    if [ "$USE_MIRROR" = "true" ] && [ -n "$PYPI_EXTRA_MIRROR" ]; then \
      pip install --no-compile -i "$PYPI_MIRROR" --extra-index-url "$PYPI_EXTRA_MIRROR" .; \
    elif [ "$USE_MIRROR" = "true" ]; then \
      pip install --no-compile -i "$PYPI_MIRROR" .; \
    else \
      pip install --no-compile .; \
    fi


############################
# Runtime stage
############################
FROM python:3.13-slim AS runtime

ARG USE_MIRROR=false
ARG APT_MIRROR=http://mirror.kernel.ir/debian
ARG APT_SECURITY_MIRROR=http://mirror.kernel.ir/debian-security

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

# Optional: replace Debian apt sources with mirror URLs
RUN if [ "$USE_MIRROR" = "true" ]; then \
      if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://deb.debian.org/debian|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
      fi; \
      if [ -n "$APT_SECURITY_MIRROR" ]; then \
        sed -i "s|http://security.debian.org/debian-security|$APT_SECURITY_MIRROR|g" /etc/apt/sources.list.d/debian.sources || true; \
      fi; \
    fi

# Runtime-only dependency
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

# Copy prepared virtualenv + app code
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app

CMD ["uvicorn", "sootak.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
