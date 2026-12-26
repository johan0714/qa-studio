"""Reglas estrictas y deterministas del dictamen final (Sección 11)."""

from dataclasses import dataclass

from app.db.models import (
    AuditPhase,
    AuditVerdict,
    Finding,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    Functionality,
    FunctionalityResult,
    PhaseStatus,
    TestRun,
    TestRunStatus,
)

MANDATORY_DISCLAIMER = (
    "Este informe es un resultado técnico automatizado y asistido; "
    "no constituye una certificación formal de seguridad ni de calidad."
)

_UNRESOLVED_STATUSES = {FindingStatus.open, FindingStatus.in_progress, FindingStatus.fixed}


@dataclass(frozen=True)
class VerdictEvaluation:
    verdict: AuditVerdict
    reason: str
    open_critical_count: int
    not_tested_critical_count: int


def evaluate_verdict(
    phases: list[AuditPhase],
    functionalities: list[Functionality],
    findings: list[Finding],
    test_runs: list[TestRun],
) -> VerdictEvaluation:
    """Evalúa APROBADO, APROBADO CON CONDICIONES o NO APROBADO sin intervención de IA."""
    open_critical_bugs = [
        f
        for f in findings
        if f.finding_kind == FindingKind.confirmed_bug
        and f.severity == FindingSeverity.critical
        and f.status in _UNRESOLVED_STATUSES
    ]
    open_high_or_medium_bugs = [
        f
        for f in findings
        if f.finding_kind == FindingKind.confirmed_bug
        and f.severity in {FindingSeverity.high, FindingSeverity.medium}
        and f.status in _UNRESOLVED_STATUSES
    ]
    open_risks = [
        f
        for f in findings
        if f.finding_kind == FindingKind.potential_risk and f.status in _UNRESOLVED_STATUSES
    ]

    critical_fns = [fn for fn in functionalities if fn.is_critical]
    not_tested_critical = [
        fn for fn in critical_fns if fn.result == FunctionalityResult.not_tested
    ]
    failed_critical = [
        fn for fn in critical_fns if fn.result in {FunctionalityResult.failed, FunctionalityResult.partial}
    ]

    phase_map = {p.phase_number: p.status for p in phases}
    env_or_exec_failed = phase_map.get(3) == PhaseStatus.failed or phase_map.get(5) == PhaseStatus.failed
    effective_runs = [
        r for r in test_runs if r.status in {TestRunStatus.passed, TestRunStatus.failed}
    ]
    failed_runs = [r for r in test_runs if r.status == TestRunStatus.failed]
    env_error_runs = [r for r in test_runs if r.status == TestRunStatus.error]

    if open_critical_bugs:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason=f"Existen {len(open_critical_bugs)} falla(s) crítica(s) comprobada(s) pendiente(s) de verificación.",
            open_critical_count=len(open_critical_bugs),
            not_tested_critical_count=len(not_tested_critical),
        )

    if env_or_exec_failed:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason="No se pudo completar la preparación del entorno aislado (F3) o la ejecución de pruebas (F5).",
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
        )

    if failed_critical:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason=f"{len(failed_critical)} funcionalidad(es) crítica(s) presentaron fallas o funcionamiento parcial.",
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
        )

    if failed_runs:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason=(
                f"{len(failed_runs)} prueba(s) automatizada(s) fallaron durante la ejecución "
                "(incluidas pruebas específicas o suites globales)."
            ),
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
        )

    if not effective_runs:
        reason = (
            f"No se pudo ejecutar ninguna prueba de forma efectiva: "
            f"{len(env_error_runs)} ejecución(es) fallaron por error de entorno del sandbox."
            if env_error_runs
            else "No se ejecutó ninguna prueba verificable en entorno aislado."
        )
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason=reason,
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
        )

    if not_tested_critical:
        return VerdictEvaluation(
            verdict=AuditVerdict.approved_with_conditions,
            reason=(
                f"No se puede emitir APROBADO porque {len(not_tested_critical)} funcionalidad(es) "
                "crítica(s) quedaron sin probar."
            ),
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
        )

    if open_high_or_medium_bugs or open_risks:
        return VerdictEvaluation(
            verdict=AuditVerdict.approved_with_conditions,
            reason=(
                f"Sin fallas críticas abiertas, pero existen {len(open_high_or_medium_bugs)} hallazgo(s) "
                f"altos/medios y {len(open_risks)} riesgo(s) potencial(es) pendientes."
            ),
            open_critical_count=0,
            not_tested_critical_count=0,
        )

    return VerdictEvaluation(
        verdict=AuditVerdict.approved,
        reason="Sin fallas críticas ni altas/medias abiertas y con el 100% de funcionalidades críticas verificadas.",
        open_critical_count=0,
        not_tested_critical_count=0,
    )
