import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    Audit,
    AuditEvent,
    AuditPhase,
    AuditStatus,
    Finding,
    FindingSeverity,
    Functionality,
    PlatformAuditLog,
    Project,
    ProjectBusinessRule,
    TestCase,
    TestRun,
    TestRunStatus,
    User,
    UserRole,
)
from app.db.session import get_db
from app.modules.audits.schemas import (
    AuditCreateRequest,
    AuditDetailResponse,
    AuditEventResponse,
    AuditPhaseResponse,
    AuditProgressResponse,
    AuditResponse,
    ConfirmRulesRequest,
    FunctionalityResponse,
    TestCaseResponse,
)
from app.modules.auth.dependencies import get_current_user, require_roles
from app.modules.auth.ownership import get_owned_audit_or_404, get_owned_project_or_404
from app.modules.engine.executor import UnconfirmedRulesError, run_execution_phases_f5_and_f8
from app.modules.engine.orchestrator import emit_event, run_planning_phases_f1_to_f4
from app.modules.engine.phases import AUDIT_PHASE_DEFINITIONS, initial_phase_status
from app.modules.sandbox.manager import SandboxUnavailableError
from app.modules.sandbox.redaction import redact_secrets

router = APIRouter(prefix="/audits", tags=["audits"])


def _build_audit_detail(db: Session, audit: Audit) -> AuditDetailResponse:
    phases = db.scalars(
        select(AuditPhase)
        .where(AuditPhase.audit_id == audit.id)
        .order_by(AuditPhase.phase_number.asc())
    ).all()
    functionalities = db.scalars(
        select(Functionality)
        .where(Functionality.audit_id == audit.id)
        .order_by(Functionality.module.asc(), Functionality.name.asc())
    ).all()
    test_cases = db.scalars(select(TestCase).where(TestCase.audit_id == audit.id)).all()
    events = db.scalars(
        select(AuditEvent).where(AuditEvent.audit_id == audit.id).order_by(AuditEvent.id.asc())
    ).all()

    return AuditDetailResponse(
        audit=AuditResponse.model_validate(audit),
        phases=[AuditPhaseResponse.model_validate(p) for p in phases],
        functionalities=[FunctionalityResponse.model_validate(f) for f in functionalities],
        test_cases=[TestCaseResponse.model_validate(tc) for tc in test_cases],
        events=[AuditEventResponse.model_validate(ev) for ev in events],
    )


@router.get("", response_model=list[AuditResponse])
def list_audits(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    project_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[AuditResponse]:
    stmt = (
        select(Audit)
        .join(Project, Audit.project_id == Project.id)
        .where(Project.owner_id == current_user.id)
        .order_by(Audit.created_at.desc())
    )
    if project_id is not None:
        get_owned_project_or_404(db, project_id, current_user)
        stmt = stmt.where(Audit.project_id == project_id)
    audits = db.scalars(stmt).all()
    return [AuditResponse.model_validate(a) for a in audits]


@router.post("", response_model=AuditDetailResponse, status_code=status.HTTP_201_CREATED)
def create_audit(
    payload: AuditCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    project = get_owned_project_or_404(db, payload.project_id, current_user)

    target_branch = (payload.branch or project.target_branch or "main").strip()
    config_snapshot = {
        "priority_modules": payload.priority_modules,
        "critical_functionalities": payload.critical_functionalities,
        "authorized_exclusions": payload.authorized_exclusions,
        "fake_data_enabled": payload.fake_data_enabled,
        "simulated_users_count": payload.simulated_users_count,
        "allow_plan_without_sandbox": payload.allow_plan_without_sandbox,
    }

    audit = Audit(
        project_id=project.id,
        created_by=current_user.id,
        audit_type=payload.audit_type,
        branch=target_branch,
        status=AuditStatus.queued,
        current_phase=0,
        config_snapshot=config_snapshot,
        timeout_seconds=payload.timeout_seconds,
    )
    db.add(audit)
    db.flush()

    for phase_def in AUDIT_PHASE_DEFINITIONS:
        db.add(
            AuditPhase(
                audit_id=audit.id,
                phase_number=phase_def.number,
                name=phase_def.name,
                status=initial_phase_status(phase_def),
                summary={"note": phase_def.note} if phase_def.note else {},
            )
        )

    emit_event(
        db,
        audit.id,
        0,
        "audit.created",
        f"Auditoría '{payload.audit_type}' creada para rama '{target_branch}'.",
    )
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="audit.create",
            resource_type="audit",
            resource_id=str(audit.id),
            metadata_json={"project_id": str(project.id), "branch": target_branch},
        )
    )
    db.commit()
    db.refresh(audit)
    return _build_audit_detail(db, audit)


@router.get("/{audit_id}", response_model=AuditDetailResponse)
def get_audit_detail(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    return _build_audit_detail(db, audit)


@router.get("/{audit_id}/progress", response_model=AuditProgressResponse)
def get_audit_progress(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AuditProgressResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    planned = db.scalar(select(func.count(TestCase.id)).where(TestCase.audit_id == audit.id)) or 0
    runs = list(db.scalars(select(TestRun).where(TestRun.audit_id == audit.id)).all())

    attempted = sum(1 for r in runs if r.status != TestRunStatus.not_run)
    passed = sum(1 for r in runs if r.status == TestRunStatus.passed)
    failed = sum(1 for r in runs if r.status == TestRunStatus.failed)
    executed = passed + failed
    pending = max(0, planned - attempted)

    findings_count = db.scalar(select(func.count(Finding.id)).where(Finding.audit_id == audit.id)) or 0
    critical_count = (
        db.scalar(
            select(func.count(Finding.id)).where(
                Finding.audit_id == audit.id,
                Finding.severity == FindingSeverity.critical,
            )
        )
        or 0
    )

    elapsed_seconds = 0
    if audit.started_at is not None:
        end_ref = audit.finished_at or datetime.now(UTC)
        start_aware = (
            audit.started_at.replace(tzinfo=UTC)
            if audit.started_at.tzinfo is None
            else audit.started_at
        )
        end_aware = end_ref.replace(tzinfo=UTC) if end_ref.tzinfo is None else end_ref
        elapsed_seconds = max(0, int((end_aware - start_aware).total_seconds()))

    # Nunca mostrar porcentajes ficticios cuando no hay plan cerrado
    progress_percent = round((executed / planned) * 100.0, 1) if planned > 0 else None

    return AuditProgressResponse(
        audit_id=audit.id,
        status=audit.status,
        current_phase=audit.current_phase,
        branch=audit.branch,
        commit_sha=audit.commit_sha,
        started_at=audit.started_at,
        finished_at=audit.finished_at,
        elapsed_seconds=elapsed_seconds,
        planned_tests=planned,
        executed_tests=executed,
        passed_tests=passed,
        failed_tests=failed,
        pending_tests=pending,
        findings_count=findings_count,
        critical_findings_count=critical_count,
        progress_percent=progress_percent,
    )


@router.get("/{audit_id}/events/stream")
def stream_audit_events(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    after_id: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    cursor = after_id
    if last_event_id and last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))

    events = list(
        db.scalars(
            select(AuditEvent)
            .where(AuditEvent.audit_id == audit.id, AuditEvent.id > cursor)
            .order_by(AuditEvent.id.asc())
        ).all()
    )

    def _event_generator():
        for ev in events:
            payload = {
                "id": ev.id,
                "phase_number": ev.phase_number,
                "level": ev.level,
                "event_type": ev.event_type,
                "message": ev.message,
                "payload": ev.payload,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            yield f"id: {ev.id}\nevent: audit_event\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        yield (
            f"event: audit_state\n"
            f"data: {json.dumps({'status': audit.status.value, 'current_phase': audit.current_phase})}\n\n"
        )

    return StreamingResponse(_event_generator(), media_type="text/event-stream")


@router.get("/{audit_id}/logs/download")
def download_audit_logs(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    events = list(
        db.scalars(
            select(AuditEvent).where(AuditEvent.audit_id == audit.id).order_by(AuditEvent.id.asc())
        ).all()
    )
    lines = [
        f"# QA Studio Audit Log — {audit.id}",
        f"# Branch: {audit.branch} | Commit: {audit.commit_sha or 'N/A'} | Status: {audit.status.value}",
        "",
    ]
    for ev in events:
        ts = ev.created_at.isoformat() if ev.created_at else ""
        lines.append(f"[{ts}] [F{ev.phase_number}] [{ev.level.upper()}] {ev.event_type}: {ev.message}")

    content = redact_secrets("\n".join(lines) + "\n")
    filename = f"qa-studio-audit-{str(audit.id)[:8]}.log"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{audit_id}/run-planning", response_model=AuditDetailResponse)
def run_audit_planning(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    if audit.status == AuditStatus.cancelled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se puede planificar una auditoría cancelada.",
        )
    project = get_owned_project_or_404(db, audit.project_id, current_user)

    run_planning_phases_f1_to_f4(db=db, audit=audit, project=project)
    return _build_audit_detail(db, audit)


@router.post("/{audit_id}/run-execution", response_model=AuditDetailResponse)
def run_audit_execution(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    if audit.status == AuditStatus.cancelled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se puede ejecutar una auditoría cancelada.",
        )
    project = get_owned_project_or_404(db, audit.project_id, current_user)

    try:
        run_execution_phases_f5_and_f8(db=db, audit=audit, project=project)
    except UnconfirmedRulesError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SandboxUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return _build_audit_detail(db, audit)


@router.post("/{audit_id}/confirm-rules", response_model=AuditDetailResponse)
def confirm_audit_rules(
    audit_id: uuid.UUID,
    payload: ConfirmRulesRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    now = datetime.now(UTC)

    rules_stmt = select(ProjectBusinessRule).where(
        ProjectBusinessRule.project_id == audit.project_id
    )
    if not payload.confirm_all_pending and payload.rule_ids:
        rules_stmt = rules_stmt.where(ProjectBusinessRule.id.in_(payload.rule_ids))

    confirmed_ids: set[str] = set()
    for rule in db.scalars(rules_stmt).all():
        if not rule.confirmed_by_user:
            rule.confirmed_by_user = True
            rule.confirmed_at = now
        confirmed_ids.add(str(rule.id))

    pending_cases = db.scalars(
        select(TestCase).where(
            TestCase.audit_id == audit.id,
            TestCase.requires_rule_confirmation.is_(True),
            TestCase.rule_confirmed.is_(False),
        )
    ).all()
    still_pending = 0
    for tc in pending_cases:
        rule_id = str(tc.inputs.get("business_rule_id", ""))
        if payload.confirm_all_pending or rule_id in confirmed_ids:
            tc.rule_confirmed = True
        else:
            still_pending += 1

    if still_pending == 0 and audit.status == AuditStatus.awaiting_confirmation:
        audit.status = AuditStatus.queued

    emit_event(
        db,
        audit.id,
        4,
        "audit.rules_confirmed",
        f"Reglas de negocio confirmadas por {current_user.email}. Pendientes restantes: {still_pending}.",
    )
    db.commit()
    db.refresh(audit)
    return _build_audit_detail(db, audit)


@router.post("/{audit_id}/cancel", response_model=AuditDetailResponse)
def cancel_audit(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    if audit.status in {AuditStatus.completed, AuditStatus.cancelled}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"La auditoría ya se encuentra en estado '{audit.status.value}'.",
        )
    audit.status = AuditStatus.cancelled
    audit.finished_at = datetime.now(UTC)
    emit_event(
        db,
        audit.id,
        audit.current_phase,
        "audit.cancelled",
        f"Auditoría cancelada por {current_user.email}.",
        level="warning",
    )
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="audit.cancel",
            resource_type="audit",
            resource_id=str(audit.id),
            metadata_json={},
        )
    )
    db.commit()
    db.refresh(audit)
    return _build_audit_detail(db, audit)


@router.post("/{audit_id}/pause", response_model=AuditDetailResponse)
def pause_audit(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    if audit.status not in {AuditStatus.queued, AuditStatus.running}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"No es seguro pausar una auditoría en estado '{audit.status.value}'.",
        )
    audit.status = AuditStatus.paused
    emit_event(
        db,
        audit.id,
        audit.current_phase,
        "audit.paused",
        f"Auditoría pausada de forma segura por {current_user.email}.",
        level="warning",
    )
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="audit.pause",
            resource_type="audit",
            resource_id=str(audit.id),
            metadata_json={"phase": audit.current_phase},
        )
    )
    db.commit()
    db.refresh(audit)
    return _build_audit_detail(db, audit)


@router.post("/{audit_id}/resume", response_model=AuditDetailResponse)
def resume_audit(
    audit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles(UserRole.admin, UserRole.auditor))],
) -> AuditDetailResponse:
    audit = get_owned_audit_or_404(db, audit_id, current_user)
    if audit.status != AuditStatus.paused:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden reanudar auditorías en estado 'paused'.",
        )
    audit.status = AuditStatus.queued
    emit_event(
        db,
        audit.id,
        audit.current_phase,
        "audit.resumed",
        f"Auditoría reanudada por {current_user.email}.",
    )
    db.add(
        PlatformAuditLog(
            actor_user_id=current_user.id,
            action="audit.resume",
            resource_type="audit",
            resource_id=str(audit.id),
            metadata_json={"phase": audit.current_phase},
        )
    )
    db.commit()
    db.refresh(audit)
    return _build_audit_detail(db, audit)
