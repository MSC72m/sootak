FROM python:3.13-slim

ARG USE_MIRROR=false
ARG RUNFLARE_APT_MIRROR
ARG RUNFLARE_PYPI_MIRROR

WORKDIR /app

# Optional: replace Debian apt source with a mirror URL
RUN if [ "$USE_MIRROR" = "true" ] && [ -n "$RUNFLARE_APT_MIRROR" ]; then \
      sed -i "s|http://deb.debian.org/debian|$RUNFLARE_APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; \
      sed -i "s|http://security.debian.org/debian-security|$RUNFLARE_APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources || true; \
    fi

# Install ffmpeg for audio normalization/transcoding
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

# Copy dependency files
COPY pyproject.toml uv.lock* ./

# Install dependencies
RUN if [ "$USE_MIRROR" = "true" ] && [ -n "$RUNFLARE_PYPI_MIRROR" ]; then \
      PIP_INDEX_URL="$RUNFLARE_PYPI_MIRROR" pip install uv && \
      UV_INDEX_URL="$RUNFLARE_PYPI_MIRROR" uv sync --frozen --no-install-project --no-dev; \
    else \
      pip install uv && uv sync --frozen --no-install-project --no-dev; \
    fi

# Copy source
COPY . .

ENV PYTHONPATH=/app/src

# Default command
CMD ["uv", "run", "uvicorn", "sootak.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
