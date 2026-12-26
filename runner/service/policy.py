"""Validación estricta de políticas de sandbox (Sección 13) dentro del runner."""

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Literal

NON_ROOT_UID = 65532
NON_ROOT_GID = 65532
FORBIDDEN_MOUNT_SUBSTRINGS = (
    "docker.sock",
    "/var/run/docker",
    "/run/containerd",
    "/proc/kcore",
    "/etc/shadow",
)
BLOCKED_INTERNAL_CIDRS = (
    "127.0.0.0/8",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
)
_SAFE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,60}$")
_SAFE_ENV_KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")


class RunnerPolicyViolationError(ValueError):
    """Error lanzado cuando una solicitud viola las reglas de aislamiento del runner."""


@dataclass(frozen=True)
class RunnerSandboxLimits:
    cpu_limit: float = 1.0
    memory_mb: int = 1024
    pids_limit: int = 256
    disk_mb: int = 2048
    timeout_seconds: int = 600


@dataclass(frozen=True)
class RunnerNetworkPolicy:
    mode: Literal["none", "egress_allowlist"] = "none"
    allowed_cidrs: tuple[str, ...] = ()
    block_internal_networks: bool = True


@dataclass(frozen=True)
class RunnerSandboxSpec:
    sandbox_id: str
    audit_id: str
    project_id: str
    image: str
    runtime: Literal["gvisor", "firecracker", "kata"] = "gvisor"
    uid: int = NON_ROOT_UID
    gid: int = NON_ROOT_GID
    privileged: bool = False
    read_only_rootfs: bool = True
    drop_all_caps: bool = True
    no_new_privileges: bool = True
    mounts: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    limits: RunnerSandboxLimits = field(default_factory=RunnerSandboxLimits)
    network: RunnerNetworkPolicy = field(default_factory=RunnerNetworkPolicy)


def _is_internal_cidr(cidr: str) -> bool:
    target = ipaddress.ip_network(cidr, strict=False)
    return any(target.overlaps(ipaddress.ip_network(blocked)) for blocked in BLOCKED_INTERNAL_CIDRS)


def validate_runner_sandbox_spec(
    spec: RunnerSandboxSpec,
    *,
    allowed_images: frozenset[str],
) -> None:
    """Valida todas las invariantes de seguridad antes de crear un contenedor aislado."""
    if not _SAFE_NAME_RE.match(spec.sandbox_id):
        raise RunnerPolicyViolationError("Identificador de sandbox inválido.")
    if not spec.audit_id.strip() or not spec.project_id.strip():
        raise RunnerPolicyViolationError("audit_id y project_id son obligatorios.")
    if spec.image not in allowed_images:
        raise RunnerPolicyViolationError(
            f"Imagen '{spec.image}' no autorizada por la allowlist del runner."
        )
    if spec.privileged:
        raise RunnerPolicyViolationError("No se permiten contenedores privilegiados.")
    if spec.uid == 0 or spec.gid == 0:
        raise RunnerPolicyViolationError("No se permite ejecución como root.")
    if not spec.read_only_rootfs:
        raise RunnerPolicyViolationError("El sistema de archivos raíz debe ser de solo lectura.")
    if not spec.drop_all_caps:
        raise RunnerPolicyViolationError("Debe aplicarse cap_drop=ALL.")
    if not spec.no_new_privileges:
        raise RunnerPolicyViolationError("Debe habilitarse no-new-privileges.")
    if spec.mounts:
        raise RunnerPolicyViolationError("No se permiten montajes del host en el runner.")

    for key in spec.env:
        if not _SAFE_ENV_KEY_RE.match(key):
            raise RunnerPolicyViolationError(f"Nombre de variable de entorno inválido: {key}")

    if spec.limits.cpu_limit <= 0 or spec.limits.cpu_limit > 8.0:
        raise RunnerPolicyViolationError("Límite de CPU fuera de rango (0 < cpu <= 8).")
    if spec.limits.memory_mb < 128 or spec.limits.memory_mb > 16384:
        raise RunnerPolicyViolationError("Límite de memoria fuera de rango (128..16384 MB).")
    if spec.limits.pids_limit < 16 or spec.limits.pids_limit > 2048:
        raise RunnerPolicyViolationError("Límite de PIDs fuera de rango (16..2048).")
    if spec.limits.disk_mb < 64 or spec.limits.disk_mb > 4096:
        raise RunnerPolicyViolationError("Límite de disco tmpfs fuera de rango (64..4096 MB).")
    if spec.limits.timeout_seconds < 10 or spec.limits.timeout_seconds > 3600:
        raise RunnerPolicyViolationError("Timeout fuera de rango (10..3600 s).")

    if not spec.network.block_internal_networks:
        raise RunnerPolicyViolationError("No se puede desactivar el bloqueo de redes internas.")
    for cidr in spec.network.allowed_cidrs:
        try:
            if _is_internal_cidr(cidr):
                raise RunnerPolicyViolationError(f"CIDR interno/metadata prohibido: {cidr}")
        except ValueError as exc:
            raise RunnerPolicyViolationError(f"CIDR inválido: {cidr}") from exc
