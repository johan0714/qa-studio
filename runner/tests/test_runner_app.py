"""Pruebas unitarias de la API interna y ciclo de vida del Runner (errores, limpieza y secretos)."""

from __future__ import annotations

import io
import subprocess
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from runner.service import app as runner_app_module
from runner.service.config import RunnerSettings, get_runner_settings
from runner.service.docker_runtime import DockerRunnerRuntime, RunnerUnavailableError
from runner.service.policy import RunnerSandboxSpec

TOKEN = "runner-unit-api-token-secret-at-least-32-chars"


class _Proc:
    def __init__(self, rc: int = 0, stdout: str | bytes = "", stderr: str | bytes = "") -> None:
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


class _PopenStub:
    def __init__(
        self,
        *,
        timeout_exc: bool = False,
        rc: int = 0,
        out: str = "ok",
        err: str = "",
        wait_timeout: bool = False,
        hang_until_killed: bool = False,
    ) -> None:
        self._timeout = timeout_exc
        self.returncode = rc
        self._out = out
        self._err = err
        self._wait_timeout = wait_timeout
        self._hang = hang_until_killed
        self._killed = False
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if (not self._killed and (self._timeout or self._hang)) else self.returncode

    def communicate(self, timeout: float | None = None):
        if self._hang:
            while not self._killed:
                time.sleep(0.01)
            return self._out, self._err
        if self._timeout and not self._killed:
            raise subprocess.TimeoutExpired(
                ["docker", "exec"], timeout or 5, output=self._out, stderr=self._err
            )
        return self._out, self._err

    def kill(self) -> None:
        self.killed = True
        self._killed = True
        self.returncode = -9

    def terminate(self) -> None:
        self.terminated = True
        if not self._wait_timeout:
            self._killed = True
            self.returncode = -15

    def wait(self, timeout: float | None = None) -> int:
        if self._wait_timeout and not self.killed:
            raise subprocess.TimeoutExpired(["docker", "exec"], timeout or 3)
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


def _setup_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    max_concurrent: int = 2,
    ready: bool = True,
    cache_ttl: int = 0,
):
    destroyed: list[str] = []
    monkeypatch.setenv("RUNNER_API_TOKEN", TOKEN)
    get_runner_settings.cache_clear()
    settings = RunnerSettings(
        runner_api_token=TOKEN,
        runner_max_concurrent_sandboxes=max_concurrent,
        runner_capability_cache_ttl_seconds=cache_ttl,
    )
    runtime = DockerRunnerRuntime(settings)
    runner_app_module.set_runtime_for_testing(runtime)

    monkeypatch.setattr(
        "runner.service.docker_runtime.platform.system", lambda: "Linux" if ready else "Windows"
    )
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
            destroyed.append(cmd[-1])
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
    return TestClient(runner_app_module.app), runtime, destroyed


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_runner_health_and_auth_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = _setup_client(monkeypatch)
    assert client.get("/health").status_code == 200
    assert client.get("/v1/capability").status_code == 401
    assert client.get("/v1/capability", headers={"Authorization": "Bearer wrong"}).status_code == 403

    monkeypatch.delenv("RUNNER_API_TOKEN", raising=False)
    get_runner_settings.cache_clear()
    assert client.get("/v1/capability", headers=_auth()).status_code == 503


def test_runner_api_sandboxes_jobs_errors_and_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    client, runtime, destroyed = _setup_client(monkeypatch, max_concurrent=1)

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

    # Create valid sandbox (201) + duplicate (503) + concurrency cap (429)
    ok = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={"sandbox_id": "qa-api-001", "audit_id": "a1", "project_id": "p1"},
    )
    assert ok.status_code == 201
    dup = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={"sandbox_id": "qa-api-001", "audit_id": "a1", "project_id": "p1"},
    )
    assert dup.status_code == 503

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
        json={
            "job_kind": "command",
            "command": ["pytest", "-q", "-k", "timeout_case"],
            "timeout_seconds": 5,
        },
    )
    assert j_to.status_code == 201 and j_to.json()["timed_out"] is True

    j_probe = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "live_probe"},
    )
    assert j_probe.status_code == 201

    # Async job + cancel + destroy + cleanup_all
    j_async = client.post(
        "/v1/sandboxes/qa-api-001/jobs",
        headers=_auth(),
        json={"job_kind": "command", "command": ["pytest", "-q"], "async_mode": True},
    )
    assert j_async.status_code == 201
    time.sleep(0.05)
    assert client.post(f"/v1/jobs/{j_async.json()['job_id']}/cancel", headers=_auth()).status_code == 200
    assert "qa-api-001" in destroyed

    assert client.delete("/v1/sandboxes/qa-api-001", headers=_auth()).status_code == 204
    runtime.cleanup_all()


def test_runner_api_returns_503_when_gvisor_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = _setup_client(monkeypatch, ready=False)
    cap = client.get("/v1/capability", headers=_auth())
    assert cap.status_code == 200 and cap.json()["ready"] is False

    create = client.post(
        "/v1/sandboxes",
        headers=_auth(),
        json={"sandbox_id": "qa-unavail", "audit_id": "a1", "project_id": "p1"},
    )
    assert create.status_code == 503


def test_runner_capability_probe_error_paths_and_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    _, runtime, _ = _setup_client(monkeypatch, cache_ttl=60)
    calls = {"info": 0}

    def _counting_run(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            calls["info"] += 1
            return _Proc(0, stdout='{"runsc":{"path":"/usr/bin/runsc"}}')
        if cmd[:2] == ["docker", "run"]:
            marker = cmd[-1].split("(")[1].split(")")[0].strip("'\"")
            return _Proc(0, stdout=f"{marker}\n")
        if cmd[:2] == ["docker", "inspect"] and "--format" in cmd:
            return _Proc(0, stdout="runsc\n")
        if cmd[:2] == ["docker", "inspect"]:
            return _Proc(1)
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _counting_run)
    first = runtime.inspect_capability(force_refresh=True)
    second = runtime.inspect_capability(force_refresh=False)
    assert first["ready"] is True and second["ready"] is True
    assert calls["info"] == 1  # Hit de caché dentro del TTL

    # Daemon inaccesible (OSError) y salida no-cero y JSON inválido
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(OSError("socket denied")),
    )
    assert runtime.inspect_capability(force_refresh=True)["ready"] is False

    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda *a, **k: _Proc(1, stderr="daemon stopped"),
    )
    assert runtime.inspect_capability(force_refresh=True)["ready"] is False

    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda *a, **k: _Proc(0, stdout="not-json"),
    )
    assert runtime.inspect_capability(force_refresh=True)["runtime_registered"] is False

    # Fallo en probe run, runtime incorrecto, huérfano y timeout en probe
    def _bad_probe(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{}}')
        if cmd[:2] == ["docker", "run"]:
            return _Proc(125, stderr="runsc error token=ghp_1234567890abcdefghijklmnop")
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _bad_probe)
    bad_cap = runtime.inspect_capability(force_refresh=True)
    assert bad_cap["ready"] is False
    assert "ghp_1234567890" not in bad_cap["reason"]

    def _timeout_probe(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{}}')
        if cmd[:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd, 25)
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _timeout_probe)
    assert runtime.inspect_capability(force_refresh=True)["ready"] is False

    # Sin binario docker
    monkeypatch.setattr("runner.service.docker_runtime.shutil.which", lambda _: None)
    assert runtime.inspect_capability(force_refresh=True)["docker_cli_present"] is False


def test_runner_container_cleanup_on_create_upload_job_and_cancel_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, runtime, destroyed = _setup_client(monkeypatch, max_concurrent=2)
    spec = RunnerSandboxSpec(
        sandbox_id="qa-err-001",
        audit_id="a-err",
        project_id="p-err",
        image="qa-studio-runner:base",
    )

    # 1. Fallo al crear contenedor (returncode != 0) libera ranura, destruye y redacta secretos
    monkeypatch.setattr(runtime, "inspect_capability", lambda force_refresh=False: {"ready": True, "reason": "ok"})
    rm_calls: list[str] = []

    def _fail_create(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "run"]:
            return _Proc(125, stderr="boom SECRET=TOP_SECRET_VALUE_999")
        if cmd[:3] == ["docker", "rm", "-f"]:
            rm_calls.append(cmd[-1])
            return _Proc(0)
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fail_create)
    with pytest.raises(RunnerUnavailableError) as exc_info:
        runtime.create_sandbox(spec)
    assert "TOP_SECRET_VALUE_999" not in str(exc_info.value)
    assert "qa-err-001" in rm_calls
    assert "qa-err-001" not in runtime._sandboxes

    # 2. Fallo OSError en create_sandbox también limpia ranura e invoca rm
    def _oserr_create(args, **kw):
        if list(args)[:2] == ["docker", "run"]:
            raise OSError("docker binary unavailable")
        rm_calls.append(list(args)[-1])
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _oserr_create)
    with pytest.raises(RunnerUnavailableError):
        runtime.create_sandbox(spec)
    assert "qa-err-001" not in runtime._sandboxes

    # 3. Crear sandbox exitosamente, luego fallo en upload_workspace_tar (rc != 0 y OSError)
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda args, **kw: _Proc(0, stdout="cid\n")
        if list(args)[:2] == ["docker", "run"]
        else _Proc(1, stderr=b"tar failed Authorization: Bearer supersecretjwttoken123456"),
    )
    runtime.create_sandbox(spec)
    up_err = client.post(
        "/v1/sandboxes/qa-err-001/workspace",
        headers=_auth(),
        content=_make_tar({"a.py": "x=1\n"}),
    )
    assert up_err.status_code == 503
    assert "supersecretjwttoken123456" not in up_err.text

    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda args, **kw: (_ for _ in ()).throw(OSError("pipe closed")),
    )
    with pytest.raises(RunnerUnavailableError):
        runtime.upload_workspace_tar("qa-err-001", _make_tar({"a.py": "x=1\n"}))

    # 4. Popen lanza OSError -> job falla de forma limpia y redacta secretos
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.Popen",
        lambda *a, **k: (_ for _ in ()).throw(OSError("exec failed password=MyLeakPassword123")),
    )
    job_oserr = runtime.create_and_run_job(
        sandbox_id="qa-err-001",
        job_kind="command",
        command=["pytest", "-q"],
        timeout_seconds=10,
    )
    assert job_oserr.status == "failed"
    assert job_oserr.exit_code == 1
    assert "MyLeakPassword123" not in job_oserr.stderr_redacted

    # 5. Cancelar proceso en ejecución que ignora terminate() -> escala a kill() y destruye sandbox
    hanging_stub = _PopenStub(hang_until_killed=True, wait_timeout=True)
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.Popen",
        lambda *a, **k: hanging_stub,
    )
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda args, **kw: (destroyed.append(list(args)[-1]), _Proc(0))[1],
    )
    hanging_job = runtime.create_and_run_job(
        sandbox_id="qa-err-001",
        job_kind="command",
        command=["pytest", "-q"],
        timeout_seconds=30,
        async_mode=True,
    )
    time.sleep(0.05)
    cancelled = runtime.cancel_job(hanging_job.job_id)
    assert cancelled.status == "cancelled"
    assert hanging_stub.terminated is True
    assert hanging_stub.killed is True
    assert "qa-err-001" in destroyed

    # 6. cleanup_all destruye múltiples sandboxes aunque docker rm lance OSError
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda args, **kw: _Proc(0, stdout="cid\n")
        if list(args)[:2] == ["docker", "run"]
        else (_ for _ in ()).throw(OSError("rm transient error")),
    )
    runtime.create_sandbox(
        RunnerSandboxSpec(
            sandbox_id="qa-clean-1", audit_id="a1", project_id="p1", image="qa-studio-runner:base"
        )
    )
    runtime.create_sandbox(
        RunnerSandboxSpec(
            sandbox_id="qa-clean-2", audit_id="a2", project_id="p2", image="qa-studio-runner:base"
        )
    )
    runtime.cleanup_all()
    assert runtime._sandboxes == {}
