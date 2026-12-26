"""Motor Docker + gVisor exclusivo del servicio Runner independiente.

Este es el ÚNICO componente del sistema que invoca el daemon Docker (`docker run/exec/rm/info/inspect`).
El backend de control nunca debe tener acceso al Docker socket.
"""

import io
import json
import logging
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath

from runner.service.command_policy import validate_allowed_command
from runner.service.config import RunnerSettings, get_runner_settings
from runner.service.live_probe_script import RUNNER_LIVE_PROBE_SCRIPT
from runner.service.policy import (
    RunnerSandboxSpec,
    validate_runner_sandbox_spec,
)
from runner.service.redaction import redact_runner_output

_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_MAX_WORKSPACE_FILES = 10_000

logger = logging.getLogger("qa_studio.runner")


class RunnerUnavailableError(RuntimeError):
    """Error fail-closed cuando Docker + gVisor real no está listo."""


class RunnerConcurrencyLimitError(RuntimeError):
    """Se alcanzó el máximo de sandboxes concurrentes permitidos."""


class SandboxNotFoundError(KeyError):
    """Sandbox inexistente o ya destruido."""


class JobNotFoundError(KeyError):
    """Trabajo inexistente."""


@dataclass
class SandboxRecord:
    sandbox_id: str
    audit_id: str
    project_id: str
    runtime: str
    image: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    status: str = "running"


@dataclass
class JobRecord:
    job_id: str
    execution_id: str
    sandbox_id: str
    audit_id: str
    status: str = "queued"
    exit_code: int | None = None
    stdout_redacted: str = ""
    stderr_redacted: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    _proc: subprocess.Popen | None = field(default=None, repr=False)
    _cancelled: bool = field(default=False, repr=False)


def build_docker_run_args(spec: RunnerSandboxSpec, *, allowed_images: frozenset[str]) -> list[str]:
    """Construye los argumentos endurecidos para `docker run` dentro del runner."""
    validate_runner_sandbox_spec(spec, allowed_images=allowed_images)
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
        "qa_studio.managed=true",
        "--label",
        f"qa_studio.sandbox_id={spec.sandbox_id}",
        "--label",
        f"qa_studio.audit_id={spec.audit_id}",
        "--label",
        f"qa_studio.project_id={spec.project_id}",
    ]
    for key, value in spec.env.items():
        args.extend(["--env", f"{key}={value}"])
    args.append(spec.image)
    return args


def sanitize_workspace_tar(
    raw_tar_bytes: bytes,
    *,
    max_bytes: int,
    max_files: int = _MAX_WORKSPACE_FILES,
) -> bytes:
    """Valida estrictamente (fail-closed) y reempaqueta el archivo tar del workspace.

    Rechaza con `ValueError`:
    - Archivos vacíos, corruptos o que superen `max_bytes` (comprimido) o `max_bytes * 4` (descomprimido).
    - Enlaces simbólicos (`SYMTYPE`), enlaces duros (`LNKTYPE`), dispositivos (`CHRTYPE`/`BLKTYPE`) y FIFOs.
    - Rutas absolutas POSIX/Windows, prefijos de unidad (`C:/...`), backslashes (`\\`), bytes NUL o `..`.
    - Exceso de archivos regulares (`> max_files`).
    """
    if not raw_tar_bytes:
        raise ValueError("El archivo tar del workspace está vacío.")
    if len(raw_tar_bytes) > max_bytes:
        raise ValueError(f"El workspace supera el límite permitido ({max_bytes} bytes).")

    max_unpacked = max_bytes * 4
    out_buf = io.BytesIO()
    files_count = 0
    total_unpacked = 0
    try:
        with (
            tarfile.open(fileobj=io.BytesIO(raw_tar_bytes), mode="r:*") as src_tf,
            tarfile.open(fileobj=out_buf, mode="w") as dst_tf,
        ):
            for member in src_tf.getmembers():
                raw_name = member.name
                if "\x00" in raw_name or "\\" in raw_name:
                    raise ValueError(f"Ruta de archivo insegura en tar: {raw_name!r}")
                if member.issym() or member.islnk():
                    raise ValueError(f"No se permiten enlaces simbólicos ni hardlinks: {raw_name!r}")
                if member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                    raise ValueError(f"No se permiten dispositivos especiales ni FIFOs: {raw_name!r}")

                rel = PurePosixPath(raw_name)
                if (
                    raw_name.startswith("/")
                    or rel.is_absolute()
                    or _WIN_DRIVE_RE.match(raw_name)
                    or ".." in rel.parts
                ):
                    raise ValueError(f"Ruta absoluta o escape de directorio prohibido: {raw_name!r}")

                clean_name = rel.as_posix()
                if clean_name in {"", "."}:
                    continue

                if member.isfile():
                    files_count += 1
                    if files_count > max_files:
                        raise ValueError(
                            f"El workspace supera el límite de archivos permitidos ({max_files})."
                        )
                    if member.size < 0 or (total_unpacked + member.size) > max_unpacked:
                        raise ValueError(
                            "El contenido descomprimido del workspace supera el límite seguro."
                        )
                    extracted = src_tf.extractfile(member)
                    if extracted is None:
                        continue
                    remaining = max_unpacked - total_unpacked
                    data = extracted.read(remaining + 1)
                    if len(data) > remaining:
                        raise ValueError(
                            "El contenido descomprimido del workspace supera el límite seguro."
                        )
                    total_unpacked += len(data)
                    clean = tarfile.TarInfo(name=clean_name)
                    clean.size = len(data)
                    clean.mode = 0o644
                    dst_tf.addfile(clean, io.BytesIO(data))
                elif member.isdir():
                    clean_dir = tarfile.TarInfo(name=clean_name)
                    clean_dir.type = tarfile.DIRTYPE
                    clean_dir.mode = 0o755
                    dst_tf.addfile(clean_dir)
                else:
                    raise ValueError(f"Tipo de entrada tar no soportado: {raw_name!r}")
    except tarfile.TarError as exc:
        raise ValueError(f"Archivo tar del workspace inválido o corrupto: {exc}") from exc

    if files_count == 0:
        raise ValueError("El archivo tar del workspace no contiene archivos regulares válidos.")
    return out_buf.getvalue()


class DockerRunnerRuntime:
    """Administra el ciclo de vida aislado de sandboxes y trabajos en Docker + gVisor."""

    def __init__(self, settings: RunnerSettings | None = None) -> None:
        self._settings = settings or get_runner_settings()
        self._lock = threading.RLock()
        self._sandboxes: dict[str, SandboxRecord] = {}
        self._jobs: dict[str, JobRecord] = {}
        self._cached_capability: tuple[float, dict] | None = None

    def inspect_capability(self, *, force_refresh: bool = False) -> dict:
        """Verifica en vivo si Docker + gVisor (runsc) pueden ejecutar y limpiar contenedores reales."""
        now_mono = time.monotonic()
        if (
            not force_refresh
            and self._cached_capability is not None
            and (now_mono - self._cached_capability[0]) < self._settings.runner_capability_cache_ttl_seconds
        ):
            return dict(self._cached_capability[1])

        current_os = platform.system()
        configured_runtime = self._settings.runner_runtime
        runtime_flag = "runsc" if configured_runtime == "gvisor" else configured_runtime
        docker_cli = shutil.which("docker") is not None
        runsc_present = shutil.which("runsc") is not None
        daemon_reachable = False
        runtime_registered = False
        runtime_tested = False
        reason = ""

        if current_os != "Linux":
            reason = f"SO '{current_os}' no soportado para gVisor; se requiere Linux."
        elif not docker_cli:
            reason = "CLI de Docker no encontrado en el nodo runner."
        else:
            # 1. Comprobar acceso al daemon Docker y registro del runtime en `docker info`
            try:
                info_proc = subprocess.run(
                    ["docker", "info", "--format", "{{json .Runtimes}}"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                info_proc = None
                reason = f"No se pudo contactar al daemon Docker: {exc}"

            if info_proc is not None:
                if info_proc.returncode != 0:
                    reason = (
                        f"Daemon Docker inaccesible: "
                        f"{(info_proc.stderr or info_proc.stdout).strip()[:240]}"
                    )
                else:
                    daemon_reachable = True
                    try:
                        runtimes = json.loads(info_proc.stdout or "{}")
                        runtime_registered = isinstance(runtimes, dict) and runtime_flag in runtimes
                    except json.JSONDecodeError:
                        runtime_registered = False
                    if not runtime_registered:
                        reason = f"Runtime '{runtime_flag}' no está registrado en el daemon Docker."

            # 2. Probar creación, ejecución efectiva, inspección de runtime y limpieza real con `--runtime=runsc`
            if daemon_reachable and runtime_registered:
                probe_name = f"qa-probe-{uuid.uuid4().hex[:10]}"
                probe_image = next(iter(self._settings.allowed_image_set), "qa-studio-runner:base")
                marker = f"gvisor-ok-{uuid.uuid4().hex[:8]}"
                probe_cmd = [
                    "docker",
                    "run",
                    "--name",
                    probe_name,
                    "--runtime",
                    runtime_flag,
                    "--user",
                    "65532:65532",
                    "--cap-drop",
                    "ALL",
                    "--security-opt",
                    "no-new-privileges:true",
                    "--read-only",
                    "--network",
                    "none",
                    "--pids-limit",
                    "64",
                    "--memory",
                    "128m",
                    "--cpus",
                    "0.5",
                    probe_image,
                    "python",
                    "-c",
                    f"print({marker!r})",
                ]
                try:
                    run_proc = subprocess.run(
                        probe_cmd,
                        capture_output=True,
                        text=True,
                        timeout=25,
                        check=False,
                    )
                    if run_proc.returncode != 0 or marker not in (run_proc.stdout or ""):
                        err_txt = redact_runner_output(
                            (run_proc.stderr or run_proc.stdout or "").strip()
                        )
                        reason = (
                            f"Fallo al ejecutar contenedor de prueba con --runtime={runtime_flag}: "
                            f"{err_txt[:260]}"
                        )
                    else:
                        rt_proc = subprocess.run(
                            [
                                "docker",
                                "inspect",
                                "--format",
                                "{{.HostConfig.Runtime}}",
                                probe_name,
                            ],
                            capture_output=True,
                            text=True,
                            timeout=10,
                            check=False,
                        )
                        actual_runtime = (rt_proc.stdout or "").strip()
                        rm_proc = subprocess.run(
                            ["docker", "rm", "-f", probe_name],
                            capture_output=True,
                            text=True,
                            timeout=10,
                            check=False,
                        )
                        after_proc = subprocess.run(
                            ["docker", "inspect", probe_name],
                            capture_output=True,
                            text=True,
                            timeout=10,
                            check=False,
                        )
                        if rt_proc.returncode != 0 or actual_runtime != runtime_flag:
                            reason = (
                                f"El contenedor de prueba no reportó HostConfig.Runtime='{runtime_flag}' "
                                f"(recibido: '{actual_runtime or 'desconocido'}')."
                            )
                        elif rm_proc.returncode != 0 or after_proc.returncode == 0:
                            reason = "El contenedor de verificación gVisor no pudo eliminarse limpiamente."
                        else:
                            runtime_tested = True
                            reason = (
                                f"Runtime '{runtime_flag}' detectado, registrado y verificado "
                                "con ejecución y limpieza real."
                            )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    reason = f"Timeout o error probando --runtime={runtime_flag}: {exc}"
                finally:
                    self._force_rm_container(probe_name)

        runtime_detected = bool(
            current_os == "Linux"
            and docker_cli
            and (
                (runsc_present or runtime_registered)
                if configured_runtime == "gvisor"
                else True
            )
        )
        ready_for_production = bool(
            runtime_detected and daemon_reachable and runtime_registered and runtime_tested
        )
        result = {
            "host_os": current_os,
            "configured_runtime": configured_runtime,
            "docker_cli_present": docker_cli,
            "docker_daemon_reachable": daemon_reachable,
            "runsc_present": runsc_present,
            "runtime_detected": runtime_detected,
            "runtime_registered": runtime_registered,
            "runtime_tested": runtime_tested,
            "ready_for_production": ready_for_production,
            "ready": ready_for_production,
            "reason": reason,
            "checked_at": datetime.now(UTC),
        }
        self._cached_capability = (now_mono, result)
        return dict(result)

    def create_sandbox(self, spec: RunnerSandboxSpec) -> SandboxRecord:
        """Valida políticas, concurrencia y gVisor real antes de lanzar el contenedor efímero."""
        validate_runner_sandbox_spec(spec, allowed_images=self._settings.allowed_image_set)
        cap = self.inspect_capability()
        if not cap["ready"]:
            raise RunnerUnavailableError(
                f"Runner bloqueado (fail-closed): {cap['reason']}"
            )

        with self._lock:
            if spec.sandbox_id in self._sandboxes:
                raise RunnerUnavailableError(f"El sandbox '{spec.sandbox_id}' ya existe.")
            if len(self._sandboxes) >= self._settings.runner_max_concurrent_sandboxes:
                raise RunnerConcurrencyLimitError(
                    f"Límite de concurrencia alcanzado ({self._settings.runner_max_concurrent_sandboxes} sandboxes activos)."
                )
            # Reservar ranura antes de invocar docker run
            record = SandboxRecord(
                sandbox_id=spec.sandbox_id,
                audit_id=spec.audit_id,
                project_id=spec.project_id,
                runtime=spec.runtime,
                image=spec.image,
            )
            self._sandboxes[spec.sandbox_id] = record

        args = build_docker_run_args(spec, allowed_images=self._settings.allowed_image_set)
        args.extend(["sleep", str(spec.limits.timeout_seconds)])
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            with self._lock:
                self._sandboxes.pop(spec.sandbox_id, None)
            self._force_rm_container(spec.sandbox_id)
            raise RunnerUnavailableError(f"Error lanzando sandbox aislado: {exc}") from exc

        if proc.returncode != 0:
            with self._lock:
                self._sandboxes.pop(spec.sandbox_id, None)
            self._force_rm_container(spec.sandbox_id)
            err = redact_runner_output(proc.stderr or proc.stdout)
            raise RunnerUnavailableError(f"No se pudo iniciar el sandbox aislado: {err[:400]}")

        logger.info(
            "sandbox.created sandbox_id=%s audit_id=%s project_id=%s runtime=%s",
            spec.sandbox_id,
            spec.audit_id,
            spec.project_id,
            spec.runtime,
        )
        return record

    def upload_workspace_tar(self, sandbox_id: str, raw_tar_bytes: bytes) -> int:
        """Valida y extrae un archivo tar seguro en /workspace del contenedor indicado."""
        with self._lock:
            if sandbox_id not in self._sandboxes:
                raise SandboxNotFoundError(f"Sandbox '{sandbox_id}' no encontrado.")

        clean_tar = sanitize_workspace_tar(
            raw_tar_bytes, max_bytes=self._settings.runner_max_workspace_bytes
        )
        extract_script = (
            "import io, sys, tarfile; "
            "data = sys.stdin.buffer.read(); "
            "tf = tarfile.open(fileobj=io.BytesIO(data), mode='r:'); "
            "tf.extractall('/workspace', filter='data')"
        )
        try:
            proc = subprocess.run(
                ["docker", "exec", "-i", sandbox_id, "python", "-c", extract_script],
                input=clean_tar,
                capture_output=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            err_msg = redact_runner_output(str(exc))
            raise RunnerUnavailableError(f"Error copiando workspace al sandbox: {err_msg}") from exc

        if proc.returncode != 0:
            err = redact_runner_output(
                (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace")
            )
            raise RunnerUnavailableError(f"Fallo al extraer workspace aislado: {err[:300]}")
        return len(clean_tar)

    def create_and_run_job(
        self,
        *,
        sandbox_id: str,
        job_kind: str,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
        async_mode: bool = False,
    ) -> JobRecord:
        """Valida y ejecuta un trabajo permitido dentro de un sandbox existente."""
        with self._lock:
            sandbox = self._sandboxes.get(sandbox_id)
            if sandbox is None:
                raise SandboxNotFoundError(f"Sandbox '{sandbox_id}' no encontrado.")

        if job_kind == "live_probe":
            exec_cmd = ["python", "-c", RUNNER_LIVE_PROBE_SCRIPT]
        else:
            exec_cmd = validate_allowed_command(command)

        clamped_timeout = max(5, min(timeout_seconds, self._settings.runner_max_job_timeout))
        job = JobRecord(
            job_id=f"job-{uuid.uuid4().hex[:12]}",
            execution_id=f"exec-{uuid.uuid4().hex[:12]}",
            sandbox_id=sandbox_id,
            audit_id=sandbox.audit_id,
            status="queued",
        )
        with self._lock:
            self._jobs[job.job_id] = job

        if async_mode:
            t = threading.Thread(
                target=self._run_job_process,
                args=(job, exec_cmd, clamped_timeout, extra_secrets),
                daemon=True,
            )
            t.start()
            return job

        self._run_job_process(job, exec_cmd, clamped_timeout, extra_secrets)
        return job

    def _run_job_process(
        self,
        job: JobRecord,
        exec_cmd: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...],
    ) -> None:
        started = time.monotonic()
        with self._lock:
            if job._cancelled:
                job.status = "cancelled"
                job.finished_at = datetime.now(UTC)
                return
            job.status = "running"

        args = ["docker", "exec", job.sandbox_id, *exec_cmd]
        proc: subprocess.Popen | None = None
        try:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            with self._lock:
                job._proc = proc
            try:
                out, err = proc.communicate(timeout=timeout_seconds)
                duration_ms = int((time.monotonic() - started) * 1000)
                with self._lock:
                    job.duration_ms = duration_ms
                    job.stdout_redacted = redact_runner_output(out or "", extra_secrets=extra_secrets)
                    job.stderr_redacted = redact_runner_output(err or "", extra_secrets=extra_secrets)
                    if job._cancelled:
                        job.status = "cancelled"
                        job.exit_code = -15
                    else:
                        job.exit_code = proc.returncode
                        job.status = "completed" if proc.returncode == 0 else "failed"
                    job.finished_at = datetime.now(UTC)
                    job._proc = None
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
                duration_ms = int((time.monotonic() - started) * 1000)
                with self._lock:
                    job.duration_ms = duration_ms
                    job.exit_code = 124
                    job.timed_out = True
                    job.status = "timed_out"
                    job.stdout_redacted = redact_runner_output(out or "", extra_secrets=extra_secrets)
                    job.stderr_redacted = redact_runner_output(err or "", extra_secrets=extra_secrets)
                    job.finished_at = datetime.now(UTC)
                    job._proc = None
        except OSError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            with self._lock:
                job.duration_ms = duration_ms
                job.exit_code = 1
                job.status = "failed"
                job.stderr_redacted = redact_runner_output(str(exc), extra_secrets=extra_secrets)
                job.finished_at = datetime.now(UTC)
                job._proc = None
        finally:
            logger.info(
                "job.finished job_id=%s execution_id=%s audit_id=%s sandbox_id=%s status=%s exit_code=%s",
                job.job_id,
                job.execution_id,
                job.audit_id,
                job.sandbox_id,
                job.status,
                job.exit_code,
            )

    def get_job(self, job_id: str) -> JobRecord:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobNotFoundError(f"Trabajo '{job_id}' no encontrado.")
            return job

    def cancel_job(self, job_id: str) -> JobRecord:
        """Cancela un trabajo en ejecución y destruye su sandbox asociado para limpieza total."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobNotFoundError(f"Trabajo '{job_id}' no encontrado.")
            job._cancelled = True
            proc = job._proc
            sandbox_id = job.sandbox_id
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if job.status in {"queued", "running"}:
                job.status = "cancelled"
                job.exit_code = -15
                job.finished_at = datetime.now(UTC)
                job._proc = None

        # Destruir el contenedor del trabajo cancelado para evitar procesos huérfanos en gVisor
        self.destroy_sandbox(sandbox_id)
        return job

    def _force_rm_container(self, sandbox_id: str) -> None:
        try:
            subprocess.run(
                ["docker", "rm", "-f", sandbox_id],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("sandbox.rm_failed sandbox_id=%s", sandbox_id)

    def destroy_sandbox(self, sandbox_id: str) -> None:
        """Destruye un contenedor efímero y libera su ranura de concurrencia (idempotente)."""
        with self._lock:
            record = self._sandboxes.pop(sandbox_id, None)
        self._force_rm_container(sandbox_id)
        if record is not None:
            logger.info(
                "sandbox.destroyed sandbox_id=%s audit_id=%s",
                sandbox_id,
                record.audit_id,
            )

    def cleanup_all(self) -> None:
        """Limpia todos los sandboxes activos (invocado al apagar el servicio runner)."""
        with self._lock:
            active_ids = list(self._sandboxes.keys())
        for sid in active_ids:
            self.destroy_sandbox(sid)
