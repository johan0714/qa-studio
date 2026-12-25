import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models import EvidenceType


class EvidenceCreateTextRequest(BaseModel):
    audit_id: uuid.UUID
    test_run_id: uuid.UUID | None = None
    finding_id: uuid.UUID | None = None
    evidence_type: EvidenceType = EvidenceType.log
    content: str = Field(min_length=1, max_length=200_000)
    mime_type: str = Field(default="text/plain; charset=utf-8", max_length=120)


class EvidenceResponse(BaseModel):
    id: uuid.UUID
    audit_id: uuid.UUID
    test_run_id: uuid.UUID | None
    finding_id: uuid.UUID | None
    evidence_type: EvidenceType
    storage_key: str
    mime_type: str
    size_bytes: int
    sha256_hash: str
    is_redacted: bool
    created_at: datetime

    model_config = {"from_attributes": True}
