import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Audit, AuditVerdict, Project, Report, User, UserRole
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.evidences.storage import LocalEvidenceStorage
from app.modules.reports.pdf_generator import render_report_pdf
from app.modules.reports.schemas import ReportResponse
from app.modules.reports.service import build_and_save_report

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("", response_model=list[ReportResponse])
def list_reports(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> list[ReportResponse]:
    items = db.scalars(select(Report).order_by(Report.generated_at.desc())).all()
    return [ReportResponse.model_validate(r) for r in items]


@router.get("/audits/{audit_id}", response_model=ReportResponse)
def get_report_by_audit(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> ReportResponse:
    report = db.scalar(select(Report).where(Report.audit_id == audit_id))
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Aún no se ha generado un informe para esta auditoría.",
        )
    return ReportResponse.model_validate(report)


@router.post("/audits/{audit_id}/generate", response_model=ReportResponse)
def generate_audit_report(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> ReportResponse:
    audit = db.get(Audit, audit_id)
    if audit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auditoría no encontrada.")
    project = db.get(Project, audit.project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proyecto no encontrado.")

    report = build_and_save_report(
        db=db,
        audit=audit,
        project=project,
        actor_user_id=current_user.id,
    )
    return ReportResponse.model_validate(report)


@router.get("/audits/{audit_id}/pdf")
def download_report_pdf(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> Response:
    report = db.scalar(select(Report).where(Report.audit_id == audit_id))
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Primero genera el informe de esta auditoría antes de exportar a PDF.",
        )

    pdf_bytes = render_report_pdf(report.summary_json)
    storage = LocalEvidenceStorage()
    blob = storage.save_bytes(
        audit_id=str(audit_id),
        data=pdf_bytes,
        extension="pdf",
        is_redacted=True,
    )
    report.pdf_storage_key = blob.storage_key
    db.commit()

    project_info = report.summary_json.get("project", {})
    raw_name = str(project_info.get("name") or "proyecto")
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_name).strip("_") or "proyecto"
    short_sha = str(project_info.get("commit_sha") or str(audit_id))[:7]
    filename = f"QA_Studio_{safe_name}_{short_sha}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


@router.get("/audits/{audit_id}/gate")
def evaluate_release_quality_gate(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
    allow_conditions: Annotated[bool, Query()] = False,
) -> dict:
    """Puerta de calidad (Quality Gate) para pipelines CI/CD antes de publicar una versión."""
    report = db.scalar(select(Report).where(Report.audit_id == audit_id))
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No existe informe generado para evaluar el Quality Gate de esta auditoría.",
        )

    passed = report.verdict == AuditVerdict.approved or (
        report.verdict == AuditVerdict.approved_with_conditions and allow_conditions
    )

    return {
        "audit_id": str(audit_id),
        "passed": passed,
        "verdict": report.verdict.value,
        "allow_conditions": allow_conditions,
        "open_critical_count": report.open_critical_count,
        "not_tested_critical_count": report.not_tested_critical_count,
        "verdict_reason": report.summary_json.get("verdict_reason", ""),
        "commit_sha": report.summary_json.get("project", {}).get("commit_sha", ""),
    }
