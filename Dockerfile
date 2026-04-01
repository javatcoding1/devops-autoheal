# Copyright (c) Meta Platforms, Inc. and affiliates.
# All rights reserved.
#
# This source code is licensed under the BSD-style license found in the
# LICENSE file in the root directory of this source tree.

# Multi-stage build using openenv-base
# This Dockerfile is flexible and works for both:
# - In-repo environments (with local OpenEnv sources)
# - Standalone environments (with openenv from PyPI/Git)
# The build script (openenv build) handles context detection and sets appropriate build args.

ARG BASE_IMAGE=ghcr.io/meta-pytorch/openenv-base:latest
FROM ${BASE_IMAGE} AS builder

WORKDIR /app

# Ensure git is available (required for installing dependencies from VCS)
# Install dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends git curl && \
    rm -rf /var/lib/apt/lists/*

# Build arguments
ARG BUILD_MODE=in-repo
ARG ENV_NAME=my_env

# Copy environment code
COPY . /app/env
WORKDIR /app/env

# Install uv if missing
RUN if ! command -v uv >/dev/null 2>&1; then \
        curl -LsSf https://astral.sh/uv/install.sh | sh && \
        mv /root/.local/bin/uv /usr/local/bin/uv; \
    fi

# Use uv to sync dependencies
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-install-project --no-editable

# Final stage
FROM ${BASE_IMAGE}

# Install runtime dependencies (Curl for health check)
USER root
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl && \
    rm -rf /var/lib/apt/lists/*

# Add non-root user (Standard for HF Spaces)
RUN useradd -m -u 1000 appuser

WORKDIR /app

# Copy artifacts from builder
COPY --from=builder /app/env/.venv /app/.venv
COPY --from=builder /app/env /app/env
RUN chmod +x /app/env/server/start.sh

# Environment settings
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/env:$PYTHONPATH"
ENV PORT=8000

# Switch to non-root user
USER appuser

# Health check (FastAPI backend)
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8001/health || exit 1

# Start both services (FastAPI and Streamlit)
CMD ["/app/env/server/start.sh"]
