import uuid

from app.db.models import Audit, Project
from app.db.session import SessionLocal
from app.modules.engine.executor import run_execution_phases_f5_and_f8
from app.modules.engine.orchestrator import run_planning_phases_f1_to_f4
from app.workers.celery_app import celery_app


@celery_app.task(name="qa_studio.run_audit_planning")
def run_audit_planning_task(audit_id: str) -> dict:
    with SessionLocal() as db:
        audit = db.get(Audit, uuid.UUID(audit_id))
        if audit is None:
            return {"status": "not_found", "audit_id": audit_id}
        project = db.get(Project, audit.project_id)
        if project is None:
            return {"status": "project_not_found", "audit_id": audit_id}
        updated = run_planning_phases_f1_to_f4(db=db, audit=audit, project=project)
        return {"audit_id": str(updated.id), "status": updated.status.value}


@celery_app.task(name="qa_studio.run_audit_execution")
def run_audit_execution_task(audit_id: str) -> dict:
    with SessionLocal() as db:
        audit = db.get(Audit, uuid.UUID(audit_id))
        if audit is None:
            return {"status": "not_found", "audit_id": audit_id}
        project = db.get(Project, audit.project_id)
        if project is None:
            return {"status": "project_not_found", "audit_id": audit_id}
        updated = run_execution_phases_f5_and_f8(db=db, audit=audit, project=project)
        return {"audit_id": str(updated.id), "status": updated.status.value}
