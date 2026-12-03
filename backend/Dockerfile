# syntax=docker/dockerfile:1.7

# ==============================================================================
# Stage 1: Base Python + Dependencies Builder
# ==============================================================================
FROM python:3.12-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:0.5.14 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
RUN uv sync --no-dev --no-install-project

COPY . .
RUN uv sync --no-dev

# ==============================================================================
# Stage 2: API & Default Worker Image (Includes Tesseract OCR + Poppler + pg_dump)
# ==============================================================================
FROM python:3.12-slim-bookworm AS api

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    poppler-utils \
    postgresql-client \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 paystubr \
    && useradd -u 10001 -g paystubr -m -s /bin/bash paystubr

WORKDIR /app
COPY --from=builder --chown=paystubr:paystubr /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER paystubr
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# ==============================================================================
# Stage 3: Playwright Browser Worker Image (Multi-Arch amd64 + arm64 Chromium)
# ==============================================================================
FROM python:3.12-slim-bookworm AS worker-playwright

RUN apt-get update && apt-get install -y --no-install-recommends \
    libatomic1 \
    tesseract-ocr \
    tesseract-ocr-eng \
    poppler-utils \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 paystubr \
    && useradd -u 10001 -g paystubr -m -s /bin/bash paystubr

WORKDIR /app
COPY --from=builder --chown=paystubr:paystubr /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH="/ms-playwright" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN mkdir -p /ms-playwright \
    && playwright install --with-deps chromium \
    && chmod -R 755 /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

USER paystubr
CMD ["python", "-m", "app.workers.cli", "--queues", "playwright", "--concurrency", "1"]
