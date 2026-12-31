# Multi-arch Dockerfile (linux/amd64 and linux/arm64) supporting AWS Lambda, ECS, and local Docker
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install uv for fast, reproducible dependency installs across amd64/arm64
RUN pip install --no-cache-dir uv

WORKDIR /app

COPY pyproject.toml README.md ./
COPY agents ./agents
COPY flows ./flows
COPY models ./models
COPY tools ./tools
COPY api ./api
COPY dashboard ./dashboard
COPY evals ./evals
COPY scripts ./scripts
COPY infra ./infra
COPY assets ./assets
COPY docker-entrypoint.sh ./docker-entrypoint.sh

RUN uv pip install --no-cache . awslambdaric && \
    chmod +x /app/docker-entrypoint.sh && \
    useradd --create-home --shell /bin/bash shortspilot && \
    mkdir -p /app/data /app/outputs /app/secrets && \
    chown -R shortspilot:shortspilot /app

USER shortspilot

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "-m", "flows.daily_pipeline"]
