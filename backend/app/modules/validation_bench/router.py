import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PlatformAuditLog, User, UserRole, ValidationRun
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.validation_bench.runner import execute_validation_benchmark

router = APIRouter(prefix="/validation-bench", tags=["validation-bench"])


class ValidationRunResponse(BaseModel):
    id: uuid.UUID
    engine_version: str
    seed_app_version: str
    seeded_bugs_total: int
    detected_true_positives: int
    missed_false_negatives: int
    false_positives: int
    metrics_json: dict
    executed_at: datetime

    model_config = {"from_attributes": True}


@router.get("/runs", response_model=list[ValidationRunResponse])
def list_validation_runs(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> list[ValidationRunResponse]:
    runs = db.scalars(select(ValidationRun).order_by(ValidationRun.executed_at.desc())).all()
    return [ValidationRunResponse.model_validate(r) for r in runs]


@router.post("/run", response_model=ValidationRunResponse, status_code=status.HTTP_201_CREATED)
def run_validation_benchmark(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ValidationRunResponse:
    outcome = execute_validation_benchmark()
    record = ValidationRun(
        engine_version=outcome.engine_version,
        seed_app_version=outcome.seed_app_version,
        seeded_bugs_total=outcome.seeded_bugs_total,
        detected_true_positives=outcome.detected_true_positives,
        missed_false_negatives=outcome.missed_false_negatives,
        false_positives=outcome.false_positives,
        metrics_json={
            "precision": outcome.precision,
            "recall": outcome.recall,
            "details": outcome.details,
        },
    )
    db.add(record)
    db.flush()
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="validation_bench.run",
            resource_type="validation_run",
            resource_id=str(record.id),
            metadata_json={
                "tp": outcome.detected_true_positives,
                "fn": outcome.missed_false_negatives,
                "fp": outcome.false_positives,
            },
        )
    )
    db.commit()
    db.refresh(record)
    return ValidationRunResponse.model_validate(record)
