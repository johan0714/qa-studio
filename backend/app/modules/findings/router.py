import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Evidence,
    Finding,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    PlatformAuditLog,
    Project,
    User,
    UserRole,
)
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.auth.ownership import (
    get_owned_audit_or_404,
    get_owned_finding_or_404,
    get_owned_project_or_404,
    get_owned_test_run_for_audit_or_404,
)
from app.modules.evidences.schemas import EvidenceResponse
from app.modules.findings.schemas import (
    FindingCreateRequest,
    FindingDetailResponse,
    FindingResponse,
    FindingUpdateRequest,
)
from app.modules.findings.service import compute_finding_fingerprint, generate_finding_code
from app.modules.sandbox.redaction import redact_secrets

router = APIRouter(prefix="/findings", tags=["findings"])


@router.get("", response_model=list[FindingResponse])
def list_findings(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    audit_id: Annotated[uuid.UUID | None, Query()] = None,
    severity: Annotated[FindingSeverity | None, Query()] = None,
    finding_status: Annotated[FindingStatus | None, Query(alias="status")] = None,
    finding_kind: Annotated[FindingKind | None, Query()] = None,
) -> list[FindingResponse]:
    stmt = (
        select(Finding)
        .join(Project, Finding.project_id == Project.id)
        .where(Project.owner_id == current_user.id)
        .order_by(Finding.created_at.desc())
    )
    if project_id is not None:
        get_owned_project_or_404(db, project_id, current_user)
        stmt = stmt.where(Finding.project_id == project_id)
    if audit_id is not None:
        get_owned_audit_or_404(db, audit_id, current_user)
        stmt = stmt.where(Finding.audit_id == audit_id)
    if severity is not None:
        stmt = stmt.where(Finding.severity == severity)
    if finding_status is not None:
        stmt = stmt.where(Finding.status == finding_status)
    if finding_kind is not None:
        stmt = stmt.where(Finding.finding_kind == finding_kind)
    return [FindingResponse.model_validate(item) for item in db.scalars(stmt).all()]


@router.post("", response_model=FindingResponse, status_code=status.HTTP_201_CREATED)
def create_finding(
    payload: FindingCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> FindingResponse:
    audit = get_owned_audit_or_404(db, payload.audit_id, current_user)
    project = get_owned_project_or_404(db, audit.project_id, current_user)
    if payload.test_run_id is not None:
        get_owned_test_run_for_audit_or_404(db, payload.test_run_id, audit.id, current_user)

    code = generate_finding_code(db, project)
    fingerprint = compute_finding_fingerprint(
        project_id=project.id,
        module=payload.module,
        functionality_name=payload.functionality_name,
        title=payload.title,
    )
    finding = Finding(
        code=code,
        audit_id=audit.id,
        project_id=project.id,
        test_run_id=payload.test_run_id,
        module=payload.module.strip(),
        functionality_name=payload.functionality_name.strip(),
        finding_kind=payload.finding_kind,
        severity=payload.severity,
        status=FindingStatus.open,
        title=payload.title.strip(),
        description=payload.description.strip(),
        expected_result=payload.expected_result.strip(),
        actual_result=payload.actual_result.strip(),
        repro_steps=payload.repro_steps.strip(),
        technical_log_redacted=redact_secrets(payload.technical_log),
        probable_cause=payload.probable_cause.strip(),
        suggested_fix=payload.suggested_fix.strip(),
        fingerprint=fingerprint,
    )
    db.add(finding)
    db.flush()
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="finding.create",
            resource_type="finding",
            resource_id=str(finding.id),
            metadata_json={"code": code, "severity": finding.severity.value},
        )
    )
    db.commit()
    db.refresh(finding)
    return FindingResponse.model_validate(finding)


@router.get("/{finding_id}", response_model=FindingDetailResponse)
def get_finding_detail(
    finding_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FindingDetailResponse:
    finding = get_owned_finding_or_404(db, finding_id, current_user)
    evidences = db.scalars(
        select(Evidence)
        .where(Evidence.finding_id == finding.id, Evidence.audit_id == finding.audit_id)
        .order_by(Evidence.created_at.desc())
    ).all()
    return FindingDetailResponse(
        finding=FindingResponse.model_validate(finding),
        evidences=[EvidenceResponse.model_validate(e) for e in evidences],
    )


@router.patch("/{finding_id}", response_model=FindingResponse)
def update_finding(
    finding_id: uuid.UUID,
    payload: FindingUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> FindingResponse:
    finding = get_owned_finding_or_404(db, finding_id, current_user)

    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        if field in {"probable_cause", "suggested_fix"} and isinstance(value, str):
            setattr(finding, field, value.strip())
        else:
            setattr(finding, field, value)

    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="finding.update",
            resource_type="finding",
            resource_id=str(finding.id),
            metadata_json={"fields": list(data.keys()), "status": finding.status.value},
        )
    )
    db.commit()
    db.refresh(finding)
    return FindingResponse.model_validate(finding)
