import uuid
from datetime import datetime

from pydantic import BaseModel

from app.db.models import AuditVerdict


class ReportResponse(BaseModel):
    id: uuid.UUID
    audit_id: uuid.UUID
    verdict: AuditVerdict
    summary_json: dict
    not_tested_critical_count: int
    open_critical_count: int
    pdf_storage_key: str | None
    generated_at: datetime

    model_config = {"from_attributes": True}
