# One Dockerfile, two images that share the same code and dependencies:
#   docker build --target api    -> stateless REST API (Azure Web App)
#   docker build --target worker -> queue worker with FFmpeg (Azure Container Apps)
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
RUN useradd --create-home --uid 10001 appuser
# Dependencies are their own layer: rebuilt only when requirements.txt changes.
COPY requirements.txt .
RUN pip install -r requirements.txt

FROM base AS worker
# FFmpeg is large, so only the worker image carries it.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY app ./app
USER appuser
CMD ["python", "-m", "app.worker"]

FROM base AS api
COPY app ./app
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/', timeout=4)"]
# The number of processes comes from WEB_CONCURRENCY. Access logs are written by our own middleware.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
