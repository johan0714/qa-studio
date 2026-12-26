"""Gestor de sandbox del plano de control (Control Plane) de QA Studio.

Este módulo NUNCA ejecuta `docker` ni accede a `/var/run/docker.sock`.
Toda operación de ejecución aislada se delega vía HTTP autenticado al servicio Runner
independiente (`RemoteRunnerSandboxManager`), manteniéndose fail-closed cuando el
runner no está configurado o no supera la verificación real de gVisor.
"""

from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings
from app.modules.sandbox.client import (
    RemoteRunnerSandboxManager,
    build_unconfigured_capability,
)
from app.modules.sandbox.policy import SandboxSpec, validate_sandbox_spec


class SandboxUnavailableError(RuntimeError):
    """Se lanza cuando no hay un servicio Runner aislado listo con gVisor verificado."""


@dataclass(frozen=True)
class SandboxHandle:
    sandbox_id: str
    audit_id: str
    runtime: str


@dataclass(frozen=True)
class SandboxExecResult:
    exit_code: int
    stdout_redacted: str
    stderr_redacted: str
    duration_ms: int
    timed_out: bool = False


class SandboxManager(Protocol):
    def is_available(self) -> bool: ...

    def create(self, spec: SandboxSpec) -> SandboxHandle: ...

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None: ...

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult: ...

    def destroy(self, handle: SandboxHandle) -> None: ...


def inspect_host_sandbox_capability(*, force_refresh: bool = False) -> dict:
    """Consulta la capacidad real del servicio Runner aislado (el backend no usa Docker local)."""
    settings = get_settings()
    if not settings.runner_url:
        return build_unconfigured_capability(
            "RUNNER_URL no configurado: el plano de control no invoca Docker directamente "
            "y permanece fail-closed según la Sección 13.",
            runner_configured=False,
        )
    client = RemoteRunnerSandboxManager()
    return client.inspect_capability(force_refresh=force_refresh)


class FailClosedSandboxManager:
    """Implementación segura por defecto cuando no existe un servicio Runner aislado listo."""

    def is_available(self) -> bool:
        return bool(inspect_host_sandbox_capability()["ready"])

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        validate_sandbox_spec(spec)
        if not self.is_available():
            raise SandboxUnavailableError(
                "No se puede ejecutar código de terceros sin el servicio Runner aislado "
                "con gVisor verificado."
            )
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        raise SandboxUnavailableError(
            "No se puede copiar código al workspace sin el servicio Runner aislado."
        )

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        raise SandboxUnavailableError(
            "La ejecución de comandos requiere el servicio Runner aislado autenticado."
        )

    def destroy(self, handle: SandboxHandle) -> None:
        return None


def get_default_sandbox_manager() -> SandboxManager:
    """Devuelve RemoteRunnerSandboxManager cuando el servicio Runner está listo; si no, FailClosed."""
    settings = get_settings()
    if (
        settings.runner_url
        and settings.runner_api_token
        and inspect_host_sandbox_capability()["ready"]
    ):
        return RemoteRunnerSandboxManager()
    return FailClosedSandboxManager()
