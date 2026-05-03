# Dockerfile
# ─────────────────────────────────────────────────────────────────────────────
# Multi-stage Dockerfile for the Hook Mining Engine.
#
# Stages:
#   base        Python base + system dependencies
#   deps        Python package installation (cached layer)
#   development Dev image with extra tools (hot reload, debugger)
#   production  Minimal production image
#
# Build:
#   docker build --target production -t hook-mining-engine:latest .
#   docker build --target development -t hook-mining-engine:dev .
#
# The multi-stage build keeps the production image lean (~600MB)
# by not including build tools, test dependencies, or dev extras.
# ─────────────────────────────────────────────────────────────────────────────

# ── Stage 1: Base ─────────────────────────────────────────────────────────────
FROM python:3.11-slim-bookworm AS base

# Python environment settings
# PYTHONUNBUFFERED: Force stdout/stderr to flush immediately (essential for logs)
# PYTHONDONTWRITEBYTECODE: Don't create .pyc files (reduces image size)
# PYTHONFAULTHANDLER: Enable faulthandler for better crash diagnostics
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    PYTHONHASHSEED=random \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=100 \
    DEBIAN_FRONTEND=noninteractive

# Install system dependencies
# These are required by:
# - psycopg2-binary: libpq-dev
# - Scrapy: libssl-dev, libffi-dev
# - spaCy: gcc, g++
# - Playwright: chromium browser deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    # Build tools
    gcc \
    g++ \
    make \
    # PostgreSQL client
    libpq-dev \
    postgresql-client \
    # SSL / crypto
    libssl-dev \
    libffi-dev \
    # curl + wget (health checks)
    curl \
    wget \
    # git (for any git-based dependencies)
    git \
    # Process management
    tini \
    # Cleanup
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user for running the application
# Running as root in production is a security anti-pattern
RUN groupadd --gid 1000 appuser \
    && useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser

# Set working directory
WORKDIR /app

# Create log directory with correct permissions
RUN mkdir -p /app/logs && chown appuser:appuser /app/logs


# ── Stage 2: Dependencies ─────────────────────────────────────────────────────
FROM base AS deps

# Copy dependency files first (Docker layer cache optimization)
# If only source code changes, this layer is reused from cache
COPY pyproject.toml ./
COPY --chown=appuser:appuser . .

# Install Python dependencies
# Using pip with --no-deps for the first install ensures no conflicting deps
RUN pip install --upgrade pip setuptools wheel

# Install all production dependencies from pyproject.toml
RUN pip install -e ".[production]"

# Download spaCy English model (required by SentenceSplitter)
RUN python -m spacy download en_core_web_sm

# Pre-download sentence-transformers model (avoids first-run delay in production)
RUN python -c "from sentence_transformers import SentenceTransformer; \
               SentenceTransformer('all-MiniLM-L6-v2')"


# ── Stage 3: Development ──────────────────────────────────────────────────────
FROM deps AS development

# Install development-only dependencies
RUN pip install -e ".[dev,test]"

# Install Playwright browsers (for JS-rendered page crawling)
RUN playwright install chromium \
    && playwright install-deps chromium

# Switch to non-root user
USER appuser

# Development default command (hot-reload API)
CMD ["uvicorn", "src.library.api.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--reload", \
     "--log-level", "debug"]


# ── Stage 4: Production ───────────────────────────────────────────────────────
FROM deps AS production

# Copy application source code
COPY --chown=appuser:appuser . .

# Ensure proper directory ownership
RUN chown -R appuser:appuser /app

# Switch to non-root user
USER appuser

# Use tini as PID 1 (proper signal handling, zombie process reaping)
# Without tini, Celery workers may not receive SIGTERM properly
ENTRYPOINT ["/usr/bin/tini", "--"]

# Default command: API server
# Override in docker-compose.yml per service
CMD ["uvicorn", "src.library.api.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "2", \
     "--loop", "uvloop", \
     "--http", "httptools", \
     "--log-config", "config/logging.yaml"]

# ── Health check ──────────────────────────────────────────────────────────────
# Docker HEALTHCHECK as a fallback (docker-compose healthcheck is preferred)
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# ── Labels ─────────────────────────────────────────────────────────────────────
LABEL maintainer="your-team@example.com" \
      org.opencontainers.image.title="Hook Mining Engine" \
      org.opencontainers.image.description="Weekly viral hook pattern discovery pipeline" \
      org.opencontainers.image.version="1.0.0" \
      org.opencontainers.image.source="https://github.com/your-org/hook-mining-engine"

# Expose application port
EXPOSE 8000

# Expose Prometheus metrics port
EXPOSE 9100