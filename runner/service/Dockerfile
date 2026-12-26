# Servicio Runner independiente de QA Studio (Data Plane).
# Único servicio autorizado a comunicarse con el daemon Docker para lanzar contenedores --runtime=runsc.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

# Instala únicamente el CLI de Docker (sin daemon interno) para orquestar contenedores gVisor
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        gnupg \
        docker.io \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY runner/service/requirements.txt /app/runner/service/requirements.txt
RUN pip install --no-cache-dir -r /app/runner/service/requirements.txt

COPY runner/__init__.py /app/runner/__init__.py
COPY runner/service /app/runner/service

EXPOSE 8090

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8090/health || exit 1

CMD ["uvicorn", "runner.service.app:app", "--host", "0.0.0.0", "--port", "8090"]
