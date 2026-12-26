"""Reglas estrictas y deterministas del dictamen final (Sección 11) y Quality Gate (Fase 5)."""

from dataclasses import dataclass
from typing import Literal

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
    TestCase,
    TestRun,
    TestRunStatus,
)

MANDATORY_DISCLAIMER = (
    "Este informe es un resultado técnico automatizado y asistido; "
    "no constituye una certificación formal de seguridad ni de calidad."
)

GateStatus = Literal["APPROVED", "NOT_APPROVED", "INCOMPLETE"]

_UNRESOLVED_STATUSES = {FindingStatus.open, FindingStatus.in_progress, FindingStatus.fixed}


@dataclass(frozen=True)
class VerdictEvaluation:
    verdict: AuditVerdict
    reason: str
    open_critical_count: int
    not_tested_critical_count: int
    open_high_count: int = 0
    gate_status: GateStatus = "NOT_APPROVED"


@dataclass(frozen=True)
class QualityGateEvaluation:
    passed: bool
    gate_status: GateStatus
    verdict: AuditVerdict
    policy_profile: Literal["production_strict", "development_diagnostic"]
    environment: str
    reason: str
    blocking_reasons: tuple[str, ...]
    open_critical_count: int
    open_high_count: int
    open_medium_or_risk_count: int
    failed_tests_count: int
    infra_error_tests_count: int
    unexecuted_tests_count: int
    not_tested_critical_count: int
    effective_executed_tests_count: int
    development_intermediate_state: str | None = None
    client_override_rejected: bool = False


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
    open_high_bugs = [
        f
        for f in findings
        if f.finding_kind == FindingKind.confirmed_bug
        and f.severity == FindingSeverity.high
        and f.status in _UNRESOLVED_STATUSES
    ]
    open_medium_bugs = [
        f
        for f in findings
        if f.finding_kind == FindingKind.confirmed_bug
        and f.severity == FindingSeverity.medium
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
        fn
        for fn in critical_fns
        if fn.result in {FunctionalityResult.failed, FunctionalityResult.partial}
    ]

    phase_map = {p.phase_number: p.status for p in phases}
    env_or_exec_failed = (
        phase_map.get(3) == PhaseStatus.failed or phase_map.get(5) == PhaseStatus.failed
    )
    effective_runs = [
        r for r in test_runs if r.status in {TestRunStatus.passed, TestRunStatus.failed}
    ]
    failed_runs = [r for r in test_runs if r.status == TestRunStatus.failed]
    env_error_runs = [r for r in test_runs if r.status == TestRunStatus.error]
    not_run_runs = [r for r in test_runs if r.status == TestRunStatus.not_run]

    if open_critical_bugs:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason=f"Existen {len(open_critical_bugs)} falla(s) crítica(s) comprobada(s) pendiente(s) de verificación.",
            open_critical_count=len(open_critical_bugs),
            not_tested_critical_count=len(not_tested_critical),
            open_high_count=len(open_high_bugs),
            gate_status="NOT_APPROVED",
        )

    if env_or_exec_failed:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason="No se pudo completar la preparación del entorno aislado (F3) o la ejecución de pruebas (F5).",
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
            open_high_count=len(open_high_bugs),
            gate_status="NOT_APPROVED",
        )

    if failed_critical:
        return VerdictEvaluation(
            verdict=AuditVerdict.not_approved,
            reason=f"{len(failed_critical)} funcionalidad(es) crítica(s) presentaron fallas o funcionamiento parcial.",
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
            open_high_count=len(open_high_bugs),
            gate_status="NOT_APPROVED",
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
            open_high_count=len(open_high_bugs),
            gate_status="NOT_APPROVED",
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
            open_high_count=len(open_high_bugs),
            gate_status="INCOMPLETE",
        )

    if env_error_runs or not_run_runs:
        return VerdictEvaluation(
            verdict=AuditVerdict.approved_with_conditions,
            reason=(
                f"Verificación incompleta: {len(env_error_runs)} prueba(s) con error de infraestructura "
                f"y {len(not_run_runs)} prueba(s) no ejecutada(s)."
            ),
            open_critical_count=0,
            not_tested_critical_count=len(not_tested_critical),
            open_high_count=len(open_high_bugs),
            gate_status="INCOMPLETE",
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
            open_high_count=len(open_high_bugs),
            gate_status="INCOMPLETE",
        )

    if open_high_bugs:
        return VerdictEvaluation(
            verdict=AuditVerdict.approved_with_conditions,
            reason=(
                f"Sin fallas críticas abiertas, pero existen {len(open_high_bugs)} falla(s) alta(s) "
                "pendiente(s) que bloquean la aprobación de producción."
            ),
            open_critical_count=0,
            not_tested_critical_count=0,
            open_high_count=len(open_high_bugs),
            gate_status="NOT_APPROVED",
        )

    if open_medium_bugs or open_risks:
        return VerdictEvaluation(
            verdict=AuditVerdict.approved_with_conditions,
            reason=(
                f"Sin fallas críticas ni altas abiertas, pero existen {len(open_medium_bugs)} hallazgo(s) "
                f"medios y {len(open_risks)} riesgo(s) potencial(es) pendientes."
            ),
            open_critical_count=0,
            not_tested_critical_count=0,
            open_high_count=0,
            gate_status="NOT_APPROVED",
        )

    return VerdictEvaluation(
        verdict=AuditVerdict.approved,
        reason="Sin fallas críticas ni altas/medias abiertas y con el 100% de funcionalidades críticas verificadas.",
        open_critical_count=0,
        not_tested_critical_count=0,
        open_high_count=0,
        gate_status="APPROVED",
    )


def evaluate_quality_gate(
    *,
    phases: list[AuditPhase],
    functionalities: list[Functionality],
    findings: list[Finding],
    test_cases: list[TestCase],
    test_runs: list[TestRun],
    environment: str,
    allow_conditions_requested: bool = False,
) -> QualityGateEvaluation:
    """Evalúa el Quality Gate con política definida exclusivamente por el servidor según entorno.

    Reglas de endurecimiento (Fase 5):
    - En producción/staging y desarrollo, `allow_conditions=true` del cliente NUNCA convierte una
      aprobación condicionada en `passed: true`.
    - Errores críticos o altos abiertos -> `NOT_APPROVED`, `passed=False`.
    - Pruebas obligatorias fallidas o fallas en F3/F5 -> `NOT_APPROVED`, `passed=False`.
    - Pruebas obligatorias no ejecutadas, funcionalidades críticas sin probar o errores de
      infraestructura (`TestRunStatus.error`) -> `INCOMPLETE`, `passed=False`.
    - Solo una verificación completa y limpia devuelve `gate_status="APPROVED"` y `passed=True`.
    """
    verdict_eval = evaluate_verdict(phases, functionalities, findings, test_runs)
    is_strict_env = environment in {"production", "staging"}
    policy_profile: Literal["production_strict", "development_diagnostic"] = (
        "production_strict" if is_strict_env else "development_diagnostic"
    )

    open_critical_bugs = [
        f
        for f in findings
        if f.finding_kind == FindingKind.confirmed_bug
        and f.severity == FindingSeverity.critical
        and f.status in _UNRESOLVED_STATUSES
    ]
    open_high_bugs = [
        f
        for f in findings
        if f.finding_kind == FindingKind.confirmed_bug
        and f.severity == FindingSeverity.high
        and f.status in _UNRESOLVED_STATUSES
    ]
    open_medium_or_risks = [
        f
        for f in findings
        if (
            (f.finding_kind == FindingKind.confirmed_bug and f.severity == FindingSeverity.medium)
            or f.finding_kind == FindingKind.potential_risk
        )
        and f.status in _UNRESOLVED_STATUSES
    ]

    phase_map = {p.phase_number: p.status for p in phases}
    env_or_exec_failed = (
        phase_map.get(3) == PhaseStatus.failed or phase_map.get(5) == PhaseStatus.failed
    )
    failed_critical_fns = [
        fn
        for fn in functionalities
        if fn.is_critical and fn.result in {FunctionalityResult.failed, FunctionalityResult.partial}
    ]
    not_tested_critical_fns = [
        fn
        for fn in functionalities
        if fn.is_critical and fn.result == FunctionalityResult.not_tested
    ]

    executed_case_ids = {
        r.test_case_id
        for r in test_runs
        if r.status in {TestRunStatus.passed, TestRunStatus.failed}
    }
    failed_runs = [r for r in test_runs if r.status == TestRunStatus.failed]
    infra_error_runs = [r for r in test_runs if r.status == TestRunStatus.error]
    effective_runs = [
        r for r in test_runs if r.status in {TestRunStatus.passed, TestRunStatus.failed}
    ]
    unexecuted_cases_count = max(
        sum(1 for r in test_runs if r.status == TestRunStatus.not_run),
        sum(1 for tc in test_cases if tc.id not in executed_case_ids) - len(infra_error_runs),
    )
    unexecuted_cases_count = max(0, unexecuted_cases_count)

    hard_failures: list[str] = []
    if open_critical_bugs:
        hard_failures.append(f"{len(open_critical_bugs)} hallazgo(s) crítico(s) abierto(s).")
    if open_high_bugs:
        hard_failures.append(f"{len(open_high_bugs)} hallazgo(s) alto(s) abierto(s).")
    if env_or_exec_failed:
        hard_failures.append("Falla en preparación del entorno (F3) o ejecución de pruebas (F5).")
    if failed_critical_fns:
        hard_failures.append(
            f"{len(failed_critical_fns)} funcionalidad(es) crítica(s) con falla o resultado parcial."
        )
    if failed_runs:
        hard_failures.append(f"{len(failed_runs)} prueba(s) obligatoria(s) fallida(s).")

    incompleteness: list[str] = []
    if not effective_runs:
        incompleteness.append("No se ejecutó ninguna prueba funcional verificable.")
    if infra_error_runs:
        incompleteness.append(
            f"{len(infra_error_runs)} prueba(s) con error de infraestructura/sandbox (no equivale a aprobación)."
        )
    if unexecuted_cases_count > 0:
        incompleteness.append(
            f"{unexecuted_cases_count} prueba(s) obligatoria(s) planificada(s) no fueron ejecutadas."
        )
    if not_tested_critical_fns:
        incompleteness.append(
            f"{len(not_tested_critical_fns)} funcionalidad(es) crítica(s) quedaron sin probar."
        )

    conditional_items: list[str] = []
    if open_medium_or_risks:
        conditional_items.append(
            f"{len(open_medium_or_risks)} hallazgo(s) medios o riesgos potenciales pendientes."
        )

    blocking_reasons = tuple(hard_failures + incompleteness + conditional_items)
    dev_intermediate: str | None = None

    if hard_failures:
        gate_status: GateStatus = "NOT_APPROVED"
        passed = False
        reason = " ".join(hard_failures)
    elif incompleteness:
        gate_status = "INCOMPLETE"
        passed = False
        reason = " ".join(incompleteness)
    elif conditional_items:
        # Aprobación condicionada NUNCA devuelve passed=True; en desarrollo se señala claramente
        # como estado intermedio no apto para despliegue a producción.
        gate_status = "NOT_APPROVED"
        passed = False
        reason = " ".join(conditional_items)
        if not is_strict_env:
            dev_intermediate = "APPROVED_WITH_CONDITIONS_DEV_ONLY"
    else:
        gate_status = "APPROVED"
        passed = True
        reason = "Todas las verificaciones obligatorias se ejecutaron y aprobaron sin hallazgos bloqueantes."

    return QualityGateEvaluation(
        passed=passed,
        gate_status=gate_status,
        verdict=verdict_eval.verdict,
        policy_profile=policy_profile,
        environment=environment,
        reason=reason,
        blocking_reasons=blocking_reasons,
        open_critical_count=len(open_critical_bugs),
        open_high_count=len(open_high_bugs),
        open_medium_or_risk_count=len(open_medium_or_risks),
        failed_tests_count=len(failed_runs),
        infra_error_tests_count=len(infra_error_runs),
        unexecuted_tests_count=unexecuted_cases_count,
        not_tested_critical_count=len(not_tested_critical_fns),
        effective_executed_tests_count=len(effective_runs),
        development_intermediate_state=dev_intermediate,
        client_override_rejected=bool(allow_conditions_requested and not passed),
    )
