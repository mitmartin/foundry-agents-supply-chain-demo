# Foundry Agents Supply Chain Demo — FastAPI backend
# Runtime: Python 3.11 slim. No native ODBC/Java needed — all data access is
# either via Databricks REST (HTTP), Fabric REST (HTTP), or local DuckDB.
FROM python:3.11-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONIOENCODING=utf-8

WORKDIR /app

# Tiny set of OS deps — curl for the healthcheck, ca-certs for HTTPS.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.docker.txt /app/requirements.docker.txt
RUN pip install --pre -r requirements.docker.txt

COPY backend  /app/backend
COPY data     /app/data
COPY knowledge /app/knowledge
COPY scripts  /app/scripts

ENV BACKEND_HOST=0.0.0.0 \
    BACKEND_PORT=8000 \
    AZURE_EXPERIMENTAL_ENABLE_GENAI_TRACING=true

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${BACKEND_PORT}/healthz || exit 1

# Honor BACKEND_PORT (set to 80 when running on Container Apps so the
# bootstrap placeholder revision matches the ingress targetPort) and fall
# back to 8000 for local docker / docker-compose runs.
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${BACKEND_PORT:-8000} --log-level info"]
