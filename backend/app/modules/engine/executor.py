"""Ejecutor de Fases 5 (Pruebas funcionales) y 8 (Seguridad estática básica) dentro del sandbox aislado."""

import shutil
import tempfile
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


def _command_for_test_case(tc: TestCase) -> list[str]:
    if tc.runner_type == TestRunnerType.playwright:
        return ["npx", "playwright", "test", "--reporter=list"]
    if tc.runner_type == TestRunnerType.api:
        return ["pytest", "-q", "-k", "api"]
    return ["pytest", "-q"]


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
    missing_runners: dict[TestRunnerType, tuple[str, str]] = {}
    seen_fingerprints: set[str] = set(
        db.scalars(select(Finding.fingerprint).where(Finding.audit_id == audit.id)).all()
    )
    tmp_dir: Path | None = None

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
        # Descargar tarball del commit exacto (solo lectura) para copiar al sandbox y analizar F6/F7/F8/F10
        copy_fn = getattr(manager, "copy_dir_to_workspace", None)
        if project.repo_owner and project.repo_name and audit.commit_sha and callable(copy_fn):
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
                copy_fn(handle, str(tmp_dir))
                emit_event(
                    db,
                    audit.id,
                    5,
                    "sandbox.code_loaded",
                    f"Código del commit {audit.commit_sha[:10]} copiado al workspace aislado.",
                )
            except GitHubIntegrationError as exc:
                emit_event(
                    db,
                    audit.id,
                    5,
                    "sandbox.code_load_warning",
                    f"No se pudo descargar el tarball de GitHub: {exc}",
                    level="warning",
                )
                shutil.rmtree(tmp_dir, ignore_errors=True)
                tmp_dir = None

        for tc in test_cases:
            cmd = _command_for_test_case(tc)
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
                        metrics={"exit_code": 127, "timed_out": False, "infra_error": True},
                        executed_at=datetime.now(UTC),
                    )
                )
                if tc.functionality_id is not None:
                    fn_outcomes.setdefault(tc.functionality_id, []).append(TestRunStatus.error)
                continue

            result = manager.execute(
                handle=handle,
                command=cmd,
                timeout_seconds=min(120, audit.timeout_seconds),
                extra_secrets=extra_secrets,
            )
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
                actual_msg = "Prueba aprobada."
            elif is_infra and not result.timed_out:
                run_status = TestRunStatus.error
                actual_msg = f"Error de entorno del sandbox (no es falla funcional): {infra_reason}"
            else:
                run_status = TestRunStatus.failed
                actual_msg = f"Falló con código {result.exit_code} (timeout={result.timed_out})."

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
                fn_obj = db.get(Functionality, tc.functionality_id) if tc.functionality_id else None
                module_name = fn_obj.module if fn_obj else "general"
                fn_name = fn_obj.name if fn_obj else tc.title[:120]
                severity = (
                    FindingSeverity.critical
                    if (fn_obj and fn_obj.is_critical)
                    else FindingSeverity.high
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

            if tc.functionality_id is not None:
                fn_outcomes.setdefault(tc.functionality_id, []).append(run_status)

        for fn_id, statuses in fn_outcomes.items():
            fn_obj = db.get(Functionality, fn_id)
            if fn_obj is None:
                continue
            real_statuses = [s for s in statuses if s != TestRunStatus.error]
            if not real_statuses:
                # Si todas fallaron por error de infraestructura/sandbox, queda honestamente sin probar
                fn_obj.result = FunctionalityResult.not_tested
                continue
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
            "executed": len(test_cases),
            "passed": passed_count,
            "failed": failed_count,
            "infra_errors": infra_error_count,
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
            live_issues: list[AnalyzerIssue] = []
            for err_item in probe.server_errors:
                live_issues.append(
                    AnalyzerIssue(
                        phase_number=5,
                        module="integracion_http",
                        functionality_name=f"{err_item.get('method', 'GET')} {err_item.get('path', '')}",
                        finding_kind=FindingKind.confirmed_bug,
                        severity=FindingSeverity.critical,
                        title=f"Error HTTP {err_item.get('status_code')} en vivo al consultar {err_item.get('path')}",
                        description="Al ejecutar la aplicación en staging aislado y consultar el endpoint, el servidor respondió con un error interno.",
                        expected_result="Respuesta controlada (< HTTP 500).",
                        actual_result=f"HTTP {err_item.get('status_code')}: {err_item.get('body_preview', '')}",
                        repro_steps=f"1. Arrancar {probe.app_target}\n2. Enviar GET {err_item.get('path')}",
                        technical_log=str(err_item),
                        probable_cause="Excepción no controlada o dependencia faltante en el endpoint.",
                        suggested_fix="Revisar el traceback del endpoint y devolver un error controlado o corregir la consulta.",
                    )
                )
            for exp_item in probe.unauthenticated_exposures:
                live_issues.append(
                    AnalyzerIssue(
                        phase_number=8,
                        module="seguridad_runtime",
                        functionality_name=f"GET {exp_item.get('path', '')}",
                        finding_kind=FindingKind.confirmed_bug,
                        severity=FindingSeverity.critical,
                        title=f"Endpoint sensible accesible SIN autenticación en vivo: GET {exp_item.get('path')}",
                        description=(
                            f"Al consultar `{exp_item.get('path')}` sin cabecera Authorization sobre la aplicación "
                            "ejecutándose en staging aislado, el servidor devolvió HTTP 200."
                        ),
                        expected_result="Rechazar la solicitud sin token con HTTP 401 o 403.",
                        actual_result=f"HTTP 200 sin credenciales ({exp_item.get('latency_ms')} ms).",
                        repro_steps=f"1. Arrancar {probe.app_target}\n2. Ejecutar GET {exp_item.get('path')} sin Authorization.",
                        technical_log=str(exp_item),
                        probable_cause="Ruta sensible sin protección efectiva de autenticación en tiempo de ejecución.",
                        suggested_fix="Exigir autenticación (Depends(get_current_user) / require_admin) en esta ruta.",
                    )
                )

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
    finally:
        # Limpieza garantizada del entorno efímero y del directorio temporal
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        manager.destroy(handle)

    audit.status = AuditStatus.completed
    audit.finished_at = datetime.now(UTC)
    db.commit()
    # Regenerar automáticamente el informe técnico (F11) con los resultados recién obtenidos
    build_and_save_report(db=db, audit=audit, project=project)
    db.refresh(audit)
    return audit
