"""Control de acceso por propiedad de proyecto y validación de relaciones en todos los endpoints."""

import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Audit, Evidence, Finding, Project, Report, TestRun, User


def get_owned_project_or_404(db: Session, project_id: uuid.UUID, user: User) -> Project:
    """Devuelve el proyecto únicamente si pertenece al usuario autenticado."""
    project = db.scalar(
        select(Project).where(Project.id == project_id, Project.owner_id == user.id)
    )
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Proyecto no encontrado."
        )
    return project


def get_owned_audit_or_404(db: Session, audit_id: uuid.UUID, user: User) -> Audit:
    """Devuelve la auditoría únicamente si su proyecto pertenece al usuario autenticado."""
    audit = db.scalar(
        select(Audit)
        .join(Project, Audit.project_id == Project.id)
        .where(Audit.id == audit_id, Project.owner_id == user.id)
    )
    if audit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Auditoría no encontrada."
        )
    return audit


def get_owned_finding_or_404(db: Session, finding_id: uuid.UUID, user: User) -> Finding:
    """Devuelve el hallazgo únicamente si pertenece a una auditoría y proyecto del usuario."""
    finding = db.scalar(
        select(Finding)
        .join(Audit, Finding.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(
            Finding.id == finding_id,
            Finding.project_id == Project.id,
            Project.owner_id == user.id,
        )
    )
    if finding is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Hallazgo no encontrado."
        )
    return finding


def get_owned_finding_for_audit_or_404(
    db: Session, finding_id: uuid.UUID, audit_id: uuid.UUID, user: User
) -> Finding:
    """Verifica que el hallazgo existe, pertenece a la auditoría exacta y al propietario."""
    finding = db.scalar(
        select(Finding)
        .join(Audit, Finding.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(
            Finding.id == finding_id,
            Finding.audit_id == audit_id,
            Finding.project_id == Project.id,
            Project.owner_id == user.id,
        )
    )
    if finding is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Hallazgo no encontrado."
        )
    return finding


def get_owned_test_run_or_404(db: Session, test_run_id: uuid.UUID, user: User) -> TestRun:
    """Verifica que una ejecución de prueba pertenece a una auditoría y proyecto del usuario."""
    test_run = db.scalar(
        select(TestRun)
        .join(Audit, TestRun.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(TestRun.id == test_run_id, Project.owner_id == user.id)
    )
    if test_run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ejecución de prueba no encontrada."
        )
    return test_run


def get_owned_test_run_for_audit_or_404(
    db: Session, test_run_id: uuid.UUID, audit_id: uuid.UUID, user: User
) -> TestRun:
    """Verifica que `test_run_id` pertenece exactamente a `audit_id` y al propietario autenticado."""
    test_run = db.scalar(
        select(TestRun)
        .join(Audit, TestRun.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(
            TestRun.id == test_run_id,
            TestRun.audit_id == audit_id,
            Project.owner_id == user.id,
        )
    )
    if test_run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ejecución de prueba no encontrada."
        )
    return test_run


def get_owned_evidence_or_404(db: Session, evidence_id: uuid.UUID, user: User) -> Evidence:
    """Devuelve la evidencia únicamente si su auditoría/proyecto pertenece al usuario autenticado."""
    evidence = db.scalar(
        select(Evidence)
        .join(Audit, Evidence.audit_id == Audit.id)
        .join(Project, Audit.project_id == Project.id)
        .where(Evidence.id == evidence_id, Project.owner_id == user.id)
    )
    if evidence is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Evidencia no encontrada."
        )
    return evidence


def get_owned_report_by_audit_or_404(
    db: Session,
    audit_id: uuid.UUID,
    user: User,
    *,
    not_found_detail: str = "Aún no se ha generado un informe para esta auditoría.",
) -> Report:
    """Verifica propiedad de la auditoría antes de consultar su informe."""
    get_owned_audit_or_404(db, audit_id, user)
    report = db.scalar(select(Report).where(Report.audit_id == audit_id))
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    return report
