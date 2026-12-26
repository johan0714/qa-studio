import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Audit,
    AuditPhase,
    Evidence,
    Finding,
    Functionality,
    FunctionalityResult,
    PhaseStatus,
    PlatformAuditLog,
    Project,
    Report,
    TestCase,
    TestRun,
    TestRunStatus,
)
from app.modules.engine.orchestrator import emit_event
from app.modules.findings.explainer import explain_finding_plainly
from app.modules.reports.verdict import MANDATORY_DISCLAIMER, evaluate_verdict


def build_and_save_report(
    db: Session,
    audit: Audit,
    project: Project,
    actor_user_id: uuid.UUID | None = None,
) -> Report:
    """Consolida resultados reales, evalúa el dictamen determinista y crea/actualiza Report (F11)."""
    phases = list(
        db.scalars(
            select(AuditPhase)
            .where(AuditPhase.audit_id == audit.id)
            .order_by(AuditPhase.phase_number.asc())
        ).all()
    )
    functionalities = list(
        db.scalars(select(Functionality).where(Functionality.audit_id == audit.id)).all()
    )
    test_cases = list(db.scalars(select(TestCase).where(TestCase.audit_id == audit.id)).all())
    test_runs = list(db.scalars(select(TestRun).where(TestRun.audit_id == audit.id)).all())
    findings = list(db.scalars(select(Finding).where(Finding.audit_id == audit.id)).all())
    evidences = list(db.scalars(select(Evidence).where(Evidence.audit_id == audit.id)).all())

    evaluation = evaluate_verdict(
        phases=phases,
        functionalities=functionalities,
        findings=findings,
        test_runs=test_runs,
    )

    attempted_runs = [r for r in test_runs if r.status != TestRunStatus.not_run]
    passed_runs = [r for r in attempted_runs if r.status == TestRunStatus.passed]
    failed_runs = [r for r in attempted_runs if r.status == TestRunStatus.failed]
    infra_error_runs = [r for r in attempted_runs if r.status == TestRunStatus.error]
    effective_executed_runs = passed_runs + failed_runs
    p5 = next((p for p in phases if p.phase_number == 5), None)
    global_suite_results = (
        list(p5.summary.get("global_suites", []))
        if p5 is not None and isinstance(p5.summary, dict)
        else []
    )

    summary_json = {
        "disclaimer": MANDATORY_DISCLAIMER,
        "project": {
            "id": str(project.id),
            "name": project.name,
            "repository": f"{project.repo_owner}/{project.repo_name}".strip("/"),
            "branch": audit.branch,
            "commit_sha": audit.commit_sha,
        },
        "verdict": evaluation.verdict.value,
        "gate_status": evaluation.gate_status,
        "verdict_reason": evaluation.reason,
        "test_matrix": {
            "planned": len(test_cases),
            "executed": len(effective_executed_runs),
            "passed": len(passed_runs),
            "failed": len(failed_runs),
            "infra_errors": len(infra_error_runs),
            "not_run": max(0, len(test_cases) - len(attempted_runs)),
        },
        "global_suite_results": global_suite_results,
        "functionalities_inventory": [
            {
                "module": fn.module,
                "name": fn.name,
                "origin": fn.origin.value,
                "is_critical": fn.is_critical,
                "result": fn.result.value,
            }
            for fn in functionalities
        ],
        "untested_functionalities": [
            fn.name for fn in functionalities if fn.result == FunctionalityResult.not_tested
        ],
        "findings_summary": {
            "total": len(findings),
            "by_severity": {
                sev: sum(1 for f in findings if f.severity.value == sev)
                for sev in ("critical", "high", "medium", "low")
            },
            "by_kind": {
                kind: sum(1 for f in findings if f.finding_kind.value == kind)
                for kind in ("confirmed_bug", "potential_risk", "recommendation")
            },
            "items": [
                {
                    "code": f.code,
                    "title": f.title,
                    "severity": f.severity.value,
                    "kind": f.finding_kind.value,
                    "status": f.status.value,
                    "module": f.module,
                    "suggested_fix": f.suggested_fix,
                    "plain_explanation": explain_finding_plainly(
                        title=f.title,
                        description=f.description,
                        module=f.module,
                        functionality_name=f.functionality_name,
                        finding_kind=f.finding_kind,
                        severity=f.severity,
                        actual_result=f.actual_result,
                    ),
                }
                for f in findings
            ],
        },
        "evidences_count": len(evidences),
        "phases_coverage": [
            {
                "phase_number": p.phase_number,
                "name": p.name,
                "status": p.status.value,
            }
            for p in phases
        ],
        "not_executed_sections_note": [
            p.name
            for p in phases
            if p.status in {PhaseStatus.not_in_scope, PhaseStatus.pending, PhaseStatus.skipped}
        ],
    }

    existing = db.scalar(select(Report).where(Report.audit_id == audit.id))
    now = datetime.now(UTC)
    if existing is not None:
        existing.verdict = evaluation.verdict
        existing.summary_json = dict(summary_json)
        existing.not_tested_critical_count = evaluation.not_tested_critical_count
        existing.open_critical_count = evaluation.open_critical_count
        existing.generated_at = now
        report = existing
    else:
        report = Report(
            audit_id=audit.id,
            verdict=evaluation.verdict,
            summary_json=summary_json,
            not_tested_critical_count=evaluation.not_tested_critical_count,
            open_critical_count=evaluation.open_critical_count,
            generated_at=now,
        )
        db.add(report)

    audit.verdict = evaluation.verdict
    audit.verdict_reason = evaluation.reason
    audit.current_phase = 11

    p11 = next((p for p in phases if p.phase_number == 11), None)
    if p11 is not None:
        p11.status = PhaseStatus.completed
        p11.started_at = p11.started_at or now
        p11.finished_at = now
        p11.summary = {"verdict": evaluation.verdict.value}

    emit_event(
        db,
        audit.id,
        11,
        "report.generated",
        f"Informe actualizado. Dictamen: {evaluation.verdict.value.upper()} — {evaluation.reason}",
    )
    if actor_user_id is not None:
        db.add(
            PlatformAuditLog(
                actor_user_id=actor_user_id,
                action="report.generate",
                resource_type="audit",
                resource_id=str(audit.id),
                metadata_json={"verdict": evaluation.verdict.value},
            )
        )
    db.commit()
    db.refresh(report)
    return report
