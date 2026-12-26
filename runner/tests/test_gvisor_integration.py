"""Pruebas REALES de integración del Runner sobre Docker + gVisor (Fase 7).

Política de integridad:
- NUNCA utiliza mocks para simular gVisor.
- Si el host no dispone de Linux + Docker + gVisor (runsc) funcional:
  - Si `QA_REQUIRE_REAL_GVISOR=true`, FALLA explícitamente.
  - En caso contrario, se omite honestamente como PENDIENTE (`pytest.skip`).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from runner.service import app as runner_app_module
from runner.service.config import RunnerSettings, get_runner_settings
from runner.service.docker_runtime import DockerRunnerRuntime

INTEGRATION_TOKEN = "real-gvisor-integration-test-token-32-chars"


def _pack_files(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for rel_path, content in files.items():
            raw = content.encode("utf-8")
            info = tarfile.TarInfo(name=rel_path)
            info.size = len(raw)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def _docker_ps_by_sandbox(sandbox_id: str) -> list[str]:
    proc = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=^{sandbox_id}$", "--format", "{{.ID}}"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


@pytest.fixture(scope="module")
def live_runner_client():
    """Inicializa el servicio Runner real conectado al daemon Docker + gVisor del host."""
    os.environ["RUNNER_API_TOKEN"] = INTEGRATION_TOKEN
    os.environ["RUNNER_MAX_CONCURRENT_SANDBOXES"] = "4"
    get_runner_settings.cache_clear()

    settings = RunnerSettings(
        runner_api_token=INTEGRATION_TOKEN,
        runner_max_concurrent_sandboxes=4,
        runner_capability_cache_ttl_seconds=0,
    )
    runtime = DockerRunnerRuntime(settings)
    cap = runtime.inspect_capability(force_refresh=True)
    if not cap["ready_for_production"]:
        msg = (
            f"PENDIENTE: entorno sin gVisor (runsc) real verificado — "
            f"detected={cap['runtime_detected']}, registered={cap['runtime_registered']}, "
            f"tested={cap['runtime_tested']}, reason={cap['reason']}"
        )
        if os.environ.get("QA_REQUIRE_REAL_GVISOR", "").lower() in {"1", "true", "yes"}:
            pytest.fail(msg)
        pytest.skip(msg)

    runner_app_module.set_runtime_for_testing(runtime)
    client = TestClient(runner_app_module.app)
    yield client, runtime
    runtime.cleanup_all()


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {INTEGRATION_TOKEN}"}


@pytest.mark.gvisor_integration
def test_real_gvisor_capability_reports_verified_production_ready(live_runner_client) -> None:
    client, _ = live_runner_client
    resp = client.get("/v1/capability?force_refresh=true", headers=_auth())
    assert resp.status_code == 200
    body = resp.json()
    assert body["runtime_detected"] is True
    assert body["runtime_registered"] is True
    assert body["runtime_tested"] is True
    assert body["ready_for_production"] is True
    assert body["ready"] is True


@pytest.mark.gvisor_integration
def test_real_gvisor_sandbox_lifecycle_exit_codes_outputs_limits_and_security(
    live_runner_client,
) -> None:
    """Cubre escenarios 1, 2, 3, 4, 6, 8, 9, 10 y 11 sobre un contenedor gVisor real."""
    client, _ = live_runner_client
    sandbox_id = f"qa-it-{uuid.uuid4().hex[:10]}"

    # 1. Crear sandbox con límites explícitos
    created = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={
            "sandbox_id": sandbox_id,
            "audit_id": "audit-it-real-1",
            "project_id": "proj-it-real-1",
            "image": "qa-studio-runner:base",
            "runtime": "gvisor",
            "limits": {
                "cpu_limit": 0.5,
                "memory_mb": 256,
                "pids_limit": 64,
                "disk_mb": 128,
                "timeout_seconds": 120,
            },
        },
    )
    assert created.status_code == 201, created.text

    try:
        # Verificar mediante `docker inspect` real que el runtime ES runsc y los límites están aplicados
        insp = subprocess.run(
            ["docker", "inspect", sandbox_id],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        info = json.loads(insp.stdout)[0]
        host_cfg = info["HostConfig"]
        assert host_cfg["Runtime"] == "runsc"
        assert host_cfg["Privileged"] is False
        assert host_cfg["ReadonlyRootfs"] is True
        assert "ALL" in (host_cfg["CapDrop"] or [])
        assert any("no-new-privileges:true" in opt for opt in (host_cfg["SecurityOpt"] or []))
        assert host_cfg["NetworkMode"] == "none"
        assert host_cfg["Memory"] == 256 * 1024 * 1024
        assert host_cfg["PidsLimit"] == 64
        assert host_cfg["NanoCpus"] == 500_000_000
        assert info["Config"]["User"] == "65532:65532"

        # Cargar pruebas pytest que comprueban: stdout, stderr, non-root, rootfs RO, red bloqueada, sin docker.sock
        tar_bytes = _pack_files(
            {
                "tests/test_pass_and_security.py": (
                    "import os, socket, sys\n"
                    "from pathlib import Path\n\n"
                    "def test_security_and_outputs():\n"
                    "    assert os.getuid() == 65532\n"
                    "    assert not Path('/var/run/docker.sock').exists()\n"
                    "    # Rootfs debe ser de solo lectura\n"
                    "    try:\n"
                    "        Path('/root_write_attempt').write_text('x')\n"
                    "        assert False, 'rootfs debería ser solo lectura'\n"
                    "    except OSError:\n"
                    "        pass\n"
                    "    # Red saliente e interna bloqueada (--network none)\n"
                    "    for target in (('169.254.169.254', 80), ('1.1.1.1', 80)):\n"
                    "        s = socket.socket()\n"
                    "        s.settimeout(1.0)\n"
                    "        try:\n"
                    "            s.connect(target)\n"
                    "            assert False, f'Red debería estar bloqueada hacia {target}'\n"
                    "        except OSError:\n"
                    "            pass\n"
                    "        finally:\n"
                    "            s.close()\n"
                    "    print('STDOUT_MARKER_OK SECRET_LEAK_42')\n"
                    "    print('STDERR_MARKER_OK', file=sys.stderr)\n"
                ),
                "tests/test_expected_failure.py": (
                    "import sys\n"
                    "def test_deliberate_fail():\n"
                    "    print('FAIL_STDERR_LINE', file=sys.stderr)\n"
                    "    assert 1 == 2\n"
                ),
            }
        )
        up = client.post(
            f"/v1/sandboxes/{sandbox_id}/workspace",
            headers={**_auth(), "Content-Type": "application/x-tar"},
            content=tar_bytes,
        )
        assert up.status_code == 200, up.text

        # 2, 3, 4. Ejecutar comando permitido (exit 0 + stdout/stderr + redacción)
        ok_job = client.post(
            f"/v1/sandboxes/{sandbox_id}/jobs",
            headers=_auth(),
            json={
                "job_kind": "command",
                "command": ["pytest", "-s", "tests/test_pass_and_security.py"],
                "timeout_seconds": 30,
                "extra_secrets": ["SECRET_LEAK_42"],
            },
        )
        assert ok_job.status_code == 201, ok_job.text
        ok_body = ok_job.json()
        assert ok_body["status"] == "completed"
        assert ok_body["exit_code"] == 0
        assert "STDOUT_MARKER_OK" in ok_body["stdout_redacted"]
        assert "STDERR_MARKER_OK" in ok_body["stderr_redacted"]
        assert "SECRET_LEAK_42" not in ok_body["stdout_redacted"]

        # 3. Comprobar código de salida distinto de 0 en prueba fallida
        fail_job = client.post(
            f"/v1/sandboxes/{sandbox_id}/jobs",
            headers=_auth(),
            json={
                "job_kind": "command",
                "command": ["pytest", "-s", "tests/test_expected_failure.py"],
                "timeout_seconds": 30,
            },
        )
        assert fail_job.status_code == 201, fail_job.text
        fail_body = fail_job.json()
        assert fail_body["status"] == "failed"
        assert fail_body["exit_code"] == 1
        assert "FAIL_STDERR_LINE" in fail_body["stderr_redacted"]
    finally:
        # 10. Destruir sandbox
        deleted = client.delete(f"/v1/sandboxes/{sandbox_id}", headers=_auth())
        assert deleted.status_code == 204

    # 11. Comprobar que no quedan contenedores huérfanos
    assert _docker_ps_by_sandbox(sandbox_id) == []


@pytest.mark.gvisor_integration
def test_real_gvisor_timeout_and_cancellation_cleanup(live_runner_client) -> None:
    """Cubre escenarios 5 (timeout) y 12 (cancelación y limpieza sin huérfanos) en gVisor real."""
    client, _ = live_runner_client
    sleep_tar = _pack_files(
        {
            "tests/test_slow.py": (
                "import time\n"
                "def test_sleep_forever():\n"
                "    time.sleep(30)\n"
            )
        }
    )

    # Escenario 5: Timeout real (timeout_seconds=5 contra sleep(30))
    sb_timeout = f"qa-it-to-{uuid.uuid4().hex[:8]}"
    assert (
        client.post(
            "/v1/sandboxes",
            headers=_auth(),
            json={
                "sandbox_id": sb_timeout,
                "audit_id": "audit-timeout",
                "project_id": "proj-timeout",
                "image": "qa-studio-runner:base",
            },
        ).status_code
        == 201
    )
    try:
        assert (
            client.post(
                f"/v1/sandboxes/{sb_timeout}/workspace",
                headers={**_auth(), "Content-Type": "application/x-tar"},
                content=sleep_tar,
            ).status_code
            == 200
        )
        to_job = client.post(
            f"/v1/sandboxes/{sb_timeout}/jobs",
            headers=_auth(),
            json={
                "job_kind": "command",
                "command": ["pytest", "-q", "tests/test_slow.py"],
                "timeout_seconds": 5,
            },
        )
        assert to_job.status_code == 201
        to_body = to_job.json()
        assert to_body["timed_out"] is True
        assert to_body["status"] == "timed_out"
        assert to_body["exit_code"] == 124
    finally:
        client.delete(f"/v1/sandboxes/{sb_timeout}", headers=_auth())
    assert _docker_ps_by_sandbox(sb_timeout) == []

    # Escenario 12: Cancelación de trabajo en curso + destrucción inmediata sin huérfanos
    sb_cancel = f"qa-it-cn-{uuid.uuid4().hex[:8]}"
    assert (
        client.post(
            "/v1/sandboxes",
            headers=_auth(),
            json={
                "sandbox_id": sb_cancel,
                "audit_id": "audit-cancel",
                "project_id": "proj-cancel",
                "image": "qa-studio-runner:base",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/v1/sandboxes/{sb_cancel}/workspace",
            headers={**_auth(), "Content-Type": "application/x-tar"},
            content=sleep_tar,
        ).status_code
        == 200
    )
    async_job = client.post(
        f"/v1/sandboxes/{sb_cancel}/jobs",
        headers=_auth(),
        json={
            "job_kind": "command",
            "command": ["pytest", "-q", "tests/test_slow.py"],
            "timeout_seconds": 60,
            "async_mode": True,
        },
    )
    assert async_job.status_code == 201
    job_id = async_job.json()["job_id"]
    time.sleep(0.6)

    cancelled = client.post(f"/v1/jobs/{job_id}/cancel", headers=_auth())
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert _docker_ps_by_sandbox(sb_cancel) == []


@pytest.mark.gvisor_integration
def test_real_gvisor_isolation_between_two_concurrent_executions(live_runner_client) -> None:
    """Escenario 7: Dos sandboxes simultáneos están completamente aislados en disco y entorno."""
    client, _ = live_runner_client
    sb_a = f"qa-it-a-{uuid.uuid4().hex[:8]}"
    sb_b = f"qa-it-b-{uuid.uuid4().hex[:8]}"

    for sid, proj in ((sb_a, "proj-iso-a"), (sb_b, "proj-iso-b")):
        r = client.post(
            "/v1/sandboxes",
            headers=_auth(),
            json={
                "sandbox_id": sid,
                "audit_id": f"audit-{proj}",
                "project_id": proj,
                "image": "qa-studio-runner:base",
                "env": {"PROJECT_MARKER": proj},
            },
        )
        assert r.status_code == 201

    try:
        tar_a = _pack_files(
            {
                "secret_only_in_a.txt": "TOP_SECRET_A",
                "tests/test_a.py": (
                    "import os\nfrom pathlib import Path\n"
                    "def test_a():\n"
                    "    assert os.environ['PROJECT_MARKER'] == 'proj-iso-a'\n"
                    "    assert Path('/workspace/secret_only_in_a.txt').read_text() == 'TOP_SECRET_A'\n"
                    "    assert not Path('/workspace/secret_only_in_b.txt').exists()\n"
                ),
            }
        )
        tar_b = _pack_files(
            {
                "secret_only_in_b.txt": "TOP_SECRET_B",
                "tests/test_b.py": (
                    "import os\nfrom pathlib import Path\n"
                    "def test_b():\n"
                    "    assert os.environ['PROJECT_MARKER'] == 'proj-iso-b'\n"
                    "    assert Path('/workspace/secret_only_in_b.txt').read_text() == 'TOP_SECRET_B'\n"
                    "    assert not Path('/workspace/secret_only_in_a.txt').exists()\n"
                ),
            }
        )
        assert (
            client.post(
                f"/v1/sandboxes/{sb_a}/workspace",
                headers={**_auth(), "Content-Type": "application/x-tar"},
                content=tar_a,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/v1/sandboxes/{sb_b}/workspace",
                headers={**_auth(), "Content-Type": "application/x-tar"},
                content=tar_b,
            ).status_code
            == 200
        )

        res_a = client.post(
            f"/v1/sandboxes/{sb_a}/jobs",
            headers=_auth(),
            json={"job_kind": "command", "command": ["pytest", "-q", "tests/test_a.py"], "timeout_seconds": 30},
        )
        res_b = client.post(
            f"/v1/sandboxes/{sb_b}/jobs",
            headers=_auth(),
            json={"job_kind": "command", "command": ["pytest", "-q", "tests/test_b.py"], "timeout_seconds": 30},
        )
        assert res_a.status_code == 201 and res_a.json()["exit_code"] == 0
        assert res_b.status_code == 201 and res_b.json()["exit_code"] == 0
    finally:
        client.delete(f"/v1/sandboxes/{sb_a}", headers=_auth())
        client.delete(f"/v1/sandboxes/{sb_b}", headers=_auth())

    assert _docker_ps_by_sandbox(sb_a) == []
    assert _docker_ps_by_sandbox(sb_b) == []
