"""Pruebas unitarias de la API interna y runtime del Runner (cobertura completa sin requerir gVisor)."""

from __future__ import annotations

import io
import subprocess
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from runner.service import app as runner_app_module
from runner.service.config import RunnerSettings, get_runner_settings
from runner.service.docker_runtime import DockerRunnerRuntime

TOKEN = "runner-unit-api-token-secret-at-least-32-chars"


class _Proc:
    def __init__(self, rc: int = 0, stdout: str | bytes = "", stderr: str | bytes = "") -> None:
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


class _PopenStub:
    def __init__(self, *, timeout_exc: bool = False, rc: int = 0, out: str = "ok", err: str = "") -> None:
        self._timeout = timeout_exc
        self.returncode = rc
        self._out = out
        self._err = err
        self._killed = False

    def poll(self):
        return None if not self._killed and self._timeout else self.returncode

    def communicate(self, timeout: float | None = None):
        if self._timeout and not self._killed:
            raise subprocess.TimeoutExpired(["docker", "exec"], timeout or 5, output=self._out, stderr=self._err)
        return self._out, self._err

    def kill(self) -> None:
        self._killed = True
        self.returncode = -9

    def terminate(self) -> None:
        self._killed = True
        self.returncode = -15

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode


def _make_tar(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for path, content in files.items():
            raw = content.encode("utf-8")
            info = tarfile.TarInfo(path)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def _setup_client(monkeypatch: pytest.MonkeyPatch, *, max_concurrent: int = 2, ready: bool = True):
    destroyed: set[str] = set()
    monkeypatch.setenv("RUNNER_API_TOKEN", TOKEN)
    get_runner_settings.cache_clear()
    settings = RunnerSettings(
        runner_api_token=TOKEN,
        runner_max_concurrent_sandboxes=max_concurrent,
        runner_capability_cache_ttl_seconds=0,
    )
    runtime = DockerRunnerRuntime(settings)
    runner_app_module.set_runtime_for_testing(runtime)

    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux" if ready else "Windows")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: f"/usr/bin/{n}" if (ready and n in {"docker", "runsc"}) else None,
    )

    def _fake_run(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{"path":"/usr/bin/runsc"}}')
        if cmd[:2] == ["docker", "run"] and "--detach" not in cmd:
            marker = cmd[-1].split("(")[1].split(")")[0].strip("'\"")
            return _Proc(0, stdout=f"{marker}\n")
        if cmd[:2] == ["docker", "inspect"] and "--format" in cmd:
            return _Proc(0, stdout="runsc\n")
        if cmd[:3] == ["docker", "rm", "-f"]:
            destroyed.add(cmd[-1])
            return _Proc(0)
        if cmd[:2] == ["docker", "inspect"]:
            return _Proc(1 if cmd[-1] in destroyed else 0)
        if cmd[:3] == ["docker", "exec", "-i"]:
            return _Proc(0, stdout=b"", stderr=b"")
        return _Proc(0, stdout="cid-123\n")

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fake_run)
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.Popen",
        lambda args, **kw: _PopenStub(
            timeout_exc="timeout_case" in " ".join(args),
            rc=1 if "fail_case" in " ".join(args) else 0,
            out="stdout-ok",
            err="stderr-note",
        ),
    )
    return TestClient(runner_app_module.app), runtime


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_runner_health_and_auth_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _setup_client(monkeypatch)
    assert client.get("/health").status_code == 200
    assert client.get("/v1/capability").status_code == 401
    assert client.get("/v1/capability", headers={"Authorization": "Bearer wrong"}).status_code == 403

    monkeypatch.delenv("RUNNER_API_TOKEN", raising=False)
    get_runner_settings.cache_clear()
    assert client.get("/v1/capability", headers=_auth()).status_code == 503


def test_runner_api_sandboxes_jobs_errors_and_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    client, runtime = _setup_client(monkeypatch, max_concurrent=1)

    # Not found paths
    assert client.get("/v1/jobs/missing", headers=_auth()).status_code == 404
    assert client.post("/v1/jobs/missing/cancel", headers=_auth()).status_code == 404
    assert (
        client.post(
            "/v1/sandboxes/missing/workspace",
            headers=_auth(),
            content=_make_tar({"a.py": "x=1"}),
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/v1/sandboxes/missing/jobs",
            headers=_auth(),
            json={"job_kind": "command", "command": ["pytest", "-q"]},
        ).status_code
        == 404
    )

    # Policy rejection on create (400)
    bad = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={
            "sandbox_id": "qa-bad-pol",
            "audit_id": "a1",
            "project_id": "p1",
            "privileged": True,
        },
    )
    assert bad.status_code == 400

    # Create valid sandbox (201) + concurrency cap (429)
    ok = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={"sandbox_id": "qa-api-001", "audit_id": "a1", "project_id": "p1"},
    )
    assert ok.status_code == 201
    cap_hit = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={"sandbox_id": "qa-api-002", "audit_id": "a2", "project_id": "p2"},
    )
    assert cap_hit.status_code == 429

    # Bad tar -> 400; good tar -> 200
    assert (
        client.post("/v1/sandboxes/qa-api-001/workspace", headers=_auth(), content=b"").status_code
        == 400
    )
    assert (
        client.post(
            "/v1/sandboxes/qa-api-001/workspace",
            headers=_auth(),
            content=_make_tar({"tests/test_ok.py": "def test_ok(): assert True\n"}),
        ).status_code
        == 200
    )

    # Disallowed command -> 400
    assert (
        client.post(
            "/v1/sandboxes/qa-api-001/jobs",
            headers=_auth(),
            json={"job_kind": "command", "command": ["sh", "-c", "id"]},
        ).status_code
        == 400
    )

    # Allowed command (completed), failed command, timed-out command, live_probe
    j_ok = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "command", "command": ["pytest", "-q"]},
    )
    assert j_ok.status_code == 201 and j_ok.json()["status"] == "completed"
    assert client.get(f"/v1/jobs/{j_ok.json()['job_id']}", headers=_auth()).status_code == 200

    j_fail = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "command", "command": ["pytest", "-q", "-k", "fail_case"]},
    )
    assert j_fail.status_code == 201 and j_fail.json()["status"] == "failed"

    j_to = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "command", "command": ["pytest", "-q", "-k", "timeout_case"], "timeout_seconds": 5},
    )
    assert j_to.status_code == 201 and j_to.json()["timed_out"] is True

    j_probe = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "live_probe"},
    )
    assert j_probe.status_code == 201

    # Async job + cancel + cleanup_all
    j_async = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "command", "command": ["pytest", "-q"], "async_mode": True},
    )
    assert j_async.status_code == 201
    time.sleep(0.05)
    assert client.post(f"/v1/jobs/{j_async.json()['job_id']}/cancel", headers=_auth()).status_code == 200

    # Destroy idempotente y cleanup_all
    assert client.delete("/v1/sandboxes/qa-api-001", headers=_auth()).status_code == 204
    runtime.cleanup_all()


def test_runner_api_returns_503_when_gvisor_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _setup_client(monkeypatch, ready=False)
    cap = client.get("/v1/capability", headers=_auth())
    assert cap.status_code == 200 and cap.json()["ready"] is False

    create = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={"sandbox_id": "qa-unavail", "audit_id": "a1", "project_id": "p1"},
    )
    assert create.status_code == 503
