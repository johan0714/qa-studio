import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AIConsentLog, Audit, PlatformAuditLog, Project, User, UserRole
from app.db.session import get_db
from app.modules.ai.provider import ConfigurableAIProvider
from app.modules.ai.sanitizer import sanitize_for_ai
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.auth.ownership import get_owned_audit_or_404

router = APIRouter(prefix="/ai", tags=["ai"])


class AIConsentRequest(BaseModel):
    audit_id: uuid.UUID
    scope_summary: str = Field(min_length=3, max_length=2000)
    sample_content: str = Field(default="", max_length=100_000)
    approved: bool = True


class AIConsentResponse(BaseModel):
    id: uuid.UUID
    audit_id: uuid.UUID
    provider: str
    scope_summary: str
    redacted_items_count: int
    approved: bool
    created_at: datetime

    model_config = {"from_attributes": True}


@router.get("/status")
def get_ai_status(_: Annotated[User, Depends(get_current_user)]) -> dict:
    st = ConfigurableAIProvider().status()
    return {
        "provider": st.provider,
        "model": st.model,
        "configured": st.configured,
        "requires_explicit_consent": st.requires_explicit_consent,
        "treats_repo_as_untrusted_data": st.treats_repo_as_untrusted_data,
    }


@router.post("/consent", response_model=AIConsentResponse, status_code=status.HTTP_201_CREATED)
def record_ai_consent(
    payload: AIConsentRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AIConsentResponse:
    get_owned_audit_or_404(db, payload.audit_id, current_user)

    provider = ConfigurableAIProvider()
    sanitized = sanitize_for_ai(payload.sample_content)
    record = AIConsentLog(
        audit_id=payload.audit_id,
        user_id=current_user.id,
        provider=provider.name,
        scope_summary=payload.scope_summary.strip(),
        redacted_items_count=sanitized.redacted_items_count,
        approved=payload.approved,
    )
    db.add(record)
    db.flush()
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="ai.consent.record",
            resource_type="audit",
            resource_id=str(payload.audit_id),
            metadata_json={
                "provider": provider.name,
                "approved": payload.approved,
                "redacted_items_count": sanitized.redacted_items_count,
            },
        )
    )
    db.commit()
    db.refresh(record)
    return AIConsentResponse.model_validate(record)


@router.get("/consents", response_model=list[AIConsentResponse])
def list_ai_consents(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    audit_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[AIConsentResponse]:
    stmt = (
        select(AIConsentLog)
        .join(Audit, AIConsentLog.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(Project.owner_id == current_user.id)
        .order_by(AIConsentLog.created_at.desc())
    )
    if audit_id is not None:
        get_owned_audit_or_404(db, audit_id, current_user)
        stmt = stmt.where(AIConsentLog.audit_id == audit_id)
    return [AIConsentResponse.model_validate(item) for item in db.scalars(stmt).all()]
