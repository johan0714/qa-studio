"""Esquemas Pydantic de la API interna del servicio Runner."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SandboxLimitsPayload(BaseModel):
    cpu_limit: float = Field(default=1.0, gt=0, le=8.0)
    memory_mb: int = Field(default=1024, ge=128, le=16384)
    pids_limit: int = Field(default=256, ge=16, le=2048)
    disk_mb: int = Field(default=2048, ge=64, le=4096)
    timeout_seconds: int = Field(default=600, ge=10, le=3600)


class SandboxNetworkPayload(BaseModel):
    mode: Literal["none", "egress_allowlist"] = "none"
    allowed_cidrs: list[str] = Field(default_factory=list)
    block_internal_networks: bool = True


class CreateSandboxRequest(BaseModel):
    sandbox_id: str = Field(min_length=3, max_length=60)
    audit_id: str = Field(min_length=1, max_length=120)
    project_id: str = Field(min_length=1, max_length=120)
    image: str = Field(default="qa-studio-runner:base", min_length=1, max_length=200)
    runtime: Literal["gvisor", "firecracker", "kata"] = "gvisor"
    uid: int = 65532
    gid: int = 65532
    privileged: bool = False
    read_only_rootfs: bool = True
    drop_all_caps: bool = True
    no_new_privileges: bool = True
    mounts: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    limits: SandboxLimitsPayload = Field(default_factory=SandboxLimitsPayload)
    network: SandboxNetworkPayload = Field(default_factory=SandboxNetworkPayload)


class SandboxResponse(BaseModel):
    sandbox_id: str
    audit_id: str
    project_id: str
    runtime: str
    status: str
    created_at: datetime


class CreateJobRequest(BaseModel):
    job_kind: Literal["command", "live_probe"] = "command"
    command: list[str] = Field(default_factory=list)
    timeout_seconds: int = Field(default=120, ge=5, le=3600)
    extra_secrets: list[str] = Field(default_factory=list)
    async_mode: bool = False


class JobResponse(BaseModel):
    job_id: str
    execution_id: str
    sandbox_id: str
    audit_id: str
    status: Literal["queued", "running", "completed", "failed", "timed_out", "cancelled"]
    exit_code: int | None = None
    stdout_redacted: str = ""
    stderr_redacted: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    created_at: datetime
    finished_at: datetime | None = None


class CapabilityResponse(BaseModel):
    host_os: str
    configured_runtime: str
    docker_cli_present: bool
    docker_daemon_reachable: bool
    runsc_present: bool
    runtime_detected: bool
    runtime_registered: bool
    runtime_tested: bool
    ready_for_production: bool
    ready: bool
    reason: str
    checked_at: datetime
