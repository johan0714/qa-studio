import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Audit,
    Finding,
    FindingSeverity,
    Functionality,
    FunctionalityResult,
    Project,
    TestRun,
    TestRunStatus,
    User,
)
from app.db.session import get_db
from app.modules.auth.dependencies import get_current_user

router = APIRouter(prefix="/history", tags=["history"])

_RESULT_RANK: dict[FunctionalityResult, int] = {
    FunctionalityResult.not_tested: 0,
    FunctionalityResult.failed: 1,
    FunctionalityResult.partial: 2,
    FunctionalityResult.works: 3,
}


@router.get("/projects/{project_id}")
def get_project_audit_history(
    project_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> list[dict]:
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proyecto no encontrado.")

    audits = list(
        db.scalars(
            select(Audit)
            .where(Audit.project_id == project_id)
            .order_by(Audit.created_at.desc())
        ).all()
    )
    items: list[dict] = []
    for audit in audits:
        runs = list(db.scalars(select(TestRun).where(TestRun.audit_id == audit.id)).all())
        findings = list(db.scalars(select(Finding).where(Finding.audit_id == audit.id)).all())
        items.append(
            {
                "audit_id": str(audit.id),
                "audit_type": audit.audit_type,
                "branch": audit.branch,
                "commit_sha": audit.commit_sha,
                "status": audit.status.value,
                "verdict": audit.verdict.value if audit.verdict else None,
                "executed_tests": sum(1 for r in runs if r.status != TestRunStatus.not_run),
                "passed_tests": sum(1 for r in runs if r.status == TestRunStatus.passed),
                "failed_tests": sum(
                    1 for r in runs if r.status in {TestRunStatus.failed, TestRunStatus.error}
                ),
                "findings_total": len(findings),
                "critical_findings": sum(
                    1 for f in findings if f.severity == FindingSeverity.critical
                ),
                "created_at": audit.created_at.isoformat() if audit.created_at else None,
                "finished_at": audit.finished_at.isoformat() if audit.finished_at else None,
            }
        )
    return items


@router.get("/compare")
def compare_audits(
    base_audit_id: Annotated[uuid.UUID, Query()],
    target_audit_id: Annotated[uuid.UUID, Query()],
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(get_current_user)],
) -> dict:
    base = db.get(Audit, base_audit_id)
    target = db.get(Audit, target_audit_id)
    if base is None or target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Una o ambas auditorías indicadas no existen.",
        )
    if base.project_id != target.project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Solo se pueden comparar auditorías del mismo proyecto.",
        )

    base_findings = list(db.scalars(select(Finding).where(Finding.audit_id == base.id)).all())
    target_findings = list(db.scalars(select(Finding).where(Finding.audit_id == target.id)).all())

    base_by_fp = {f.fingerprint or f.code: f for f in base_findings}
    target_by_fp = {f.fingerprint or f.code: f for f in target_findings}

    def _brief(f: Finding) -> dict:
        return {
            "code": f.code,
            "title": f.title,
            "severity": f.severity.value,
            "module": f.module,
            "status": f.status.value,
            "fingerprint": f.fingerprint,
        }

    fixed = [_brief(f) for fp, f in base_by_fp.items() if fp not in target_by_fp]
    new = [_brief(f) for fp, f in target_by_fp.items() if fp not in base_by_fp]
    recurring = [_brief(f) for fp, f in target_by_fp.items() if fp in base_by_fp]

    base_fns = {
        (fn.module, fn.name): fn.result
        for fn in db.scalars(select(Functionality).where(Functionality.audit_id == base.id)).all()
    }
    target_fns = {
        (fn.module, fn.name): fn.result
        for fn in db.scalars(select(Functionality).where(Functionality.audit_id == target.id)).all()
    }

    improved: list[dict] = []
    regressed: list[dict] = []
    for key in set(base_fns) & set(target_fns):
        old_res = base_fns[key]
        new_res = target_fns[key]
        if _RESULT_RANK[new_res] > _RESULT_RANK[old_res]:
            improved.append(
                {"module": key[0], "name": key[1], "from": old_res.value, "to": new_res.value}
            )
        elif _RESULT_RANK[new_res] < _RESULT_RANK[old_res]:
            regressed.append(
                {"module": key[0], "name": key[1], "from": old_res.value, "to": new_res.value}
            )

    return {
        "project_id": str(base.project_id),
        "base_audit": {
            "id": str(base.id),
            "branch": base.branch,
            "commit_sha": base.commit_sha,
            "verdict": base.verdict.value if base.verdict else None,
        },
        "target_audit": {
            "id": str(target.id),
            "branch": target.branch,
            "commit_sha": target.commit_sha,
            "verdict": target.verdict.value if target.verdict else None,
        },
        "fixed_findings": fixed,
        "new_findings": new,
        "recurring_findings": recurring,
        "improved_functionalities": improved,
        "regressed_functionalities": regressed,
        "delta_summary": {
            "fixed_count": len(fixed),
            "new_count": len(new),
            "recurring_count": len(recurring),
            "findings_delta": len(target_findings) - len(base_findings),
            "improved_functionalities_count": len(improved),
            "regressed_functionalities_count": len(regressed),
        },
    }
