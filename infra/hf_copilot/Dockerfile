FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    HOME=/home/shortspilot \
    STREAMLIT_SERVER_HEADLESS=true

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv && \
    useradd -m -u 1000 shortspilot

WORKDIR /app

COPY pyproject.toml ./
COPY README.repo.md ./README.md
COPY streamlit_app.py ./streamlit_app.py
COPY agents ./agents
COPY flows ./flows
COPY models ./models
COPY tools ./tools
COPY dashboard ./dashboard
COPY assets ./assets

RUN uv pip install --no-cache ".[audio]" && \
    mkdir -p /app/data /app/outputs /app/secrets && \
    chown -R shortspilot:shortspilot /app

USER shortspilot

EXPOSE 7860

CMD ["streamlit", "run", "streamlit_app.py", "--server.port=7860", "--server.address=0.0.0.0", "--server.headless=true", "--server.enableCORS=false", "--server.enableXsrfProtection=false"]
