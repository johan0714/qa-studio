import uuid
from datetime import datetime

from pydantic import BaseModel, Field, computed_field

from app.db.models import FindingKind, FindingSeverity, FindingStatus
from app.modules.evidences.schemas import EvidenceResponse
from app.modules.findings.explainer import explain_finding_plainly


class FindingCreateRequest(BaseModel):
    audit_id: uuid.UUID
    test_run_id: uuid.UUID | None = None
    module: str = Field(default="general", min_length=1, max_length=120)
    functionality_name: str = Field(default="", max_length=200)
    finding_kind: FindingKind = FindingKind.confirmed_bug
    severity: FindingSeverity = FindingSeverity.medium
    title: str = Field(min_length=3, max_length=250)
    description: str = Field(min_length=3, max_length=8000)
    expected_result: str = ""
    actual_result: str = ""
    repro_steps: str = ""
    technical_log: str = ""
    probable_cause: str = ""
    suggested_fix: str = ""


class FindingUpdateRequest(BaseModel):
    severity: FindingSeverity | None = None
    status: FindingStatus | None = None
    probable_cause: str | None = None
    suggested_fix: str | None = None


class FindingResponse(BaseModel):
    id: uuid.UUID
    code: str
    audit_id: uuid.UUID
    project_id: uuid.UUID
    test_run_id: uuid.UUID | None
    module: str
    functionality_name: str
    finding_kind: FindingKind
    severity: FindingSeverity
    status: FindingStatus
    title: str
    description: str
    expected_result: str
    actual_result: str
    repro_steps: str
    technical_log_redacted: str
    probable_cause: str
    suggested_fix: str
    fingerprint: str
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def plain_explanation(self) -> str:
        return explain_finding_plainly(
            title=self.title,
            description=self.description,
            module=self.module,
            functionality_name=self.functionality_name,
            finding_kind=self.finding_kind,
            severity=self.severity,
            actual_result=self.actual_result,
        )

    model_config = {"from_attributes": True}


class FindingDetailResponse(BaseModel):
    finding: FindingResponse
    evidences: list[EvidenceResponse]
