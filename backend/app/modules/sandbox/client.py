"""Cliente HTTP autenticado del Backend (Control Plane) hacia el Runner independiente (Data Plane).

El backend de QA Studio nunca invoca `docker` ni monta `/var/run/docker.sock`.
Toda operación de ejecución aislada se delega por HTTP autenticado al servicio Runner.
"""

from __future__ import annotations

import io
import logging
import tarfile
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from app.core.config import get_settings
from app.modules.engine.runtime_prober import SANDBOX_LIVE_PROBE_SCRIPT
from app.modules.sandbox.policy import (
    SandboxPolicyViolationError,
    SandboxSpec,
    validate_sandbox_spec,
)
from app.modules.sandbox.redaction import redact_secrets

if TYPE_CHECKING:
    from app.modules.sandbox.manager import SandboxExecResult, SandboxHandle

logger = logging.getLogger("qa_studio.sandbox.client")


def build_unconfigured_capability(reason: str, *, runner_configured: bool = False) -> dict:
    """Estructura fail-closed coherente con los 4 estados reales de gVisor."""
    settings = get_settings()
    return {
        "host_os": "remote-runner",
        "configured_runtime": settings.sandbox_runtime,
        "runner_configured": runner_configured,
        "runner_reachable": False,
        "docker_cli_present": False,
        "docker_daemon_reachable": False,
        "runsc_present": False,
        "runtime_detected": False,
        "runtime_registered": False,
        "runtime_tested": False,
        "ready_for_production": False,
        "allow_unsandboxed_dev_runner": settings.allow_unsandboxed_dev_runner,
        "ready": False,
        "reason": reason,
    }


def _pack_directory_to_tar_bytes(local_dir: str) -> bytes:
    """Empaqueta un directorio local en un archivo tar en memoria sin symlinks peligrosos."""
    base = Path(local_dir)
    if not base.is_dir():
        raise ValueError(f"Directorio de workspace inexistente: {local_dir}")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for item in sorted(base.rglob("*")):
            if item.is_symlink():
                continue
            rel = item.relative_to(base)
            if ".git" in rel.parts:
                continue
            if item.is_file() or item.is_dir():
                tf.add(item, arcname=rel.as_posix(), recursive=False)
    return buf.getvalue()


class RemoteRunnerSandboxManager:
    """Implementación de SandboxManager que delega toda ejecución al servicio Runner autenticado."""

    def __init__(
        self,
        *,
        runner_url: str | None = None,
        api_token: str | None = None,
        timeout_seconds: int | None = None,
        verify_tls: bool | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        settings = get_settings()
        self._runner_url = (runner_url if runner_url is not None else settings.runner_url).rstrip("/")
        self._api_token = api_token if api_token is not None else settings.runner_api_token
        self._timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.runner_timeout_seconds
        )
        self._verify_tls = verify_tls if verify_tls is not None else settings.runner_verify_tls
        self._http_client = http_client

    @property
    def is_configured(self) -> bool:
        return bool((self._runner_url or self._http_client is not None) and self._api_token)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_token}"}

    def _redact(self, text: str, extra: tuple[str, ...] = ()) -> str:
        secrets_tuple = (self._api_token, *extra) if self._api_token else extra
        return redact_secrets(text, extra_secrets=secrets_tuple)

    def _request(
        self,
        method: str,
        path: str,
        *,
        timeout: float | None = None,
        json_body: dict | None = None,
        content: bytes | None = None,
        params: dict | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        headers = self._headers()
        if extra_headers:
            headers.update(extra_headers)
        req_timeout = timeout or float(self._timeout_seconds)

        if self._http_client is not None:
            return self._http_client.request(
                method,
                path,
                headers=headers,
                json=json_body,
                content=content,
                params=params,
            )

        url = f"{self._runner_url}{path}"
        with httpx.Client(verify=self._verify_tls, timeout=req_timeout) as client:
            return client.request(
                method,
                url,
                headers=headers,
                json=json_body,
                content=content,
                params=params,
            )

    def inspect_capability(self, *, force_refresh: bool = False) -> dict:
        """Consulta la verificación real de gVisor expuesta por el servicio Runner."""
        settings = get_settings()
        if not self._runner_url and self._http_client is None:
            return build_unconfigured_capability(
                "RUNNER_URL no configurado: el backend permanece fail-closed y nunca ejecuta Docker directamente.",
                runner_configured=False,
            )
        if not self._api_token:
            return build_unconfigured_capability(
                "RUNNER_API_TOKEN no configurado: la comunicación con el runner debe estar autenticada.",
                runner_configured=False,
            )

        try:
            resp = self._request(
                "GET",
                "/v1/capability",
                params={"force_refresh": "true"} if force_refresh else None,
                timeout=35.0,
            )
        except httpx.HTTPError as exc:
            return build_unconfigured_capability(
                f"No se pudo conectar con el servicio Runner aislado: {self._redact(str(exc))[:240]}",
                runner_configured=True,
            )

        if resp.status_code != 200:
            detail = self._redact(resp.text[:240])
            return build_unconfigured_capability(
                f"El servicio Runner rechazó la consulta de capacidad (HTTP {resp.status_code}): {detail}",
                runner_configured=True,
            )

        data = resp.json()
        return {
            "host_os": data.get("host_os", "remote-runner"),
            "configured_runtime": data.get("configured_runtime", settings.sandbox_runtime),
            "runner_configured": True,
            "runner_reachable": True,
            "docker_cli_present": bool(data.get("docker_cli_present", False)),
            "docker_daemon_reachable": bool(data.get("docker_daemon_reachable", False)),
            "runsc_present": bool(data.get("runsc_present", False)),
            "runtime_detected": bool(data.get("runtime_detected", False)),
            "runtime_registered": bool(data.get("runtime_registered", False)),
            "runtime_tested": bool(data.get("runtime_tested", False)),
            "ready_for_production": bool(data.get("ready_for_production", False)),
            "allow_unsandboxed_dev_runner": settings.allow_unsandboxed_dev_runner,
            "ready": bool(data.get("ready", False)) and bool(data.get("ready_for_production", False)),
            "reason": str(data.get("reason", "")),
            "checked_at": data.get("checked_at"),
        }

    def is_available(self) -> bool:
        return bool(self.inspect_capability().get("ready"))

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        from app.modules.sandbox.manager import SandboxHandle, SandboxUnavailableError

        validate_sandbox_spec(spec)
        if not self.is_configured:
            raise SandboxUnavailableError(
                "No se puede crear sandbox: el servicio Runner aislado no está configurado."
            )

        payload = {
            "sandbox_id": spec.sandbox_id,
            "audit_id": spec.audit_id,
            "project_id": spec.project_id,
            "image": spec.image,
            "runtime": spec.runtime,
            "uid": spec.uid,
            "gid": spec.gid,
            "privileged": spec.privileged,
            "read_only_rootfs": spec.read_only_rootfs,
            "drop_all_caps": spec.drop_all_caps,
            "no_new_privileges": spec.no_new_privileges,
            "mounts": list(spec.mounts),
            "env": dict(spec.env),
            "limits": {
                "cpu_limit": spec.limits.cpu_limit,
                "memory_mb": spec.limits.memory_mb,
                "pids_limit": spec.limits.pids_limit,
                "disk_mb": spec.limits.disk_mb,
                "timeout_seconds": spec.limits.timeout_seconds,
            },
            "network": {
                "mode": spec.network.mode,
                "allowed_cidrs": list(spec.network.allowed_cidrs),
                "block_internal_networks": spec.network.block_internal_networks,
            },
        }
        try:
            resp = self._request("POST", "/v1/sandboxes", json_body=payload, timeout=45.0)
        except httpx.HTTPError as exc:
            raise SandboxUnavailableError(
                f"Error de conexión con el servicio Runner: {self._redact(str(exc))[:240]}"
            ) from exc

        if resp.status_code == 400:
            raise SandboxPolicyViolationError(resp.json().get("detail", "Política de sandbox rechazada."))
        if resp.status_code != 201:
            detail = self._redact(resp.text[:300])
            raise SandboxUnavailableError(
                f"El servicio Runner rechazó la creación del sandbox (HTTP {resp.status_code}): {detail}"
            )
        body = resp.json()
        return SandboxHandle(
            sandbox_id=body["sandbox_id"],
            audit_id=body["audit_id"],
            runtime=body["runtime"],
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        from app.modules.sandbox.manager import SandboxUnavailableError

        tar_bytes = _pack_directory_to_tar_bytes(local_dir)
        try:
            resp = self._request(
                "POST",
                f"/v1/sandboxes/{handle.sandbox_id}/workspace",
                content=tar_bytes,
                extra_headers={"Content-Type": "application/x-tar"},
                timeout=90.0,
            )
        except httpx.HTTPError as exc:
            raise SandboxUnavailableError(
                f"Error enviando código al runner aislado: {self._redact(str(exc))[:240]}"
            ) from exc

        if resp.status_code != 200:
            detail = self._redact(resp.text[:300])
            raise SandboxUnavailableError(
                f"El runner no pudo cargar el workspace aislado (HTTP {resp.status_code}): {detail}"
            )

    def submit_job(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        *,
        extra_secrets: tuple[str, ...] = (),
        async_mode: bool = False,
    ) -> dict:
        from app.modules.sandbox.manager import SandboxUnavailableError

        if not command:
            raise ValueError("El comando a ejecutar en sandbox no puede estar vacío.")

        if command == ["python", "-c", SANDBOX_LIVE_PROBE_SCRIPT]:
            payload = {
                "job_kind": "live_probe",
                "command": [],
                "timeout_seconds": max(5, timeout_seconds),
                "extra_secrets": list(extra_secrets),
                "async_mode": async_mode,
            }
        else:
            payload = {
                "job_kind": "command",
                "command": list(command),
                "timeout_seconds": max(5, timeout_seconds),
                "extra_secrets": list(extra_secrets),
                "async_mode": async_mode,
            }

        http_timeout = float(max(30, timeout_seconds + 30)) if not async_mode else 30.0
        try:
            resp = self._request(
                "POST",
                f"/v1/sandboxes/{handle.sandbox_id}/jobs",
                json_body=payload,
                timeout=http_timeout,
            )
        except httpx.HTTPError as exc:
            raise SandboxUnavailableError(
                f"Error ejecutando trabajo en runner aislado: {self._redact(str(exc))[:240]}"
            ) from exc

        if resp.status_code == 400:
            raise SandboxPolicyViolationError(resp.json().get("detail", "Comando rechazado por el runner."))
        if resp.status_code != 201:
            detail = self._redact(resp.text[:300])
            raise SandboxUnavailableError(
                f"Error del runner al ejecutar trabajo (HTTP {resp.status_code}): {detail}"
            )
        return resp.json()

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        from app.modules.sandbox.manager import SandboxExecResult

        data = self.submit_job(
            handle=handle,
            command=command,
            timeout_seconds=timeout_seconds,
            extra_secrets=extra_secrets,
            async_mode=False,
        )
        return SandboxExecResult(
            exit_code=int(data["exit_code"]) if data.get("exit_code") is not None else 1,
            stdout_redacted=self._redact(str(data.get("stdout_redacted") or ""), extra_secrets),
            stderr_redacted=self._redact(str(data.get("stderr_redacted") or ""), extra_secrets),
            duration_ms=int(data.get("duration_ms") or 0),
            timed_out=bool(data.get("timed_out", False)),
        )

    def get_job(self, job_id: str) -> dict:
        from app.modules.sandbox.manager import SandboxUnavailableError

        try:
            resp = self._request("GET", f"/v1/jobs/{job_id}", timeout=20.0)
        except httpx.HTTPError as exc:
            raise SandboxUnavailableError(
                f"Error consultando trabajo en runner: {self._redact(str(exc))[:240]}"
            ) from exc
        if resp.status_code != 200:
            raise SandboxUnavailableError(
                f"No se pudo consultar el trabajo '{job_id}' (HTTP {resp.status_code})."
            )
        return resp.json()

    def cancel_job(self, job_id: str) -> dict:
        from app.modules.sandbox.manager import SandboxUnavailableError

        try:
            resp = self._request("POST", f"/v1/jobs/{job_id}/cancel", timeout=30.0)
        except httpx.HTTPError as exc:
            raise SandboxUnavailableError(
                f"Error cancelando trabajo en runner: {self._redact(str(exc))[:240]}"
            ) from exc
        if resp.status_code != 200:
            raise SandboxUnavailableError(
                f"No se pudo cancelar el trabajo '{job_id}' (HTTP {resp.status_code})."
            )
        return resp.json()

    def destroy(self, handle: SandboxHandle) -> None:
        if not self.is_configured:
            return
        try:
            self._request("DELETE", f"/v1/sandboxes/{handle.sandbox_id}", timeout=30.0)
        except httpx.HTTPError:
            logger.warning("No se pudo destruir el sandbox remoto '%s'.", handle.sandbox_id)
