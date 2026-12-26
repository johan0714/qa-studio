"""Pruebas reales de integración de servicios: PostgreSQL 16, Redis 7 y comunicación HTTP Backend-Runner.

Política de honestidad:
- Las pruebas de PostgreSQL 16 y Redis 7 solo pasan si existe una instancia real accesible vía
  `QA_TEST_DATABASE_URL` / `QA_TEST_REDIS_URL`; en entornos sin dichos servicios se omiten con `pytest.skip`.
- La comunicación HTTP Backend <-> Runner y sus escenarios de fallo/pérdida de conexión se ejecutan
  sobre sockets TCP reales en loopback (`127.0.0.1:<puerto-efímero>`).
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import redis
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import text

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.db.session import engine
from app.modules.sandbox.client import RemoteRunnerSandboxManager
from app.modules.sandbox.manager import SandboxHandle, SandboxUnavailableError
from app.modules.sandbox.policy import SandboxSpec
from runner.service import app as runner_app_module
from runner.service.config import RunnerSettings, get_runner_settings
from runner.service.docker_runtime import DockerRunnerRuntime

LOOPBACK_RUNNER_TOKEN = "integration-loopback-runner-token-32-chars-min"


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_postgresql_alembic_schema_and_transactions_when_configured(client: TestClient) -> None:
    """Verifica contra PostgreSQL 16 real que Alembic aplicó migraciones y el esquema responde."""
    pg_url = os.environ.get("QA_TEST_DATABASE_URL", "").strip()
    if not pg_url.startswith("postgresql"):
        pytest.skip("PENDIENTE local: QA_TEST_DATABASE_URL no apunta a una instancia PostgreSQL 16.")

    with engine.connect() as conn:
        dialect = conn.dialect.name
        assert dialect == "postgresql"
        version_row = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert version_row == "d9b5c8e3a112"

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["database"] == "ok"

    # Flujo transaccional real: bootstrap + creación de proyecto con owner_id NOT NULL en PostgreSQL 16
    boot = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "pg-admin@qastudio.example",
            "full_name": "Postgres Integration Admin",
            "password": "StrongPassword!123",
        },
    )
    assert boot.status_code == 201
    token = boot.json()["access_token"]
    proj = client.post(
        "/api/v1/projects",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "PG Project", "repository": "acme/pg-app"},
    )
    assert proj.status_code == 201
    assert proj.json()["name"] == "PG Project"


def test_redis_real_connectivity_and_cleanup_when_configured() -> None:
    """Verifica contra Redis 7 real conectividad PING, escritura/lectura y limpieza."""
    redis_url = os.environ.get("QA_TEST_REDIS_URL", "").strip()
    if not redis_url:
        pytest.skip("PENDIENTE local: QA_TEST_REDIS_URL no configurado.")

    r = redis.from_url(redis_url, socket_connect_timeout=5, socket_timeout=5)
    key = "qa_studio:ci:integration:probe"
    try:
        assert r.ping() is True
        r.set(key, "ok", ex=30)
        assert r.get(key) == b"ok"
    finally:
        r.delete(key)
        r.close()


def test_backend_to_runner_real_tcp_loopback_and_connection_loss(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Comprueba comunicación HTTP TCP real Backend <-> Runner, auth inválida y caída del servicio."""
    # Simula explícitamente la variable reservada de GitHub Actions para probar que no rompe el Runner
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setenv("QA_RUNNER_ENV", "test")
    monkeypatch.setenv("RUNNER_API_TOKEN", LOOPBACK_RUNNER_TOKEN)
    get_runner_settings.cache_clear()

    runtime = DockerRunnerRuntime(
        RunnerSettings(
            qa_runner_env="test",
            runner_api_token=LOOPBACK_RUNNER_TOKEN,
            runner_capability_cache_ttl_seconds=0,
        )
    )
    runner_app_module.set_runtime_for_testing(runtime)

    port = _free_tcp_port()
    config = uvicorn.Config(
        runner_app_module.app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        lifespan="off",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    runner_url = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(50):
            try:
                r = httpx.get(f"{runner_url}/health", timeout=1.0)
                if r.status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        assert ready, "El servidor HTTP del runner no arrancó en loopback"

        # 1. Comunicación TCP real autenticada (sin gVisor en CI/Windows devuelve fail-closed honesto)
        mgr = RemoteRunnerSandboxManager(
            runner_url=runner_url,
            api_token=LOOPBACK_RUNNER_TOKEN,
            timeout_seconds=10,
        )
        cap = mgr.inspect_capability(force_refresh=True)
        assert cap["runner_configured"] is True
        assert cap["runner_reachable"] is True
        assert LOOPBACK_RUNNER_TOKEN not in cap["reason"]

        # 2. Token inválido rechazado con HTTP 403 sin filtrar el token en los mensajes
        bad_mgr = RemoteRunnerSandboxManager(
            runner_url=runner_url,
            api_token="wrong-secret-token-should-never-leak-1234",
            timeout_seconds=10,
        )
        bad_cap = bad_mgr.inspect_capability(force_refresh=True)
        assert bad_cap["ready"] is False
        assert "403" in bad_cap["reason"]
        assert "wrong-secret-token-should-never-leak-1234" not in bad_cap["reason"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    # 3. Tras detener el Runner (pérdida de conexión), el Backend permanece fail-closed sin fugas
    closed_port = _free_tcp_port()
    dead_mgr = RemoteRunnerSandboxManager(
        runner_url=f"http://127.0.0.1:{closed_port}",
        api_token=LOOPBACK_RUNNER_TOKEN,
        timeout_seconds=2,
    )
    dead_cap = dead_mgr.inspect_capability(force_refresh=True)
    assert dead_cap["runner_configured"] is True
    assert dead_cap["runner_reachable"] is False
    assert dead_cap["ready"] is False
    assert LOOPBACK_RUNNER_TOKEN not in dead_cap["reason"]

    spec = SandboxSpec(
        sandbox_id="qa-dead-001",
        audit_id="a-dead",
        project_id="p-dead",
        image="qa-studio-runner:base",
    )
    with pytest.raises(SandboxUnavailableError) as exc_create:
        dead_mgr.create(spec)
    assert LOOPBACK_RUNNER_TOKEN not in str(exc_create.value)

    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    handle = SandboxHandle(sandbox_id="qa-dead-001", audit_id="a-dead", runtime="gvisor")
    with pytest.raises(SandboxUnavailableError) as exc_upload:
        dead_mgr.copy_dir_to_workspace(handle, str(tmp_path))
    assert LOOPBACK_RUNNER_TOKEN not in str(exc_upload.value)

    with pytest.raises(SandboxUnavailableError) as exc_exec:
        dead_mgr.execute(handle, ["pytest", "-q"], timeout_seconds=5)
    assert LOOPBACK_RUNNER_TOKEN not in str(exc_exec.value)

    # destroy() es resiliente ante pérdida de conexión (no rompe bloques finally)
    dead_mgr.destroy(handle)


def test_backend_runner_client_handles_http_500_and_timeout_without_leaking_token() -> None:
    """Errores HTTP 500 o timeouts del Runner fallan en modo cerrado sin filtrar credenciales."""
    def _error_500_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            text=f"internal error bearer={LOOPBACK_RUNNER_TOKEN}",
        )

    client_500 = httpx.Client(transport=httpx.MockTransport(_error_500_handler), base_url="http://runner.test")
    mgr_500 = RemoteRunnerSandboxManager(
        runner_url="http://runner.test",
        api_token=LOOPBACK_RUNNER_TOKEN,
        http_client=client_500,
    )
    cap_500 = mgr_500.inspect_capability(force_refresh=True)
    assert cap_500["ready"] is False
    assert "500" in cap_500["reason"]
    assert LOOPBACK_RUNNER_TOKEN not in cap_500["reason"]

    def _timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout token={LOOPBACK_RUNNER_TOKEN}", request=req)

    client_to = httpx.Client(transport=httpx.MockTransport(_timeout_handler), base_url="http://runner.test")
    mgr_to = RemoteRunnerSandboxManager(
        runner_url="http://runner.test",
        api_token=LOOPBACK_RUNNER_TOKEN,
        http_client=client_to,
    )
    cap_to = mgr_to.inspect_capability(force_refresh=True)
    assert cap_to["ready"] is False
    assert cap_to["runner_reachable"] is False
    assert LOOPBACK_RUNNER_TOKEN not in cap_to["reason"]
