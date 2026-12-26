"""Orquestador determinista de Fases 1–4 del Motor de Auditoría (Hito 3)."""

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import (
    Audit,
    AuditEvent,
    AuditPhase,
    AuditStatus,
    Functionality,
    FunctionalityOrigin,
    FunctionalityResult,
    PhaseStatus,
    Project,
    ProjectBusinessRule,
    TestCase,
)
from app.modules.engine.adapters.python_web import PythonWebAdapter
from app.modules.engine.adapters.registry import select_adapter
from app.modules.github.router import resolve_token_for_installation
from app.modules.github.service import GitHubIntegrationError, fetch_repo_tree
from app.modules.projects.detector import detect_stack_from_files
from app.modules.sandbox.manager import (
    SandboxManager,
    get_default_sandbox_manager,
    inspect_host_sandbox_capability,
)
from app.modules.sandbox.policy import SandboxLimits, SandboxSpec, validate_sandbox_spec


def emit_event(
    db: Session,
    audit_id,
    phase_number: int,
    event_type: str,
    message: str,
    level: str = "info",
    payload: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        audit_id=audit_id,
        phase_number=phase_number,
        level=level,
        event_type=event_type,
        message=message,
        payload=payload or {},
    )
    db.add(event)
    return event


def _get_phase(db: Session, audit_id, phase_number: int) -> AuditPhase:
    phase = db.scalar(
        select(AuditPhase).where(
            AuditPhase.audit_id == audit_id,
            AuditPhase.phase_number == phase_number,
        )
    )
    if phase is None:
        raise RuntimeError(f"Fase {phase_number} no inicializada para la auditoría {audit_id}.")
    return phase


def run_planning_phases_f1_to_f4(
    db: Session,
    audit: Audit,
    project: Project,
    sandbox_manager: SandboxManager | None = None,
) -> Audit:
    """Ejecuta F1 (Reconocimiento), F2 (Arquitectura), F3 (Entorno aislado) y F4 (Plan de pruebas)."""
    manager = sandbox_manager or get_default_sandbox_manager()
    settings = get_settings()

    audit.status = AuditStatus.running
    if audit.started_at is None:
        audit.started_at = datetime.now(UTC)

    # Limpia resultados previos de F2/F4 si se re-ejecuta la planificación sobre la misma auditoría.
    db.execute(delete(TestCase).where(TestCase.audit_id == audit.id))
    db.execute(delete(Functionality).where(Functionality.audit_id == audit.id))

    # --- FASE 1: Conexión y reconocimiento ---
    p1 = _get_phase(db, audit.id, 1)
    p1.status = PhaseStatus.running
    p1.started_at = datetime.now(UTC)
    audit.current_phase = 1
    emit_event(db, audit.id, 1, "phase.started", "Iniciando Fase 1: Conexión y reconocimiento.")

    if not project.repo_owner or not project.repo_name:
        p1.status = PhaseStatus.failed
        p1.finished_at = datetime.now(UTC)
        p1.summary = {"error": "El proyecto no tiene repositorio GitHub configurado."}
        audit.status = AuditStatus.failed
        audit.finished_at = datetime.now(UTC)
        emit_event(
            db,
            audit.id,
            1,
            "phase.failed",
            "No se puede ejecutar F1: el proyecto no tiene repositorio GitHub conectado.",
            level="error",
        )
        db.commit()
        return audit

    try:
        token = resolve_token_for_installation(db, project.github_installation_id)
        tree = fetch_repo_tree(project.repo_owner, project.repo_name, audit.branch, token=token)
    except GitHubIntegrationError as exc:
        p1.status = PhaseStatus.failed
        p1.finished_at = datetime.now(UTC)
        p1.summary = {"error": str(exc)}
        audit.status = AuditStatus.failed
        audit.finished_at = datetime.now(UTC)
        emit_event(db, audit.id, 1, "phase.failed", f"Error en F1: {exc}", level="error")
        db.commit()
        return audit

    files: list[str] = tree["files"]
    audit.commit_sha = tree["commit_sha"]
    detected = detect_stack_from_files(files)
    p1.status = PhaseStatus.completed
    p1.finished_at = datetime.now(UTC)
    p1.summary = {
        "branch": tree["branch"],
        "commit_sha": tree["commit_sha"],
        "files_scanned": len(files),
        "detected_language": detected["language"],
        "detected_framework": detected["framework"],
        "missing_fields": detected["missing_fields"],
    }
    emit_event(
        db,
        audit.id,
        1,
        "phase.completed",
        f"Fase 1 completada. Commit fijado: {audit.commit_sha[:10]} ({len(files)} archivos).",
        payload={"commit_sha": audit.commit_sha, "files_scanned": len(files)},
    )

    # --- FASE 2: Análisis de arquitectura ---
    p2 = _get_phase(db, audit.id, 2)
    p2.status = PhaseStatus.running
    p2.started_at = datetime.now(UTC)
    audit.current_phase = 2
    emit_event(db, audit.id, 2, "phase.started", "Iniciando Fase 2: Análisis de arquitectura.")

    adapter = select_adapter(files) or PythonWebAdapter()
    arch_summary = adapter.analyze_architecture(files)
    critical_keywords = tuple(audit.config_snapshot.get("critical_functionalities", []))
    discovered = adapter.discover_functionalities(files, critical_keywords=critical_keywords)

    fn_map: dict[str, Functionality] = {}
    for item in discovered:
        fn_row = Functionality(
            audit_id=audit.id,
            module=item.module,
            name=item.name,
            description=item.description,
            origin=FunctionalityOrigin.code_detected,
            is_critical=item.is_critical,
            result=FunctionalityResult.not_tested,
        )
        db.add(fn_row)
        db.flush()
        fn_map[item.name] = fn_row

    p2.status = PhaseStatus.completed
    p2.finished_at = datetime.now(UTC)
    p2.summary = {
        **arch_summary,
        "functionalities_code_detected": len(discovered),
        "functionalities_runtime_verified": 0,
    }
    emit_event(
        db,
        audit.id,
        2,
        "phase.completed",
        f"Fase 2 completada: {len(discovered)} funcionalidades detectadas por código (0 verificadas en ejecución).",
        payload={"adapter": adapter.name, "functionalities_count": len(discovered)},
    )

    # --- FASE 3: Preparación del entorno aislado ---
    p3 = _get_phase(db, audit.id, 3)
    p3.status = PhaseStatus.running
    p3.started_at = datetime.now(UTC)
    audit.current_phase = 3
    emit_event(db, audit.id, 3, "phase.started", "Iniciando Fase 3: Verificación del entorno aislado.")

    spec = SandboxSpec(
        sandbox_id=f"qa-{str(audit.id)[:8]}",
        audit_id=str(audit.id),
        project_id=str(project.id),
        image="qa-studio-runner:base",
        runtime=settings.sandbox_runtime,
        limits=SandboxLimits(
            cpu_limit=float(settings.sandbox_default_cpu_limit),
            memory_mb=settings.sandbox_default_memory_mb,
            timeout_seconds=min(audit.timeout_seconds, 3600),
        ),
    )
    validate_sandbox_spec(spec)

    allow_plan_without_sandbox = bool(audit.config_snapshot.get("allow_plan_without_sandbox", False))
    if not manager.is_available():
        diag_reason = ""
        if sandbox_manager is None:
            cap = inspect_host_sandbox_capability()
            diag_reason = str(cap.get("reason") or "").strip()
        p3.finished_at = datetime.now(UTC)
        if allow_plan_without_sandbox:
            p3.status = PhaseStatus.skipped
            p3.summary = {
                "sandbox_ready": False,
                "reason": diag_reason
                or "Sandbox Linux (gVisor/microVM) no disponible en este host; omitido únicamente para generar el plan F4.",
            }
            emit_event(
                db,
                audit.id,
                3,
                "phase.skipped",
                "Fase 3 omitida en modo planificación: no hay sandbox Linux aislado disponible en este host."
                + (f" Detalle: {diag_reason}" if diag_reason else ""),
                level="warning",
            )
        else:
            p3.status = PhaseStatus.failed
            p3.summary = {
                "sandbox_ready": False,
                "reason": diag_reason
                or "Fail-closed (Sección 13): no existe runtime Linux aislado (gVisor/microVM) en este host.",
            }
            audit.status = AuditStatus.failed
            audit.finished_at = datetime.now(UTC)
            emit_event(
                db,
                audit.id,
                3,
                "phase.failed",
                "Fase 3 fallida (fail-closed): no hay entorno Linux aislado disponible para ejecutar código de terceros."
                + (f" Detalle: {diag_reason}" if diag_reason else ""),
                level="error",
            )
            db.commit()
            return audit
    else:
        p3.status = PhaseStatus.completed
        p3.finished_at = datetime.now(UTC)
        p3.summary = {"sandbox_ready": True, "sandbox_id": spec.sandbox_id, "runtime": spec.runtime}
        emit_event(
            db,
            audit.id,
            3,
            "phase.completed",
            f"Fase 3 completada: entorno aislado {spec.sandbox_id} ({spec.runtime}) validado.",
        )

    # --- FASE 4: Inventario y planificación de pruebas ---
    p4 = _get_phase(db, audit.id, 4)
    p4.status = PhaseStatus.running
    p4.started_at = datetime.now(UTC)
    audit.current_phase = 4
    emit_event(db, audit.id, 4, "phase.started", "Iniciando Fase 4: Planificación de pruebas.")

    business_rules = list(
        db.scalars(
            select(ProjectBusinessRule)
            .where(ProjectBusinessRule.project_id == project.id)
            .order_by(ProjectBusinessRule.created_at.asc())
        ).all()
    )
    planned_cases = adapter.build_test_plan(discovered, business_rules)
    pending_confirmations = 0

    for item in planned_cases:
        fn_obj = fn_map.get(item.functionality_name)
        if item.requires_rule_confirmation and not item.rule_confirmed:
            pending_confirmations += 1
        db.add(
            TestCase(
                audit_id=audit.id,
                functionality_id=fn_obj.id if fn_obj is not None else None,
                category=item.category,
                title=item.title,
                preconditions=item.preconditions,
                inputs=item.inputs,
                expected_result=item.expected_result,
                requires_rule_confirmation=item.requires_rule_confirmation,
                rule_confirmed=item.rule_confirmed,
                runner_type=item.runner_type,
            )
        )

    p4.status = PhaseStatus.completed
    p4.finished_at = datetime.now(UTC)
    p4.summary = {
        "planned_test_cases": len(planned_cases),
        "pending_rule_confirmations": pending_confirmations,
    }

    if pending_confirmations > 0:
        audit.status = AuditStatus.awaiting_confirmation
        emit_event(
            db,
            audit.id,
            4,
            "audit.awaiting_confirmation",
            f"Fase 4 completada con {len(planned_cases)} pruebas planificadas. "
            f"Se requiere confirmar {pending_confirmations} regla(s) de negocio antes de ejecutar F5.",
            level="warning",
            payload={"pending_rule_confirmations": pending_confirmations},
        )
    else:
        audit.status = AuditStatus.queued
        emit_event(
            db,
            audit.id,
            4,
            "phase.completed",
            f"Fase 4 completada: {len(planned_cases)} pruebas planificadas y listas para ejecución (Hito 4).",
            payload={"planned_test_cases": len(planned_cases)},
        )

    db.commit()
    db.refresh(audit)
    return audit
