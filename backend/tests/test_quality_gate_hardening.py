"""Pruebas de Fase 5: Endurecimiento del Quality Gate por entorno y dictamen inequívoco."""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.models import (
    AuditPhase,
    Finding,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    Functionality,
    FunctionalityOrigin,
    FunctionalityResult,
    PhaseStatus,
    TestCase,
    TestRun,
    TestRunStatus,
)
from app.db.session import SessionLocal
from app.modules.reports.verdict import evaluate_quality_gate

BOOTSTRAP_HEADERS = {"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]}


def _ok_phases() -> list[AuditPhase]:
    return [
        AuditPhase(phase_number=3, name="Entorno", status=PhaseStatus.completed),
        AuditPhase(phase_number=5, name="Funcionales", status=PhaseStatus.completed),
    ]


def test_quality_gate_production_rejects_critical_and_high_errors() -> None:
    tc_id = uuid.uuid4()
    tc = TestCase(id=tc_id, title="T1")
    passed_run = TestRun(test_case_id=tc_id, status=TestRunStatus.passed)

    # Error crítico -> NOT_APPROVED
    crit = Finding(
        finding_kind=FindingKind.confirmed_bug,
        severity=FindingSeverity.critical,
        status=FindingStatus.open,
    )
    g_crit = evaluate_quality_gate(
        phases=_ok_phases(),
        functionalities=[],
        findings=[crit],
        test_cases=[tc],
        test_runs=[passed_run],
        environment="production",
        allow_conditions_requested=True,
    )
    assert g_crit.passed is False
    assert g_crit.gate_status == "NOT_APPROVED"
    assert g_crit.policy_profile == "production_strict"
    assert g_crit.client_override_rejected is True

    # Error alto (high) -> NOT_APPROVED en producción
    high = Finding(
        finding_kind=FindingKind.confirmed_bug,
        severity=FindingSeverity.high,
        status=FindingStatus.open,
    )
    g_high = evaluate_quality_gate(
        phases=_ok_phases(),
        functionalities=[],
        findings=[high],
        test_cases=[tc],
        test_runs=[passed_run],
        environment="production",
        allow_conditions_requested=True,
    )
    assert g_high.passed is False
    assert g_high.gate_status == "NOT_APPROVED"
    assert g_high.open_high_count == 1
    assert g_high.development_intermediate_state is None


def test_quality_gate_rejects_failed_unexecuted_and_infra_error_tests() -> None:
    tc1_id = uuid.uuid4()
    tc2_id = uuid.uuid4()
    tc1 = TestCase(id=tc1_id, title="Obligatoria 1")
    tc2 = TestCase(id=tc2_id, title="Obligatoria 2")

    # 1. Prueba obligatoria fallida -> NOT_APPROVED
    g_fail = evaluate_quality_gate(
        phases=_ok_phases(),
        functionalities=[],
        findings=[],
        test_cases=[tc1, tc2],
        test_runs=[
            TestRun(test_case_id=tc1_id, status=TestRunStatus.passed),
            TestRun(test_case_id=tc2_id, status=TestRunStatus.failed),
        ],
        environment="production",
    )
    assert g_fail.passed is False
    assert g_fail.gate_status == "NOT_APPROVED"

    # 2. Prueba obligatoria no ejecutada -> INCOMPLETE (nunca APPROVED)
    g_unexec = evaluate_quality_gate(
        phases=_ok_phases(),
        functionalities=[],
        findings=[],
        test_cases=[tc1, tc2],
        test_runs=[TestRun(test_case_id=tc1_id, status=TestRunStatus.passed)],
        environment="production",
        allow_conditions_requested=True,
    )
    assert g_unexec.passed is False
    assert g_unexec.gate_status == "INCOMPLETE"
    assert g_unexec.unexecuted_tests_count == 1

    # 3. Prueba con error de infraestructura -> INCOMPLETE (nunca confundida con éxito)
    g_infra = evaluate_quality_gate(
        phases=_ok_phases(),
        functionalities=[],
        findings=[],
        test_cases=[tc1, tc2],
        test_runs=[
            TestRun(test_case_id=tc1_id, status=TestRunStatus.passed),
            TestRun(test_case_id=tc2_id, status=TestRunStatus.error),
        ],
        environment="production",
        allow_conditions_requested=True,
    )
    assert g_infra.passed is False
    assert g_infra.gate_status == "INCOMPLETE"
    assert g_infra.infra_error_tests_count == 1

    # 4. Funcionalidad crítica sin probar -> INCOMPLETE
    untested_crit = Functionality(
        module="pagos",
        name="Checkout",
        origin=FunctionalityOrigin.code_detected,
        is_critical=True,
        result=FunctionalityResult.not_tested,
    )
    g_crit_untested = evaluate_quality_gate(
        phases=_ok_phases(),
        functionalities=[untested_crit],
        findings=[],
        test_cases=[tc1],
        test_runs=[TestRun(test_case_id=tc1_id, status=TestRunStatus.passed)],
        environment="production",
    )
    assert g_crit_untested.passed is False
    assert g_crit_untested.gate_status == "INCOMPLETE"
    assert g_crit_untested.not_tested_critical_count == 1


def test_quality_gate_conditional_never_passes_and_env_policy_is_server_driven(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Comprueba separación development vs production y que el cliente no puede forzar passed=true."""
    boot = client.post(
        "/api/v1/auth/bootstrap",
        headers=BOOTSTRAP_HEADERS,
        json={
            "email": "gate-admin@qastudio.example",
            "full_name": "Gate Admin",
            "password": "StrongPassword!123",
        },
    )
    headers = {"Authorization": f"Bearer {boot.json()['access_token']}"}
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Gate Prod App", "repository": "acme/gate-prod"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits", headers=headers, json={"project_id": project_id}
    ).json()["audit"]["id"]

    with SessionLocal() as db:
        tc = TestCase(audit_id=uuid.UUID(audit_id), title="Caso único")
        db.add(tc)
        db.flush()
        db.add(
            TestRun(
                audit_id=uuid.UUID(audit_id),
                test_case_id=tc.id,
                status=TestRunStatus.passed,
            )
        )
        db.commit()

    # Caso limpio: 1 prueba ejecutada y aprobada, 0 hallazgos -> APPROVED, passed=True
    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)
    clean_gate = client.get(f"/api/v1/reports/audits/{audit_id}/gate", headers=headers)
    assert clean_gate.status_code == 200
    assert clean_gate.json()["gate_status"] == "APPROVED"
    assert clean_gate.json()["passed"] is True
    assert clean_gate.json()["policy_enforced_by"] == "server"

    # Agregar un riesgo medio pendiente -> approved_with_conditions
    client.post(
        "/api/v1/findings",
        headers=headers,
        json={
            "audit_id": audit_id,
            "module": "ux",
            "severity": "medium",
            "finding_kind": "potential_risk",
            "title": "Riesgo medio UX",
            "description": "Revisar validación de formulario.",
        },
    )
    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)

    # En desarrollo: identifica estado intermedio claramente, pero NUNCA passed=True
    monkeypatch.setenv("ENVIRONMENT", "development")
    get_settings.cache_clear()
    dev_gate = client.get(
        f"/api/v1/reports/audits/{audit_id}/gate?allow_conditions=true", headers=headers
    )
    assert dev_gate.status_code == 200
    assert dev_gate.json()["passed"] is False
    assert dev_gate.json()["policy_profile"] == "development_diagnostic"
    assert dev_gate.json()["development_intermediate_state"] == "APPROVED_WITH_CONDITIONS_DEV_ONLY"
    assert dev_gate.json()["client_override_rejected"] is True

    # En producción: política estricta sin estado intermedio, passed=False
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SECRET_KEY", "prod-secret-key-with-more-than-thirty-two-characters")
    monkeypatch.setenv("FERNET_ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
    monkeypatch.setenv("RUNNER_URL", "http://runner.internal:8090")
    monkeypatch.setenv("RUNNER_API_TOKEN", "prod-runner-token-with-more-than-thirty-two-chars")
    get_settings.cache_clear()
    try:
        prod_login = client.post(
            "/api/v1/auth/login",
            json={"email": "gate-admin@qastudio.example", "password": "StrongPassword!123"},
        )
        assert prod_login.status_code == 200
        prod_headers = {"Authorization": f"Bearer {prod_login.json()['access_token']}"}
        prod_gate = client.get(
            f"/api/v1/reports/audits/{audit_id}/gate?allow_conditions=true", headers=prod_headers
        )
        assert prod_gate.status_code == 200
        assert prod_gate.json()["passed"] is False
        assert prod_gate.json()["gate_status"] == "NOT_APPROVED"
        assert prod_gate.json()["policy_profile"] == "production_strict"
        assert prod_gate.json()["development_intermediate_state"] is None
        assert prod_gate.json()["client_override_rejected"] is True
    finally:
        monkeypatch.setenv("ENVIRONMENT", "test")
        get_settings.cache_clear()
