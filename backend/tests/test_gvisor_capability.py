"""Pruebas de Fase 4: Verificación real de gVisor (runsc) con estados diferenciados y fail-closed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from runner.service.config import RunnerSettings
from runner.service.docker_runtime import DockerRunnerRuntime, RunnerUnavailableError
from runner.service.policy import RunnerSandboxSpec


class _Proc:
    def __init__(self, rc: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def _runtime() -> DockerRunnerRuntime:
    return DockerRunnerRuntime(
        RunnerSettings(
            runner_api_token="test-gvisor-capability-token-at-least-32-chars",
            runner_capability_cache_ttl_seconds=0,
        )
    )


def _spec() -> RunnerSandboxSpec:
    return RunnerSandboxSpec(
        sandbox_id="qa-gvisor-probe-test",
        audit_id="audit-gv-1",
        project_id="proj-gv-1",
        image="qa-studio-runner:base",
    )


def test_gvisor_capability_non_linux_is_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Windows")
    cap = _runtime().inspect_capability(force_refresh=True)
    assert cap["runtime_detected"] is False
    assert cap["runtime_registered"] is False
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False


def test_gvisor_capability_linux_without_docker_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr("runner.service.docker_runtime.shutil.which", lambda _: None)
    cap = _runtime().inspect_capability(force_refresh=True)
    assert cap["docker_cli_present"] is False
    assert cap["runtime_detected"] is False
    assert cap["runtime_registered"] is False
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False


def test_gvisor_capability_runsc_binary_present_but_daemon_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existir el binario runsc NO es suficiente si el daemon Docker no responde."""
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: f"/usr/bin/{n}" if n in {"docker", "runsc"} else None,
    )
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda args, **kw: _Proc(1, stderr="Cannot connect to the Docker daemon"),
    )
    cap = _runtime().inspect_capability(force_refresh=True)
    assert cap["runtime_detected"] is True
    assert cap["docker_daemon_reachable"] is False
    assert cap["runtime_registered"] is False
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False


def test_gvisor_capability_runsc_present_but_not_registered_in_docker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existir el binario runsc NO basta si Docker no lo tiene registrado en `docker info`."""
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: f"/usr/bin/{n}" if n in {"docker", "runsc"} else None,
    )
    monkeypatch.setattr(
        "runner.service.docker_runtime.subprocess.run",
        lambda args, **kw: _Proc(0, stdout='{"runc":{"path":"runc"}}'),
    )
    rt = _runtime()
    cap = rt.inspect_capability(force_refresh=True)
    assert cap["runtime_detected"] is True
    assert cap["docker_daemon_reachable"] is True
    assert cap["runtime_registered"] is False
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False
    with pytest.raises(RunnerUnavailableError):
        rt.create_sandbox(_spec())


def test_gvisor_capability_registered_but_container_execution_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si --runtime=runsc está registrado pero falla al arrancar un contenedor, NO está listo."""
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: f"/usr/bin/{n}" if n in {"docker", "runsc"} else None,
    )

    def _fake_run(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{"path":"/usr/bin/runsc"}}')
        if cmd[:2] == ["docker", "run"]:
            return _Proc(125, stderr="runsc failed: platform kvm unavailable")
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fake_run)
    rt = _runtime()
    cap = rt.inspect_capability(force_refresh=True)
    assert cap["runtime_detected"] is True
    assert cap["runtime_registered"] is True
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False
    with pytest.raises(RunnerUnavailableError):
        rt.create_sandbox(_spec())


def test_gvisor_capability_rejects_wrong_actual_runtime_from_inspect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si docker inspect revela que el contenedor corrió bajo runc en lugar de runsc, bloquea."""
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: f"/usr/bin/{n}" if n in {"docker", "runsc"} else None,
    )

    def _fake_run(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{},"runc":{}}')
        if cmd[:2] == ["docker", "run"]:
            marker = cmd[-1].split("(")[1].split(")")[0].strip("'\"")
            return _Proc(0, stdout=f"{marker}\n")
        if cmd[:2] == ["docker", "inspect"] and "--format" in cmd:
            return _Proc(0, stdout="runc\n")
        if cmd[:2] == ["docker", "inspect"]:
            return _Proc(1, stderr="No such object")
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fake_run)
    cap = _runtime().inspect_capability(force_refresh=True)
    assert cap["runtime_registered"] is True
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False


def test_gvisor_capability_rejects_leftover_orphan_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si el contenedor de verificación no desaparece tras rm -f, no se declara listo."""
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: f"/usr/bin/{n}" if n in {"docker", "runsc"} else None,
    )

    def _fake_run(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{}}')
        if cmd[:2] == ["docker", "run"]:
            marker = cmd[-1].split("(")[1].split(")")[0].strip("'\"")
            return _Proc(0, stdout=f"{marker}\n")
        if cmd[:2] == ["docker", "inspect"] and "--format" in cmd:
            return _Proc(0, stdout="runsc\n")
        if cmd[:2] == ["docker", "inspect"]:
            # Simula que el contenedor huérfano sigue existiendo
            return _Proc(0, stdout='[{"Id":"still-there"}]')
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fake_run)
    cap = _runtime().inspect_capability(force_refresh=True)
    assert cap["runtime_tested"] is False
    assert cap["ready_for_production"] is False
    assert cap["ready"] is False


def test_gvisor_capability_ready_when_containerized_runner_passes_full_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """En runner containerizado (sin binario runsc local), pasa si dockerd registra y ejecuta runsc."""
    destroyed: set[str] = set()
    monkeypatch.setattr("runner.service.docker_runtime.platform.system", lambda: "Linux")
    # Solo docker CLI dentro del contenedor runner; runsc reside en el host del daemon Docker
    monkeypatch.setattr(
        "runner.service.docker_runtime.shutil.which",
        lambda n: "/usr/bin/docker" if n == "docker" else None,
    )

    def _fake_run(args, **kw):
        cmd = list(args)
        if cmd[:2] == ["docker", "info"]:
            return _Proc(0, stdout='{"runsc":{"path":"/usr/bin/runsc"}}')
        if cmd[:2] == ["docker", "run"]:
            assert "--runtime" in cmd and "runsc" in cmd
            assert "--cap-drop" in cmd and "ALL" in cmd
            assert "--read-only" in cmd
            assert "--network" in cmd and "none" in cmd
            marker = cmd[-1].split("(")[1].split(")")[0].strip("'\"")
            return _Proc(0, stdout=f"{marker}\n")
        if cmd[:2] == ["docker", "inspect"] and "--format" in cmd:
            return _Proc(0, stdout="runsc\n")
        if cmd[:3] == ["docker", "rm", "-f"]:
            destroyed.add(cmd[-1])
            return _Proc(0)
        if cmd[:2] == ["docker", "inspect"]:
            return _Proc(1 if cmd[-1] in destroyed else 0)
        return _Proc(0)

    monkeypatch.setattr("runner.service.docker_runtime.subprocess.run", _fake_run)
    cap = _runtime().inspect_capability(force_refresh=True)
    assert cap["runtime_detected"] is True
    assert cap["runtime_registered"] is True
    assert cap["runtime_tested"] is True
    assert cap["ready_for_production"] is True
    assert cap["ready"] is True
