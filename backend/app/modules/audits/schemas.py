import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models import (
    AuditStatus,
    AuditVerdict,
    FunctionalityOrigin,
    FunctionalityResult,
    PhaseStatus,
    TestRunnerType,
)

AuditTypeLiteral = Literal[
    "complete",
    "functional",
    "technical",
    "security",
    "performance",
    "ux",
    "regression",
]


class AuditCreateRequest(BaseModel):
    project_id: uuid.UUID
    audit_type: AuditTypeLiteral = "complete"
    branch: str | None = Field(default=None, min_length=1, max_length=120)
    timeout_seconds: int = Field(default=600, ge=30, le=3600)
    priority_modules: list[str] = Field(default_factory=list)
    critical_functionalities: list[str] = Field(default_factory=list)
    authorized_exclusions: list[str] = Field(default_factory=list)
    fake_data_enabled: bool = True
    simulated_users_count: int = Field(default=1, ge=1, le=50)
    allow_plan_without_sandbox: bool = False


class AuditPhaseResponse(BaseModel):
    id: uuid.UUID
    phase_number: int
    name: str
    status: PhaseStatus
    started_at: datetime | None
    finished_at: datetime | None
    summary: dict

    model_config = {"from_attributes": True}


class FunctionalityResponse(BaseModel):
    id: uuid.UUID
    module: str
    name: str
    description: str
    origin: FunctionalityOrigin
    is_critical: bool
    result: FunctionalityResult

    model_config = {"from_attributes": True}


class TestCaseResponse(BaseModel):
    id: uuid.UUID
    functionality_id: uuid.UUID | None
    category: str
    title: str
    preconditions: str
    inputs: dict
    expected_result: str
    requires_rule_confirmation: bool
    rule_confirmed: bool
    runner_type: TestRunnerType

    model_config = {"from_attributes": True}


class AuditEventResponse(BaseModel):
    id: int
    phase_number: int
    level: str
    event_type: str
    message: str
    payload: dict
    created_at: datetime

    model_config = {"from_attributes": True}


class AuditResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    audit_type: str
    branch: str
    commit_sha: str
    status: AuditStatus
    current_phase: int
    config_snapshot: dict
    timeout_seconds: int
    verdict: AuditVerdict | None
    verdict_reason: str
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class AuditDetailResponse(BaseModel):
    audit: AuditResponse
    phases: list[AuditPhaseResponse]
    functionalities: list[FunctionalityResponse]
    test_cases: list[TestCaseResponse]
    events: list[AuditEventResponse]


class ConfirmRulesRequest(BaseModel):
    confirm_all_pending: bool = True
    rule_ids: list[uuid.UUID] = Field(default_factory=list)


class AuditProgressResponse(BaseModel):
    audit_id: uuid.UUID
    status: AuditStatus
    current_phase: int
    branch: str
    commit_sha: str
    started_at: datetime | None
    finished_at: datetime | None
    elapsed_seconds: int
    planned_tests: int
    executed_tests: int
    passed_tests: int
    failed_tests: int
    pending_tests: int
    findings_count: int
    critical_findings_count: int
    progress_percent: float | None

