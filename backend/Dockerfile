# Plano de control Backend de QA Studio (Control Plane).
# NUNCA incluye Docker CLI ni acceso a /var/run/docker.sock.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 qastudio \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin qastudio

WORKDIR /app

COPY backend/pyproject.toml /app/pyproject.toml
COPY backend/app /app/app
COPY backend/alembic.ini /app/alembic.ini
COPY backend/alembic /app/alembic
COPY validation_app /app/validation_app

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir ".[postgres]" \
    && mkdir -p /data/evidences \
    && chown -R 10001:10001 /app /data/evidences

USER 10001:10001

EXPOSE 8010

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8010/api/v1/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010", "--proxy-headers"]
