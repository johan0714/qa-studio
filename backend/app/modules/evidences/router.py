import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Audit, Evidence, Project, User, UserRole
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.auth.ownership import (
    get_owned_audit_or_404,
    get_owned_evidence_or_404,
    get_owned_finding_for_audit_or_404,
    get_owned_finding_or_404,
    get_owned_test_run_for_audit_or_404,
    get_owned_test_run_or_404,
)
from app.modules.evidences.schemas import EvidenceCreateTextRequest, EvidenceResponse
from app.modules.evidences.storage import LocalEvidenceStorage

router = APIRouter(prefix="/evidences", tags=["evidences"])


@router.get("", response_model=list[EvidenceResponse])
def list_evidences(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    audit_id: Annotated[uuid.UUID | None, Query()] = None,
    finding_id: Annotated[uuid.UUID | None, Query()] = None,
    test_run_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[EvidenceResponse]:
    stmt = (
        select(Evidence)
        .join(Audit, Evidence.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(Project.owner_id == current_user.id)
        .order_by(Evidence.created_at.desc())
    )
    if audit_id is not None:
        get_owned_audit_or_404(db, audit_id, current_user)
        stmt = stmt.where(Evidence.audit_id == audit_id)
    if finding_id is not None:
        get_owned_finding_or_404(db, finding_id, current_user)
        stmt = stmt.where(Evidence.finding_id == finding_id)
    if test_run_id is not None:
        get_owned_test_run_or_404(db, test_run_id, current_user)
        stmt = stmt.where(Evidence.test_run_id == test_run_id)
    return [EvidenceResponse.model_validate(e) for e in db.scalars(stmt).all()]


@router.post("", response_model=EvidenceResponse, status_code=status.HTTP_201_CREATED)
def create_text_evidence(
    payload: EvidenceCreateTextRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> EvidenceResponse:
    audit = get_owned_audit_or_404(db, payload.audit_id, current_user)
    if payload.finding_id is not None:
        get_owned_finding_for_audit_or_404(db, payload.finding_id, audit.id, current_user)
    if payload.test_run_id is not None:
        get_owned_test_run_for_audit_or_404(db, payload.test_run_id, audit.id, current_user)

    storage = LocalEvidenceStorage()
    blob = storage.save_text(
        audit_id=str(payload.audit_id),
        content=payload.content,
        extension="json" if "json" in payload.mime_type else "log",
    )
    record = Evidence(
        audit_id=payload.audit_id,
        test_run_id=payload.test_run_id,
        finding_id=payload.finding_id,
        evidence_type=payload.evidence_type,
        storage_key=blob.storage_key,
        mime_type=payload.mime_type,
        size_bytes=blob.size_bytes,
        sha256_hash=blob.sha256_hash,
        is_redacted=blob.is_redacted,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return EvidenceResponse.model_validate(record)


@router.get("/{evidence_id}/content")
def download_evidence_content(
    evidence_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    record = get_owned_evidence_or_404(db, evidence_id, current_user)
    storage = LocalEvidenceStorage()
    try:
        data = storage.read_bytes(record.storage_key, expected_sha256=record.sha256_hash)
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Archivo de evidencia ausente."
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc

    return Response(content=data, media_type=record.mime_type)
