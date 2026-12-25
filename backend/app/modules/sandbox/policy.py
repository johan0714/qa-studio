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


class SandboxPolicyViolationError(ValueError):
    """Se lanza cuando una especificación incumple los controles de la Sección 13."""


@dataclass(frozen=True)
class SandboxLimits:
    cpu_limit: float = 1.0
    memory_mb: int = 1024
    pids_limit: int = 256
    disk_mb: int = 2048
    timeout_seconds: int = 600


@dataclass(frozen=True)
class SandboxNetworkPolicy:
    mode: Literal["none", "egress_allowlist"] = "none"
    allowed_cidrs: tuple[str, ...] = ()
    block_internal_networks: bool = True


@dataclass(frozen=True)
class SandboxSpec:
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
    limits: SandboxLimits = field(default_factory=SandboxLimits)
    network: SandboxNetworkPolicy = field(default_factory=SandboxNetworkPolicy)


def _is_internal_or_metadata_cidr(cidr: str) -> bool:
    target = ipaddress.ip_network(cidr, strict=False)
    for blocked in BLOCKED_INTERNAL_CIDRS:
        if target.overlaps(ipaddress.ip_network(blocked)):
            return True
    return False


def validate_sandbox_spec(spec: SandboxSpec) -> None:
    """Valida de forma estricta todos los controles de aislamiento antes de lanzar un entorno."""
    if not _SAFE_NAME_RE.match(spec.sandbox_id):
        raise SandboxPolicyViolationError("Identificador de sandbox inválido.")
    if spec.privileged:
        raise SandboxPolicyViolationError("No se permiten contenedores privilegiados.")
    if spec.uid == 0 or spec.gid == 0:
        raise SandboxPolicyViolationError("No se permite ejecutar código de terceros como root.")
    if not spec.read_only_rootfs:
        raise SandboxPolicyViolationError("El sistema de archivos raíz debe ser de solo lectura.")
    if not spec.drop_all_caps:
        raise SandboxPolicyViolationError("Debe aplicarse cap_drop=ALL.")
    if not spec.no_new_privileges:
        raise SandboxPolicyViolationError("Debe habilitarse no-new-privileges.")

    for mount in spec.mounts:
        lowered = mount.lower()
        for forbidden in FORBIDDEN_MOUNT_SUBSTRINGS:
            if forbidden in lowered:
                raise SandboxPolicyViolationError(
                    f"Montaje prohibido detectado en especificación de sandbox: {forbidden}"
                )

    if spec.limits.cpu_limit <= 0 or spec.limits.cpu_limit > 8.0:
        raise SandboxPolicyViolationError("Límite de CPU fuera de rango permitido (0 < cpu <= 8).")
    if spec.limits.memory_mb < 128 or spec.limits.memory_mb > 16384:
        raise SandboxPolicyViolationError("Límite de memoria fuera de rango (128..16384 MB).")
    if spec.limits.pids_limit < 16 or spec.limits.pids_limit > 2048:
        raise SandboxPolicyViolationError("Límite de PIDs fuera de rango (16..2048).")
    if spec.limits.timeout_seconds < 10 or spec.limits.timeout_seconds > 3600:
        raise SandboxPolicyViolationError("Timeout fuera de rango permitido (10..3600 s).")

    if not spec.network.block_internal_networks:
        raise SandboxPolicyViolationError(
            "No se permite deshabilitar el bloqueo de redes internas/metadata."
        )
    for cidr in spec.network.allowed_cidrs:
        try:
            if _is_internal_or_metadata_cidr(cidr):
                raise SandboxPolicyViolationError(
                    f"CIDR prohibido en allowlist de salida (red interna/metadata): {cidr}"
                )
        except ValueError as exc:
            raise SandboxPolicyViolationError(f"CIDR inválido en allowlist: {cidr}") from exc
