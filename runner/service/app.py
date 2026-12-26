"""API HTTP interna y autenticada del servicio Runner independiente de QA Studio."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status

from runner.service.auth import require_runner_auth
from runner.service.config import get_runner_settings
from runner.service.docker_runtime import (
    DockerRunnerRuntime,
    JobNotFoundError,
    JobRecord,
    RunnerConcurrencyLimitError,
    RunnerUnavailableError,
    SandboxNotFoundError,
)
from runner.service.policy import (
    RunnerNetworkPolicy,
    RunnerPolicyViolationError,
    RunnerSandboxLimits,
    RunnerSandboxSpec,
)
from runner.service.schemas import (
    CapabilityResponse,
    CreateJobRequest,
    CreateSandboxRequest,
    JobResponse,
    SandboxResponse,
)

_runtime: DockerRunnerRuntime | None = None


def get_runtime() -> DockerRunnerRuntime:
    global _runtime
    if _runtime is None:
        _runtime = DockerRunnerRuntime(get_runner_settings())
    return _runtime


def set_runtime_for_testing(runtime: DockerRunnerRuntime | None) -> None:
    global _runtime
    _runtime = runtime


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    if _runtime is not None:
        _runtime.cleanup_all()


app = FastAPI(
    title="QA Studio Isolated Runner Service",
    version="0.2.0",
    description="Servicio independiente de ejecución aislada (Data Plane con Docker + gVisor).",
    lifespan=_lifespan,
)


def _job_to_response(job: JobRecord) -> JobResponse:
    return JobResponse(
        job_id=job.job_id,
        execution_id=job.execution_id,
        sandbox_id=job.sandbox_id,
        audit_id=job.audit_id,
        status=job.status,  # type: ignore[arg-type]
        exit_code=job.exit_code,
        stdout_redacted=job.stdout_redacted,
        stderr_redacted=job.stderr_redacted,
        duration_ms=job.duration_ms,
        timed_out=job.timed_out,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


@app.get("/health")
def runner_health() -> dict:
    return {"status": "ok", "service": "qa-studio-runner"}


@app.get(
    "/v1/capability",
    response_model=CapabilityResponse,
    dependencies=[Depends(require_runner_auth)],
)
def get_runner_capability(
    force_refresh: Annotated[bool, Query()] = False,
) -> CapabilityResponse:
    cap = get_runtime().inspect_capability(force_refresh=force_refresh)
    return CapabilityResponse(**cap)


@app.post(
    "/v1/sandboxes",
    response_model=SandboxResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_runner_auth)],
)
def create_sandbox(payload: CreateSandboxRequest) -> SandboxResponse:
    spec = RunnerSandboxSpec(
        sandbox_id=payload.sandbox_id,
        audit_id=payload.audit_id,
        project_id=payload.project_id,
        image=payload.image,
        runtime=payload.runtime,
        uid=payload.uid,
        gid=payload.gid,
        privileged=payload.privileged,
        read_only_rootfs=payload.read_only_rootfs,
        drop_all_caps=payload.drop_all_caps,
        no_new_privileges=payload.no_new_privileges,
        mounts=tuple(payload.mounts),
        env=dict(payload.env),
        limits=RunnerSandboxLimits(
            cpu_limit=payload.limits.cpu_limit,
            memory_mb=payload.limits.memory_mb,
            pids_limit=payload.limits.pids_limit,
            disk_mb=payload.limits.disk_mb,
            timeout_seconds=payload.limits.timeout_seconds,
        ),
        network=RunnerNetworkPolicy(
            mode=payload.network.mode,
            allowed_cidrs=tuple(payload.network.allowed_cidrs),
            block_internal_networks=payload.network.block_internal_networks,
        ),
    )
    try:
        rec = get_runtime().create_sandbox(spec)
    except RunnerPolicyViolationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RunnerConcurrencyLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc
    except RunnerUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return SandboxResponse(
        sandbox_id=rec.sandbox_id,
        audit_id=rec.audit_id,
        project_id=rec.project_id,
        runtime=rec.runtime,
        status=rec.status,
        created_at=rec.created_at,
    )


@app.post(
    "/v1/sandboxes/{sandbox_id}/workspace",
    dependencies=[Depends(require_runner_auth)],
)
async def upload_workspace(sandbox_id: str, request: Request) -> dict:
    raw = await request.body()
    try:
        copied_bytes = get_runtime().upload_workspace_tar(sandbox_id, raw)
    except SandboxNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RunnerUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return {"sandbox_id": sandbox_id, "bytes_copied": copied_bytes}


@app.post(
    "/v1/sandboxes/{sandbox_id}/jobs",
    response_model=JobResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_runner_auth)],
)
def create_job(sandbox_id: str, payload: CreateJobRequest) -> JobResponse:
    try:
        job = get_runtime().create_and_run_job(
            sandbox_id=sandbox_id,
            job_kind=payload.job_kind,
            command=payload.command,
            timeout_seconds=payload.timeout_seconds,
            extra_secrets=tuple(payload.extra_secrets),
            async_mode=payload.async_mode,
        )
    except SandboxNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RunnerPolicyViolationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RunnerUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return _job_to_response(job)


@app.get(
    "/v1/jobs/{job_id}",
    response_model=JobResponse,
    dependencies=[Depends(require_runner_auth)],
)
def get_job(job_id: str) -> JobResponse:
    try:
        job = get_runtime().get_job(job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _job_to_response(job)


@app.post(
    "/v1/jobs/{job_id}/cancel",
    response_model=JobResponse,
    dependencies=[Depends(require_runner_auth)],
)
def cancel_job(job_id: str) -> JobResponse:
    try:
        job = get_runtime().cancel_job(job_id)
    except JobNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _job_to_response(job)


@app.delete(
    "/v1/sandboxes/{sandbox_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_runner_auth)],
)
def destroy_sandbox(sandbox_id: str) -> None:
    get_runtime().destroy_sandbox(sandbox_id)
