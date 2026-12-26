import io
import platform
import shutil
import subprocess
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings
from app.modules.sandbox.policy import SandboxSpec, validate_sandbox_spec
from app.modules.sandbox.redaction import redact_secrets


class SandboxUnavailableError(RuntimeError):
    """Se lanza cuando no hay un runtime Linux aislado disponible (fail-closed)."""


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


def build_docker_run_args(spec: SandboxSpec) -> list[str]:
    """Construye la lista segura de argumentos para ejecutar un sandbox con gVisor en Linux."""
    validate_sandbox_spec(spec)
    runtime_flag = "runsc" if spec.runtime == "gvisor" else spec.runtime
    tmp_size = max(64, min(spec.limits.disk_mb, 2048))
    network_arg = "none" if spec.network.mode == "none" else f"qa-egress-{spec.sandbox_id}"

    args = [
        "docker",
        "run",
        "--detach",
        "--rm",
        "--name",
        spec.sandbox_id,
        "--runtime",
        runtime_flag,
        "--user",
        f"{spec.uid}:{spec.gid}",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--read-only",
        "--tmpfs",
        f"/tmp:rw,noexec,nosuid,size={min(tmp_size, 512)}m,uid={spec.uid},gid={spec.gid}",
        "--tmpfs",
        f"/workspace:rw,nosuid,size={tmp_size}m,uid={spec.uid},gid={spec.gid}",
        "--cpus",
        str(spec.limits.cpu_limit),
        "--memory",
        f"{spec.limits.memory_mb}m",
        "--memory-swap",
        f"{spec.limits.memory_mb}m",
        "--pids-limit",
        str(spec.limits.pids_limit),
        "--network",
        network_arg,
        "--label",
        f"qa_studio.audit_id={spec.audit_id}",
        "--label",
        f"qa_studio.project_id={spec.project_id}",
    ]
    for mount in spec.mounts:
        args.extend(["--volume", mount])
    for key, value in spec.env.items():
        args.extend(["--env", f"{key}={value}"])
    args.append(spec.image)
    return args


def inspect_host_sandbox_capability() -> dict:
    """Informa con honestidad si el host actual puede ejecutar sandboxes reforzados."""
    settings = get_settings()
    current_os = platform.system()
    has_docker = shutil.which("docker") is not None
    has_runsc = shutil.which("runsc") is not None
    is_linux = current_os == "Linux"
    ready = bool(is_linux and has_docker and (has_runsc or settings.sandbox_runtime != "gvisor"))
    return {
        "host_os": current_os,
        "configured_runtime": settings.sandbox_runtime,
        "docker_cli_present": has_docker,
        "runsc_present": has_runsc,
        "allow_unsandboxed_dev_runner": settings.allow_unsandboxed_dev_runner,
        "ready": ready,
        "reason": (
            "Runtime aislado disponible."
            if ready
            else "Este host no cuenta con Linux + runtime reforzado (gVisor/microVM); "
            "el ejecutor permanece fail-closed según la Sección 13."
        ),
    }


class FailClosedSandboxManager:
    """Implementación segura por defecto cuando no existe un nodo Linux aislado."""

    def is_available(self) -> bool:
        return inspect_host_sandbox_capability()["ready"]

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        validate_sandbox_spec(spec)
        if not self.is_available():
            raise SandboxUnavailableError(
                "No se puede ejecutar código de terceros en este host sin aislamiento Linux "
                "reforzado (gVisor/microVM)."
            )
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        raise SandboxUnavailableError(
            "No se puede copiar código al workspace sin el daemon Linux del runner aislado."
        )

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        raise SandboxUnavailableError(
            "La ejecución directa de comandos requiere el daemon Linux del runner aislado."
        )

    def destroy(self, handle: SandboxHandle) -> None:
        return None


class LinuxGVisorSandboxManager:
    """Ejecutor real sobre Linux con Docker + gVisor (runsc), sin shell=True y con limpieza garantizada."""

    def is_available(self) -> bool:
        return inspect_host_sandbox_capability()["ready"]

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        validate_sandbox_spec(spec)
        if not self.is_available():
            raise SandboxUnavailableError(
                "Linux + Docker + runtime reforzado (runsc/gVisor) no disponible en este host."
            )
        args = build_docker_run_args(spec)
        # Mantener el contenedor efímero vivo hasta destroy()
        args.extend(["sleep", str(spec.limits.timeout_seconds)])
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            err = redact_secrets(proc.stderr or proc.stdout)
            raise SandboxUnavailableError(f"No se pudo iniciar el sandbox aislado: {err[:400]}")
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        if not command:
            raise ValueError("El comando a ejecutar en sandbox no puede estar vacío.")
        started = time.monotonic()
        args = ["docker", "exec", handle.sandbox_id, *command]
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=max(5, timeout_seconds),
                check=False,
            )
            duration_ms = int((time.monotonic() - started) * 1000)
            return SandboxExecResult(
                exit_code=proc.returncode,
                stdout_redacted=redact_secrets(proc.stdout, extra_secrets=extra_secrets),
                stderr_redacted=redact_secrets(proc.stderr, extra_secrets=extra_secrets),
                duration_ms=duration_ms,
                timed_out=False,
            )
        except subprocess.TimeoutExpired as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return SandboxExecResult(
                exit_code=124,
                stdout_redacted=redact_secrets(out, extra_secrets=extra_secrets),
                stderr_redacted=redact_secrets(err, extra_secrets=extra_secrets),
                duration_ms=duration_ms,
                timed_out=True,
            )

    def destroy(self, handle: SandboxHandle) -> None:
        subprocess.run(
            ["docker", "rm", "-f", handle.sandbox_id],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        """Envía el código al /workspace (tmpfs) por stdin tar sin usar montajes del host ni docker cp."""
        buf = io.BytesIO()
        base = Path(local_dir)
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for item in base.rglob("*"):
                rel = item.relative_to(base)
                tf.add(item, arcname=rel.as_posix(), recursive=False)

        extract_script = (
            "import io, sys, tarfile; "
            "data = sys.stdin.buffer.read(); "
            "tf = tarfile.open(fileobj=io.BytesIO(data), mode='r:'); "
            "tf.extractall('/workspace')"
        )
        proc = subprocess.run(
            ["docker", "exec", "-i", handle.sandbox_id, "python", "-c", extract_script],
            input=buf.getvalue(),
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            err_bytes = proc.stderr or proc.stdout or b""
            err = redact_secrets(err_bytes.decode("utf-8", errors="replace"))
            raise SandboxUnavailableError(
                f"No se pudo copiar el código al workspace aislado: {err[:300]}"
            )


def get_default_sandbox_manager() -> SandboxManager:
    """Devuelve LinuxGVisorSandboxManager si el host cumple Sección 13; si no, FailClosed."""
    if inspect_host_sandbox_capability()["ready"]:
        return LinuxGVisorSandboxManager()
    return FailClosedSandboxManager()
