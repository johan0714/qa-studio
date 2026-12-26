"""Pruebas de Fase 1: Separación definitiva entre Backend (Control Plane) y Runner aislado."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.modules.engine.runtime_prober import SANDBOX_LIVE_PROBE_SCRIPT
from app.modules.sandbox.client import RemoteRunnerSandboxManager
from app.modules.sandbox.manager import (
    FailClosedSandboxManager,
    SandboxUnavailableError,
    get_default_sandbox_manager,
    inspect_host_sandbox_capability,
)
from app.modules.sandbox.policy import SandboxPolicyViolationError, SandboxSpec
from runner.service import app as runner_app_module
from runner.service.config import RunnerSettings, get_runner_settings
from runner.service.docker_runtime import DockerRunnerRuntime

RUNNER_TEST_TOKEN = "test-runner-token-secret-value-at-least-32-chars"


class _FakeCompletedProc:
    def __init__(self, returncode: int = 0, stdout: str | bytes = "", stderr: str | bytes = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _FakePopen:
    def __init__(self, args: list[str], *, delay: float = 0.0, stdout: str = "", stderr: str = "", rc: int = 0) -> None:
        self.args = args
        self._delay = delay
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = rc
        self._terminated = False

    def poll(self):
        return None if self._delay > 0 and not self._terminated else self.returncode

    def communicate(self, timeout: float | None = None):
        if self._delay > 0:
            slept = 0.0
            while slept < self._delay and not self._terminated:
                time.sleep(0.02)
                slept += 0.02
                if timeout is not None and slept > timeout:
                    import subprocess

                    raise subprocess.TimeoutExpired(self.args, timeout, output=self._stdout, stderr=self._stderr)
        return self._stdout, self._stderr

    def terminate(self) -> None:
        self._terminated = True
        self.returncode = -15

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode

    def kill(self) -> None:
        self._terminated = True
        self.returncode = -9


def _setup_mocked_runner(monkeypatch: pytest.MonkeyPatch, *, max_concurrent: int = 4):
    """Configura el app FastAPI del Runner con un daemon Docker + runsc simulado para pruebas de contrato."""
    calls: list[list[str]] = []
    probe_destroyed: set[str] = set()

    monkeypatch.setenv("RUNNER_API_TOKEN", RUNNER_TEST_TOKEN)
    monkeypatch.setenv("RUNNER_MAX_CONCURRENT_SANDBOXES", str(max_concurrent))
    get_runner_settings.cache_clear()

    settings = RunnerSettings(
        runner_api_token=RUNNER_TEST_TOKEN,
        runner_max_concurrent_sandboxes=max_concurrent,
        runner_capability_cache_ttl_seconds=0,
    )
    runtime = DockerRunnerRuntime(settings)
    runner_app_module.set_runtime_for_testing(runtime)

    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in {"docker", "runsc"} else None,
    )

    def _fake_run(args, **kwargs):
        cmd = list(args)
        calls.append(cmd)
        if cmd[:2] == ["docker", "info"]:
            return _FakeCompletedProc(0, stdout='{"runsc":{"path":"/usr/bin/runsc"},"runc":{}}')
        if cmd[:2] == ["docker", "run"] and "--detach" not in cmd:
            # Sonda real de gVisor
            script = cmd[-1]
            marker = script.split("(")[1].split(")")[0].strip("'\"")
            return _FakeCompletedProc(0, stdout=f"{marker}\n")
        if cmd[:2] == ["docker", "inspect"] and "--format" in cmd:
            return _FakeCompletedProc(0, stdout="runsc\n")
        if cmd[:2] == ["docker", "inspect"]:
            name = cmd[-1]
            return _FakeCompletedProc(1 if name in probe_destroyed else 0, stderr="No such object")
        if cmd[:3] == ["docker", "rm", "-f"]:
            probe_destroyed.add(cmd[-1])
            return _FakeCompletedProc(0, stdout=cmd[-1])
        if cmd[:2] == ["docker", "run"] and "--detach" in cmd:
            return _FakeCompletedProc(0, stdout="container-id-123\n")
        if cmd[:3] == ["docker", "exec", "-i"]:
            return _FakeCompletedProc(0, stdout=b"", stderr=b"")
        return _FakeCompletedProc(0, stdout="ok")

    def _fake_popen(args, **kwargs):
        cmd = list(args)
        calls.append(cmd)
        if "QA_PROBE_WORKSPACE" in " ".join(cmd):
            return _FakePopen(cmd, stdout='{"booted": true, "endpoints": []}', rc=0)
        if any("slow_cancel" in part for part in cmd):
            return _FakePopen(cmd, delay=2.0, stdout="running", rc=0)
        return _FakePopen(
            cmd,
            stdout="1 passed token=ghp_1234567890abcdefghijklmnop CUSTOM_PROJ_SECRET\n",
            stderr="",
            rc=0,
        )

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fake_run)
    monkeypatch.setattr("runner.service.docker_runtime.subprocess.Popen", _fake_popen)
    return TestClient(runner_app_module.app), calls, runtime


def _valid_spec(sandbox_id: str = "qa-sep-001") -> SandboxSpec:
    return SandboxSpec(
        sandbox_id=sandbox_id,
        audit_id="audit-sep-1",
        project_id="proj-sep-1",
        image="qa-studio-runner:base",
    )


def test_runner_rejects_missing_or_invalid_bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    runner_client, _, _ = _setup_mocked_runner(monkeypatch)
    assert runner_client.get("/v1/capability").status_code == 401
    assert (
        runner_client.get("/v1/capability", headers={"Authorization": "Bearer wrong-token"}).status_code
        == 403
    )
    ok = runner_client.get(
        "/v1/capability", headers={"Authorization": f"Bearer {RUNNER_TEST_TOKEN}"}
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["runtime_detected"] is True
    assert body["runtime_registered"] is True
    assert body["runtime_tested"] is True
    assert body["ready_for_production"] is True
    assert body["ready"] is True


def test_runner_fails_closed_when_token_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RUNNER_API_TOKEN", raising=False)
    get_runner_settings.cache_clear()
    runner_client = TestClient(runner_app_module.app)
    resp = runner_client.get("/v1/capability", headers={"Authorization": "Bearer any-token"})
    assert resp.status_code == 503


def test_backend_unconfigured_runner_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RUNNER_URL", raising=False)
    monkeypatch.delenv("RUNNER_API_TOKEN", raising=False)
    from app.core.config import get_settings

    get_settings.cache_clear()
    cap = inspect_host_sandbox_capability()
    assert cap["ready"] is False
    assert cap["ready_for_production"] is False
    assert cap["runner_configured"] is False
    assert isinstance(get_default_sandbox_manager(), FailClosedSandboxManager)


def test_backend_to_runner_full_lifecycle_and_command_allowlist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runner_client, calls, _ = _setup_mocked_runner(monkeypatch)
    mgr = RemoteRunnerSandboxManager(
        runner_url="http://runner.internal",
        api_token=RUNNER_TEST_TOKEN,
        http_client=runner_client,
    )

    assert mgr.is_available() is True
    handle = mgr.create(_valid_spec("qa-sep-lifecycle"))

    # Cargar workspace real empaquetado como tar sin montar directorios del host
    (tmp_path / "app.py").write_text("def hello(): return 'ok'\n", encoding="utf-8")
    mgr.copy_dir_to_workspace(handle, str(tmp_path))

    # Comando permitido (pytest) con redacción de secretos
    res = mgr.execute(
        handle,
        ["pytest", "-q"],
        timeout_seconds=30,
        extra_secrets=("CUSTOM_PROJ_SECRET",),
    )
    assert res.exit_code == 0
    assert "ghp_1234567890" not in res.stdout_redacted
    assert "CUSTOM_PROJ_SECRET" not in res.stdout_redacted

    # Live probe se envía como job_kind='live_probe', sin código arbitrario
    probe_res = mgr.execute(
        handle,
        ["python", "-c", SANDBOX_LIVE_PROBE_SCRIPT],
        timeout_seconds=30,
    )
    assert probe_res.exit_code == 0
    assert '"booted": true' in probe_res.stdout_redacted

    # Comandos arbitrarios del usuario DEBEN ser rechazados por el runner (400)
    for forbidden_cmd in (
        ["sh", "-c", "cat /etc/passwd"],
        ["python", "-c", "import os; os.system('id')"],
        ["rm", "-rf", "/"],
        ["pytest", "../../../etc/passwd"],
        ["pytest", "-q; id"],
    ):
        with pytest.raises(SandboxPolicyViolationError):
            mgr.execute(handle, forbidden_cmd, timeout_seconds=30)

    # Consultar y cancelar trabajo asíncrono + limpieza de sandbox
    async_job = mgr.submit_job(
        handle,
        ["pytest", "-q", "-k", "slow_cancel"],
        timeout_seconds=30,
        async_mode=True,
    )
    queried = mgr.get_job(async_job["job_id"])
    assert queried["job_id"] == async_job["job_id"]
    assert queried["audit_id"] == "audit-sep-1"

    cancelled = mgr.cancel_job(async_job["job_id"])
    assert cancelled["status"] == "cancelled"
    assert any(c[:3] == ["docker", "rm", "-f"] and c[-1] == handle.sandbox_id for c in calls)


def test_runner_enforces_concurrency_limit_and_policy_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner_client, _, _ = _setup_mocked_runner(monkeypatch, max_concurrent=1)
    mgr = RemoteRunnerSandboxManager(
        runner_url="http://runner.internal",
        api_token=RUNNER_TEST_TOKEN,
        http_client=runner_client,
    )

    h1 = mgr.create(_valid_spec("qa-conc-001"))
    with pytest.raises(SandboxUnavailableError, match="429"):
        mgr.create(_valid_spec("qa-conc-002"))

    # Imagen fuera de allowlist es rechazada por el runner
    with pytest.raises(SandboxPolicyViolationError):
        mgr.create(
            SandboxSpec(
                sandbox_id="qa-bad-img",
                audit_id="a1",
                project_id="p1",
                image="alpine:latest",
            )
        )

    mgr.destroy(h1)
    h2 = mgr.create(_valid_spec("qa-conc-002"))
    mgr.destroy(h2)


def test_backend_control_plane_has_zero_direct_docker_cli_calls() -> None:
    """Garantiza estáticamente que backend/app no invoca docker run/exec/rm directamente."""
    backend_app_dir = REPO_ROOT / "backend" / "app"
    forbidden_patterns = (
        '["docker",',
        '"docker run"',
        '"docker exec"',
        '"docker rm"',
        "LinuxGVisorSandboxManager",
    )
    offenders: list[str] = []
    for py_file in backend_app_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for pat in forbidden_patterns:
            if pat in text:
                offenders.append(f"{py_file.relative_to(REPO_ROOT)} -> {pat}")
    assert not offenders, f"El backend no debe invocar Docker directamente: {offenders}"
