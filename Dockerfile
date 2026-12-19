FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# Pinned dependencies first (better layer caching, reproducible builds), then the code
COPY requirements.lock ./
RUN pip install -r requirements.lock
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-deps .
COPY scripts ./scripts
COPY db ./db

# Run as a non-root user
RUN useradd --create-home --uid 10001 app && mkdir -p /app/data /app/models && chown -R app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f\"http://localhost:{os.environ.get('PORT', '8000')}/health\")" || exit 1
CMD ["sh", "-c", "uvicorn claimpilot.api.app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
