"""Ejecutor de Fases 5 (Pruebas funcionales) y 8 (Seguridad estática básica) dentro del sandbox aislado."""

import shutil
import tarfile
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.db.models import (
    Audit,
    AuditPhase,
    AuditStatus,
    Evidence,
    EvidenceType,
    Finding,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    Functionality,
    FunctionalityOrigin,
    FunctionalityResult,
    PhaseStatus,
    Project,
    ProjectBusinessRule,
    ProjectEnvVar,
    TestCase,
    TestRun,
    TestRunnerType,
    TestRunStatus,
)
from app.modules.engine.analyzers import AnalyzerIssue, run_all_static_and_ux_analyzers
from app.modules.engine.orchestrator import emit_event
from app.modules.engine.runtime_prober import (
    SANDBOX_LIVE_PROBE_SCRIPT,
    parse_live_probe_output,
    probe_result_to_issues,
)
from app.modules.evidences.storage import LocalEvidenceStorage
from app.modules.findings.service import compute_finding_fingerprint, generate_finding_code
from app.modules.github.router import resolve_token_for_installation
from app.modules.github.service import GitHubIntegrationError, download_repo_tarball
from app.modules.reports.service import build_and_save_report
from app.modules.sandbox.manager import SandboxManager, get_default_sandbox_manager
from app.modules.sandbox.policy import SandboxLimits, SandboxSpec, validate_sandbox_spec
from app.modules.sandbox.redaction import redact_secrets


class UnconfirmedRulesError(ValueError):
    """Impide ejecutar F5 mientras existan reglas de negocio sin confirmar."""


class _CodeLoadAborted(Exception):
    """Señal interna para abortar la ejecución sin correr pruebas cuando no se cargó el código."""


def _get_phase(db: Session, audit_id, phase_number: int) -> AuditPhase:
    phase = db.scalar(
        select(AuditPhase).where(
            AuditPhase.audit_id == audit_id,
            AuditPhase.phase_number == phase_number,
        )
    )
    if phase is None:
        raise RuntimeError(f"Fase {phase_number} no encontrada.")
    return phase


_GENERIC_TARGET_VALUES = {"", ".", "api", "test", "tests", "all", "*"}


def _is_valid_specific_target(value: str) -> bool:
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in _GENERIC_TARGET_VALUES:
        return False
    return not (cleaned.startswith("-") or ".." in cleaned.split("/"))


def _resolve_command_for_test_case(tc: TestCase) -> tuple[list[str], bool]:
    """Devuelve (comando, is_specific_to_functionality).

    Un comando genérico (`pytest -q`, `pytest -q -k api`, `npx playwright test`)
    siempre devuelve `is_specific=False` y se reporta solo como resultado global,
    sin marcar funcionalidades individuales como `works`.
    """
    inputs = tc.inputs if isinstance(tc.inputs, dict) else {}
    scope = str(inputs.get("scope") or "").strip().lower()
    target_test_path = str(inputs.get("target_test_path") or "").strip()
    target_filter = str(inputs.get("target_filter") or "").strip()

    if scope != "global" and _is_valid_specific_target(target_test_path):
        if tc.runner_type == TestRunnerType.playwright:
            return ["npx", "playwright", "test", target_test_path, "--reporter=list"], True
        return ["pytest", "-q", target_test_path], True

    if scope != "global" and _is_valid_specific_target(target_filter):
        if tc.runner_type == TestRunnerType.playwright:
            return ["npx", "playwright", "test", "--grep", target_filter, "--reporter=list"], True
        return ["pytest", "-q", "-k", target_filter], True

    if tc.runner_type == TestRunnerType.playwright:
        return ["npx", "playwright", "test", "--reporter=list"], False
    if tc.runner_type == TestRunnerType.api:
        return ["pytest", "-q", "-k", "api"], False
    return ["pytest", "-q"], False


def _is_critical_business_rule(
    db: Session, project_id: uuid.UUID, inputs: dict
) -> bool:
    """Determina si el caso corresponde a una regla de negocio marcada como crítica."""
    if bool(inputs.get("is_critical")):
        return True
    raw_rule_id = inputs.get("business_rule_id")
    if not raw_rule_id:
        return False
    try:
        rule_uuid = uuid.UUID(str(raw_rule_id))
    except ValueError:
        return False
    rule = db.get(ProjectBusinessRule, rule_uuid)
    return bool(rule is not None and rule.project_id == project_id and rule.is_critical)


def _is_infra_or_env_error(
    exit_code: int,
    stdout: str,
    stderr: str,
    runner_type: TestRunnerType,
) -> tuple[bool, str]:
    """Distingue errores de infraestructura/entorno de fallas funcionales reales para evitar falsos positivos."""
    combined = f"{stdout}\n{stderr}".lower()
    if exit_code == 127 or "error finding executable" in combined or "not found" in combined:
        return True, "Ejecutable requerido no disponible dentro de la imagen del sandbox (código 127)."
    if runner_type in {TestRunnerType.pytest, TestRunnerType.api}:
        if exit_code == 2 or "error collecting" in combined:
            return True, "Error de recolección/importación de pytest por dependencias o PYTHONPATH faltantes (código 2)."
        if exit_code == 5 or "no tests ran" in combined:
            return True, "Pytest no encontró pruebas coincidentes para ejecutar (código 5)."
    if runner_type == TestRunnerType.playwright:
        if "no tests found" in combined:
            return True, "Playwright no encontró pruebas de interfaz en el repositorio (interfaz marcada como No probada)."
        if any(
            marker in combined
            for marker in (
                "cannot find module",
                "err_module_not_found",
                "playwright is not installed",
                "could not determine executable",
                "executable doesn't exist",
                "browsertype.launch",
                "enotfound",
                "eai_again",
            )
        ):
            return (
                True,
                "Entorno Playwright/Node incompleto o sin dependencias del proyecto en el sandbox (interfaz marcada como No probada).",
            )
    return False, ""


def run_execution_phases_f5_and_f8(
    db: Session,
    audit: Audit,
    project: Project,
    sandbox_manager: SandboxManager | None = None,
    evidence_storage: LocalEvidenceStorage | None = None,
) -> Audit:
    """Ejecuta F5 y F8 básica dentro de un sandbox efímero con limpieza garantizada."""
    test_cases = list(db.scalars(select(TestCase).where(TestCase.audit_id == audit.id)).all())
    unconfirmed = [
        tc for tc in test_cases if tc.requires_rule_confirmation and not tc.rule_confirmed
    ]
    if unconfirmed:
        raise UnconfirmedRulesError(
            f"Existen {len(unconfirmed)} prueba(s) pendientes de confirmación de regla de negocio."
        )

    manager = sandbox_manager or get_default_sandbox_manager()
    storage = evidence_storage or LocalEvidenceStorage()
    settings = get_settings()

    p5 = _get_phase(db, audit.id, 5)
    p6 = _get_phase(db, audit.id, 6)
    p7 = _get_phase(db, audit.id, 7)
    p8 = _get_phase(db, audit.id, 8)
    p9 = _get_phase(db, audit.id, 9)
    p10 = _get_phase(db, audit.id, 10)
    # Limpia resultados previos de esta misma auditoría para reflejar exactamente el commit actual
    db.execute(delete(Evidence).where(Evidence.audit_id == audit.id))
    db.execute(delete(Finding).where(Finding.audit_id == audit.id))
    db.execute(delete(TestRun).where(TestRun.audit_id == audit.id))
    for fn_row in db.scalars(select(Functionality).where(Functionality.audit_id == audit.id)).all():
        fn_row.origin = FunctionalityOrigin.code_detected
        fn_row.result = FunctionalityResult.not_tested
    db.flush()
    audit.status = AuditStatus.running
    audit.current_phase = 5
    p5.status = PhaseStatus.running
    p5.started_at = datetime.now(UTC)
    emit_event(db, audit.id, 5, "phase.started", "Iniciando Fase 5: Pruebas funcionales en sandbox.")

    if not manager.is_available():
        for tc in test_cases:
            db.add(
                TestRun(
                    audit_id=audit.id,
                    test_case_id=tc.id,
                    status=TestRunStatus.not_run,
                    actual_result="No ejecutada: entorno Linux aislado no disponible.",
                )
            )
        p5.status = PhaseStatus.failed
        p5.finished_at = datetime.now(UTC)
        p5.summary = {
            "executed": 0,
            "passed": 0,
            "failed": 0,
            "not_run": len(test_cases),
            "reason": "Fail-closed (Sección 13): sandbox Linux aislado no disponible.",
        }
        p8.status = PhaseStatus.skipped
        p8.summary = {"reason": "Omitida porque F5 no pudo iniciar el sandbox aislado."}
        audit.status = AuditStatus.failed
        audit.finished_at = datetime.now(UTC)
        emit_event(
            db,
            audit.id,
            5,
            "phase.failed",
            "Fase 5 bloqueada (fail-closed): no hay sandbox Linux aislado disponible.",
            level="error",
        )
        db.commit()
        return audit

    # Recopila secretos del proyecto para redactarlos siempre de las salidas.
    env_rows = list(
        db.scalars(select(ProjectEnvVar).where(ProjectEnvVar.project_id == project.id)).all()
    )
    extra_secrets = tuple(
        decrypt_secret(row.encrypted_value) for row in env_rows if row.is_secret and row.encrypted_value
    )

    spec = SandboxSpec(
        sandbox_id=f"qa-exec-{str(audit.id)[:8]}",
        audit_id=str(audit.id),
        project_id=str(project.id),
        image="qa-studio-runner:base",
        runtime=settings.sandbox_runtime,
        env={"PYTHONPATH": "/workspace/backend:/workspace"},
        limits=SandboxLimits(
            cpu_limit=float(settings.sandbox_default_cpu_limit),
            memory_mb=settings.sandbox_default_memory_mb,
            timeout_seconds=min(audit.timeout_seconds, 3600),
        ),
    )
    validate_sandbox_spec(spec)
    handle = manager.create(spec)

    passed_count = 0
    failed_count = 0
    infra_error_count = 0
    fn_outcomes: dict = {}
    global_cmd_cache: dict[tuple[str, ...], object] = {}
    global_suites: list[dict] = []
    recorded_global_cmds: set[tuple[str, ...]] = set()
    missing_runners: dict[TestRunnerType, tuple[str, str]] = {}
    seen_fingerprints: set[str] = set(
        db.scalars(select(Finding.fingerprint).where(Finding.audit_id == audit.id)).all()
    )
    tmp_dir: Path | None = None
    code_load_failure_reason: str | None = None

    def _fail_without_code(reason: str) -> None:
        nonlocal code_load_failure_reason
        code_load_failure_reason = reason
        now = datetime.now(UTC)
        for tc in test_cases:
            db.add(
                TestRun(
                    audit_id=audit.id,
                    test_case_id=tc.id,
                    status=TestRunStatus.not_run,
                    actual_result=f"No ejecutada: {reason}",
                )
            )
        p5.status = PhaseStatus.failed
        p5.finished_at = now
        p5.summary = {
            "executed": 0,
            "passed": 0,
            "failed": 0,
            "not_run": len(test_cases),
            "reason": reason,
        }
        for skipped_phase in (p6, p7, p8, p9, p10):
            if skipped_phase.status != PhaseStatus.not_in_scope:
                skipped_phase.status = PhaseStatus.skipped
                skipped_phase.finished_at = now
                skipped_phase.summary = {"reason": f"Omitida porque no se cargó el código del commit: {reason}"}
        audit.status = AuditStatus.failed
        audit.finished_at = now
        emit_event(
            db,
            audit.id,
            5,
            "sandbox.code_load_failed",
            f"Auditoría abortada sin ejecutar pruebas: {reason}",
            level="error",
        )
        emit_event(
            db,
            audit.id,
            5,
            "phase.failed",
            f"Fase 5 fallida: {reason}",
            level="error",
            payload=p5.summary,
        )

    def _persist_analyzer_issues(
        phase_obj: AuditPhase,
        phase_num: int,
        phase_label: str,
        found: list[AnalyzerIssue],
    ) -> int:
        audit.current_phase = phase_num
        phase_obj.status = PhaseStatus.running
        phase_obj.started_at = datetime.now(UTC)
        emit_event(db, audit.id, phase_num, "phase.started", f"Iniciando Fase {phase_num}: {phase_label}.")
        created = 0
        for item in found:
            fp = compute_finding_fingerprint(
                project.id, item.module, item.functionality_name, item.title
            )
            if fp in seen_fingerprints:
                continue
            seen_fingerprints.add(fp)
            code = generate_finding_code(db, project)
            redacted_log = redact_secrets(item.technical_log, extra_secrets=extra_secrets)
            finding = Finding(
                code=code,
                audit_id=audit.id,
                project_id=project.id,
                module=item.module,
                functionality_name=item.functionality_name,
                finding_kind=item.finding_kind,
                severity=item.severity,
                status=FindingStatus.open,
                title=item.title[:250],
                description=item.description,
                expected_result=item.expected_result,
                actual_result=item.actual_result,
                repro_steps=item.repro_steps,
                technical_log_redacted=redacted_log[:12000],
                probable_cause=item.probable_cause,
                suggested_fix=item.suggested_fix,
                fingerprint=fp,
            )
            db.add(finding)
            db.flush()
            blob = storage.save_text(
                audit_id=str(audit.id),
                content=redacted_log or item.description,
                extension="log",
                extra_secrets=extra_secrets,
            )
            db.add(
                Evidence(
                    audit_id=audit.id,
                    finding_id=finding.id,
                    evidence_type=EvidenceType.log,
                    storage_key=blob.storage_key,
                    mime_type="text/plain; charset=utf-8",
                    size_bytes=blob.size_bytes,
                    sha256_hash=blob.sha256_hash,
                    is_redacted=True,
                )
            )
            created += 1

        phase_obj.status = PhaseStatus.completed
        phase_obj.finished_at = datetime.now(UTC)
        phase_obj.summary = {"findings_detected": len(found), "new_findings_recorded": created}
        emit_event(
            db,
            audit.id,
            phase_num,
            "phase.completed",
            f"Fase {phase_num} ({phase_label}) completada: {len(found)} hallazgo(s) detectado(s).",
            payload=phase_obj.summary,
        )
        return created

    try:
        # Paso obligatorio: descargar tarball del commit exacto y copiarlo al workspace aislado.
        # Si falla la descarga o la copia, NO se ejecuta ninguna prueba y el dictamen es NO APROBADO.
        copy_fn = getattr(manager, "copy_dir_to_workspace", None)
        if not project.repo_owner or not project.repo_name or not audit.commit_sha:
            _fail_without_code(
                "Faltan datos del repositorio o del commit exacto (ejecuta primero la planificación F1–F4)."
            )
        elif not callable(copy_fn):
            _fail_without_code(
                "El gestor de sandbox no implementa la copia segura del código al workspace aislado."
            )
        else:
            tmp_dir = Path(tempfile.mkdtemp(prefix="qa_studio_repo_"))
            try:
                token = resolve_token_for_installation(db, project.github_installation_id)
                download_repo_tarball(
                    owner=project.repo_owner,
                    repo=project.repo_name,
                    commit_sha=audit.commit_sha,
                    dest_dir=tmp_dir,
                    token=token,
                )
                if not any(tmp_dir.iterdir()):
                    raise GitHubIntegrationError(
                        f"El tarball descargado del commit {audit.commit_sha[:10]} está vacío."
                    )
                copy_fn(handle, str(tmp_dir))
                emit_event(
                    db,
                    audit.id,
                    5,
                    "sandbox.code_loaded",
                    f"Código del commit {audit.commit_sha[:10]} copiado al workspace aislado.",
                )
            except (GitHubIntegrationError, tarfile.TarError, OSError, RuntimeError, ValueError) as exc:
                safe_err = redact_secrets(str(exc), extra_secrets=extra_secrets)
                _fail_without_code(
                    f"No se pudo descargar o copiar el código del commit {audit.commit_sha[:10]}: {safe_err}"
                )

        if code_load_failure_reason is not None:
            raise _CodeLoadAborted()

        for tc in test_cases:
            cmd, is_specific = _resolve_command_for_test_case(tc)
            cmd_key = tuple(cmd)
            scope_label = "functionality" if is_specific else "global"

            if tc.runner_type in missing_runners:
                cached_reason, _ = missing_runners[tc.runner_type]
                infra_error_count += 1
                db.add(
                    TestRun(
                        audit_id=audit.id,
                        test_case_id=tc.id,
                        status=TestRunStatus.error,
                        duration_ms=0,
                        actual_result=f"Error de entorno del sandbox (no es falla funcional): {cached_reason}",
                        metrics={
                            "exit_code": 127,
                            "timed_out": False,
                            "infra_error": True,
                            "scope": scope_label,
                            "specific_to_functionality": is_specific,
                            "command": " ".join(cmd),
                        },
                        executed_at=datetime.now(UTC),
                    )
                )
                if not is_specific and cmd_key not in recorded_global_cmds:
                    recorded_global_cmds.add(cmd_key)
                    global_suites.append(
                        {
                            "runner_type": tc.runner_type.value,
                            "command": " ".join(cmd),
                            "status": TestRunStatus.error.value,
                            "exit_code": 127,
                            "duration_ms": 0,
                            "infra_error": True,
                        }
                    )
                if is_specific and tc.functionality_id is not None:
                    fn_outcomes.setdefault(tc.functionality_id, []).append(TestRunStatus.error)
                continue

            reused_global = False
            if not is_specific and cmd_key in global_cmd_cache:
                result = global_cmd_cache[cmd_key]
                reused_global = True
            else:
                result = manager.execute(
                    handle=handle,
                    command=cmd,
                    timeout_seconds=min(120, audit.timeout_seconds),
                    extra_secrets=extra_secrets,
                )
                if not is_specific:
                    global_cmd_cache[cmd_key] = result

            combined_log = redact_secrets(
                f"$ {' '.join(cmd)}\nSTDOUT:\n{result.stdout_redacted}\nSTDERR:\n{result.stderr_redacted}",
                extra_secrets=extra_secrets,
            )
            is_infra, infra_reason = _is_infra_or_env_error(
                exit_code=result.exit_code,
                stdout=result.stdout_redacted,
                stderr=result.stderr_redacted,
                runner_type=tc.runner_type,
            )
            if is_infra and result.exit_code == 127:
                missing_runners[tc.runner_type] = (infra_reason, combined_log)
            if result.exit_code == 0 and not result.timed_out:
                run_status = TestRunStatus.passed
                actual_msg = (
                    "Prueba específica aprobada."
                    if is_specific
                    else "Suite global aprobada (no marca funcionalidades individuales)."
                )
            elif is_infra and not result.timed_out:
                run_status = TestRunStatus.error
                actual_msg = f"Error de entorno del sandbox (no es falla funcional): {infra_reason}"
            else:
                run_status = TestRunStatus.failed
                actual_msg = f"Falló con código {result.exit_code} (timeout={result.timed_out})."

            if not is_specific and cmd_key not in recorded_global_cmds:
                recorded_global_cmds.add(cmd_key)
                global_suites.append(
                    {
                        "runner_type": tc.runner_type.value,
                        "command": " ".join(cmd),
                        "status": run_status.value,
                        "exit_code": result.exit_code,
                        "duration_ms": result.duration_ms,
                        "infra_error": is_infra,
                    }
                )

            run = TestRun(
                audit_id=audit.id,
                test_case_id=tc.id,
                status=run_status,
                duration_ms=result.duration_ms,
                actual_result=actual_msg,
                metrics={
                    "exit_code": result.exit_code,
                    "timed_out": result.timed_out,
                    "infra_error": is_infra,
                    "scope": scope_label,
                    "specific_to_functionality": is_specific,
                    "command": " ".join(cmd),
                    "cached_global_run": reused_global,
                },
                executed_at=datetime.now(UTC),
            )
            db.add(run)
            db.flush()

            blob = storage.save_text(
                audit_id=str(audit.id),
                content=combined_log,
                extension="log",
                extra_secrets=extra_secrets,
            )
            finding_id = None
            if run_status == TestRunStatus.passed:
                passed_count += 1
            elif run_status == TestRunStatus.error:
                infra_error_count += 1
                infra_fp = compute_finding_fingerprint(
                    project.id, "entorno_sandbox", tc.runner_type.value, infra_reason
                )
                if infra_fp not in seen_fingerprints:
                    seen_fingerprints.add(infra_fp)
                    code = generate_finding_code(db, project)
                    infra_finding = Finding(
                        code=code,
                        audit_id=audit.id,
                        project_id=project.id,
                        test_run_id=run.id,
                        module="entorno_sandbox",
                        functionality_name=f"Runner {tc.runner_type.value}",
                        finding_kind=FindingKind.potential_risk,
                        severity=FindingSeverity.medium,
                        status=FindingStatus.open,
                        title=f"Entorno de pruebas incompleto para {tc.runner_type.value}",
                        description=infra_reason,
                        expected_result="Ejecutable y dependencias del proyecto disponibles en el sandbox.",
                        actual_result=actual_msg,
                        repro_steps=f"Ejecutar en sandbox: {' '.join(cmd)}",
                        technical_log_redacted=combined_log[:12000],
                        probable_cause="Faltan dependencias del proyecto o el ejecutable en la imagen del runner.",
                        suggested_fix="Instalar las dependencias requeridas en runner/images/Dockerfile.base y reconstruir la imagen.",
                        fingerprint=infra_fp,
                    )
                    db.add(infra_finding)
                    db.flush()
                    finding_id = infra_finding.id
            else:
                failed_count += 1
                fn_obj = (
                    db.get(Functionality, tc.functionality_id)
                    if (is_specific and tc.functionality_id)
                    else None
                )
                inputs_dict = tc.inputs if isinstance(tc.inputs, dict) else {}
                module_name = (
                    fn_obj.module
                    if fn_obj
                    else str(inputs_dict.get("module") or "suite_global")
                )
                fn_name = fn_obj.name if fn_obj else tc.title[:120]
                is_critical_failure = bool(
                    (fn_obj and fn_obj.is_critical)
                    or _is_critical_business_rule(db, project.id, inputs_dict)
                )
                severity = (
                    FindingSeverity.critical if is_critical_failure else FindingSeverity.high
                )
                bug_fp = compute_finding_fingerprint(project.id, module_name, fn_name, tc.title)
                if bug_fp not in seen_fingerprints:
                    seen_fingerprints.add(bug_fp)
                    code = generate_finding_code(db, project)
                    finding = Finding(
                        code=code,
                        audit_id=audit.id,
                        project_id=project.id,
                        test_run_id=run.id,
                        module=module_name,
                        functionality_name=fn_name,
                        finding_kind=FindingKind.confirmed_bug,
                        severity=severity,
                        status=FindingStatus.open,
                        title=f"Falla en prueba: {tc.title[:200]}",
                        description=f"La prueba automatizada ({tc.runner_type.value}) falló en el commit {audit.commit_sha[:10]}.",
                        expected_result=tc.expected_result,
                        actual_result=run.actual_result,
                        repro_steps=f"1. Checkout commit {audit.commit_sha}\n2. Ejecutar: {' '.join(cmd)}",
                        technical_log_redacted=combined_log[:12000],
                        probable_cause="Error funcional o regresión detectada durante la ejecución aislada.",
                        suggested_fix="Revisar el registro técnico redactado y corregir el caso fallido.",
                        fingerprint=bug_fp,
                    )
                    db.add(finding)
                    db.flush()
                    finding_id = finding.id

            db.add(
                Evidence(
                    audit_id=audit.id,
                    test_run_id=run.id,
                    finding_id=finding_id,
                    evidence_type=EvidenceType.log,
                    storage_key=blob.storage_key,
                    mime_type="text/plain; charset=utf-8",
                    size_bytes=blob.size_bytes,
                    sha256_hash=blob.sha256_hash,
                    is_redacted=True,
                )
            )

            # Solo una prueba específica que ejercitó la funcionalidad puede actualizar su resultado.
            if is_specific and tc.functionality_id is not None:
                fn_outcomes.setdefault(tc.functionality_id, []).append(run_status)

        specifically_verified_count = 0
        for fn_id, statuses in fn_outcomes.items():
            fn_obj = db.get(Functionality, fn_id)
            if fn_obj is None:
                continue
            real_statuses = [s for s in statuses if s != TestRunStatus.error]
            if not real_statuses:
                # Si todas fallaron por error de infraestructura/sandbox, queda honestamente sin probar
                fn_obj.result = FunctionalityResult.not_tested
                continue
            specifically_verified_count += 1
            fn_obj.origin = FunctionalityOrigin.runtime_verified
            if all(s == TestRunStatus.passed for s in real_statuses):
                fn_obj.result = FunctionalityResult.works
            elif any(s == TestRunStatus.passed for s in real_statuses):
                fn_obj.result = FunctionalityResult.partial
            else:
                fn_obj.result = FunctionalityResult.failed

        p5.status = PhaseStatus.completed
        p5.finished_at = datetime.now(UTC)
        p5.summary = {
            "planned": len(test_cases),
            "executed": passed_count + failed_count,
            "passed": passed_count,
            "failed": failed_count,
            "infra_errors": infra_error_count,
            "global_suites": global_suites,
            "functionalities_specifically_verified": specifically_verified_count,
        }
        emit_event(
            db,
            audit.id,
            5,
            "phase.completed",
            f"Fase 5 completada: {passed_count} aprobadas, {failed_count} fallidas, "
            f"{infra_error_count} error(es) de entorno de {len(test_cases)}.",
            payload=p5.summary,
        )

        # --- FASE 8: Seguridad estática básica (Ruff / Bandit en sandbox) ---
        audit.current_phase = 8
        p8.status = PhaseStatus.running
        p8.started_at = datetime.now(UTC)
        emit_event(db, audit.id, 8, "phase.started", "Iniciando Fase 8: Análisis estático de seguridad.")

        sec_cmd = ["bandit", "-r", ".", "-q"]
        sec_res = manager.execute(
            handle=handle,
            command=sec_cmd,
            timeout_seconds=min(120, audit.timeout_seconds),
            extra_secrets=extra_secrets,
        )
        sec_log = redact_secrets(
            f"$ {' '.join(sec_cmd)}\n{sec_res.stdout_redacted}\n{sec_res.stderr_redacted}",
            extra_secrets=extra_secrets,
        )
        sec_blob = storage.save_text(
            audit_id=str(audit.id),
            content=sec_log,
            extension="log",
            extra_secrets=extra_secrets,
        )
        sec_finding_id = None
        if sec_res.exit_code != 0:
            code = generate_finding_code(db, project)
            sec_finding = Finding(
                code=code,
                audit_id=audit.id,
                project_id=project.id,
                module="seguridad",
                functionality_name="Análisis estático (Bandit)",
                finding_kind=FindingKind.potential_risk,
                severity=FindingSeverity.medium,
                status=FindingStatus.open,
                title="Alertas detectadas en análisis estático de seguridad",
                description="El escaneo estático dentro del entorno autorizado reportó posibles riesgos.",
                expected_result="Cero alertas de seguridad estática.",
                actual_result=f"Bandit finalizó con código {sec_res.exit_code}.",
                repro_steps=f"Ejecutar en el entorno aislado: {' '.join(sec_cmd)}",
                technical_log_redacted=sec_log[:12000],
                probable_cause="Patrón inseguro o configuración revisable en código fuente.",
                suggested_fix="Revisar el reporte de Bandit adjunto y remediar las alertas reales.",
                fingerprint=compute_finding_fingerprint(
                    project.id, "seguridad", "bandit", "static-security-alerts"
                ),
            )
            db.add(sec_finding)
            db.flush()
            sec_finding_id = sec_finding.id

        db.add(
            Evidence(
                audit_id=audit.id,
                finding_id=sec_finding_id,
                evidence_type=EvidenceType.log,
                storage_key=sec_blob.storage_key,
                mime_type="text/plain; charset=utf-8",
                size_bytes=sec_blob.size_bytes,
                sha256_hash=sec_blob.sha256_hash,
                is_redacted=True,
            )
        )
        p8.status = PhaseStatus.completed
        p8.finished_at = datetime.now(UTC)
        p8.summary = {"bandit_exit_code": sec_res.exit_code, "risk_created": sec_finding_id is not None}
        emit_event(
            db,
            audit.id,
            8,
            "phase.completed",
            f"Fase 8 (Bandit) completada (código estático={sec_res.exit_code}).",
            payload=p8.summary,
        )

        # --- FASES 6, 7, 8 (reglas de app) y 10 (UX y brechas funcionales) sobre el código del commit ---
        if tmp_dir is not None and tmp_dir.is_dir():
            analyzed = run_all_static_and_ux_analyzers(tmp_dir)
            _persist_analyzer_issues(p6, 6, "Pruebas negativas y resistencia", analyzed[6])
            _persist_analyzer_issues(p7, 7, "Base de datos e integridad", analyzed[7])
            app_sec_created = _persist_analyzer_issues(
                p8, 8, "Seguridad de aplicación", analyzed[8]
            )
            p8.summary = {
                **p8.summary,
                "app_security_findings": len(analyzed[8]),
                "app_security_new": app_sec_created,
            }
            _persist_analyzer_issues(p10, 10, "Experiencia de usuario y brechas funcionales", analyzed[10])

        # --- FASE 9 + STAGING EFÍMERO EN VIVO: arranque real HTTP y métricas p50/p95 dentro de gVisor ---
        audit.current_phase = 9
        p9.status = PhaseStatus.running
        p9.started_at = datetime.now(UTC)
        emit_event(
            db,
            audit.id,
            9,
            "phase.started",
            "Iniciando Fase 9: Arranque en staging efímero, pruebas HTTP en vivo y medición de latencias.",
        )
        probe_exec = manager.execute(
            handle=handle,
            command=["python", "-c", SANDBOX_LIVE_PROBE_SCRIPT],
            timeout_seconds=min(60, audit.timeout_seconds),
            extra_secrets=extra_secrets,
        )
        probe = parse_live_probe_output(probe_exec.stdout_redacted, probe_exec.stderr_redacted)
        if not probe.booted:
            p9.status = PhaseStatus.skipped
            p9.finished_at = datetime.now(UTC)
            p9.summary = {
                "booted": False,
                "app_target": probe.app_target,
                "reason": redact_secrets(probe.boot_error, extra_secrets=extra_secrets)[:500],
            }
            emit_event(
                db,
                audit.id,
                9,
                "phase.skipped",
                f"Fase 9 omitida: la aplicación no pudo arrancar en staging efímero ({p9.summary['reason'][:160]}).",
                level="warning",
            )
        else:
            live_issues = probe_result_to_issues(probe)
            if live_issues:
                _persist_analyzer_issues(p9, 9, "Staging en vivo y rendimiento", live_issues)

            # Registrar evidencia real de métricas de rendimiento F9
            metrics_blob = storage.save_text(
                audit_id=str(audit.id),
                content=str(
                    {
                        "app_target": probe.app_target,
                        "requests_count": probe.requests_count,
                        "ok_count": probe.ok_count,
                        "p50_ms": probe.p50_ms,
                        "p95_ms": probe.p95_ms,
                        "max_ms": probe.max_ms,
                        "endpoints": probe.raw_endpoints,
                    }
                ),
                extension="json",
                extra_secrets=extra_secrets,
            )
            db.add(
                Evidence(
                    audit_id=audit.id,
                    evidence_type=EvidenceType.metric,
                    storage_key=metrics_blob.storage_key,
                    mime_type="application/json",
                    size_bytes=metrics_blob.size_bytes,
                    sha256_hash=metrics_blob.sha256_hash,
                    is_redacted=True,
                )
            )
            p9.status = PhaseStatus.completed
            p9.finished_at = datetime.now(UTC)
            p9.summary = {
                "booted": True,
                "app_target": probe.app_target,
                "requests_count": probe.requests_count,
                "ok_count": probe.ok_count,
                "server_errors": len(probe.server_errors),
                "unauthenticated_exposures": len(probe.unauthenticated_exposures),
                "p50_ms": probe.p50_ms,
                "p95_ms": probe.p95_ms,
                "max_ms": probe.max_ms,
            }
            emit_event(
                db,
                audit.id,
                9,
                "phase.completed",
                f"Fase 9 completada ({probe.app_target}): {probe.requests_count} peticiones HTTP en vivo, "
                f"p50={probe.p50_ms}ms, p95={probe.p95_ms}ms, errores 5xx={len(probe.server_errors)}.",
                payload=p9.summary,
            )
    except _CodeLoadAborted:
        # Abortado de forma segura sin ejecutar pruebas; finally destruye sandbox y tmp_dir.
        pass
    finally:
        # Limpieza garantizada del entorno efímero y del directorio temporal
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        manager.destroy(handle)

    if code_load_failure_reason is None:
        audit.status = AuditStatus.completed
        audit.finished_at = datetime.now(UTC)
    db.commit()
    # Regenerar automáticamente el informe técnico (F11) con los resultados recién obtenidos
    build_and_save_report(db=db, audit=audit, project=project)
    db.refresh(audit)
    return audit
