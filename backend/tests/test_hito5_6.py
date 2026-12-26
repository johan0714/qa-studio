import os

from fastapi.testclient import TestClient

from app.db.models import (
    AuditPhase,
    AuditVerdict,
    Finding,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    Functionality,
    FunctionalityOrigin,
    FunctionalityResult,
    PhaseStatus,
    TestRun,
    TestRunStatus,
)
from app.modules.reports.verdict import MANDATORY_DISCLAIMER, evaluate_verdict


def _auth_headers(client: TestClient, email: str) -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "QA Lead", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_progress_sse_and_log_download_no_fake_percentages(client: TestClient) -> None:
    headers = _auth_headers(client, "live@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Monitor App", "repository": "acme/monitor"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id},
    ).json()["audit"]["id"]

    progress = client.get(f"/api/v1/audits/{audit_id}/progress", headers=headers)
    assert progress.status_code == 200
    body = progress.json()
    assert body["planned_tests"] == 0
    assert body["progress_percent"] is None

    stream = client.get(f"/api/v1/audits/{audit_id}/events/stream", headers=headers)
    assert stream.status_code == 200
    assert "text/event-stream" in stream.headers["content-type"]
    assert "event: audit_event" in stream.text
    assert "event: audit_state" in stream.text

    logs = client.get(f"/api/v1/audits/{audit_id}/logs/download", headers=headers)
    assert logs.status_code == 200
    assert "attachment" in logs.headers["content-disposition"]
    assert "audit.created" in logs.text


def test_verdict_rules_strict_invariants() -> None:
    ok_phases = [
        AuditPhase(phase_number=3, name="Entorno", status=PhaseStatus.completed),
        AuditPhase(phase_number=5, name="Funcionales", status=PhaseStatus.completed),
    ]
    passed_run = [TestRun(status=TestRunStatus.passed)]

    # 1. Falla crítica abierta -> NO APROBADO
    crit_bug = Finding(
        finding_kind=FindingKind.confirmed_bug,
        severity=FindingSeverity.critical,
        status=FindingStatus.open,
    )
    res_crit = evaluate_verdict(ok_phases, [], [crit_bug], passed_run)
    assert res_crit.verdict == AuditVerdict.not_approved
    assert res_crit.open_critical_count == 1

    # 2. Funcionalidad crítica sin probar -> nunca APROBADO
    untested_crit = Functionality(
        module="auth",
        name="Login",
        origin=FunctionalityOrigin.code_detected,
        is_critical=True,
        result=FunctionalityResult.not_tested,
    )
    res_untested = evaluate_verdict(ok_phases, [untested_crit], [], passed_run)
    assert res_untested.verdict == AuditVerdict.approved_with_conditions
    assert res_untested.not_tested_critical_count == 1

    # 3. Todo crítico verificado y sin fallas abiertas -> APROBADO
    verified_crit = Functionality(
        module="auth",
        name="Login",
        origin=FunctionalityOrigin.runtime_verified,
        is_critical=True,
        result=FunctionalityResult.works,
    )
    res_ok = evaluate_verdict(ok_phases, [verified_crit], [], passed_run)
    assert res_ok.verdict == AuditVerdict.approved


def test_generate_report_endpoint_includes_disclaimer_and_verdict(client: TestClient) -> None:
    headers = _auth_headers(client, "rep@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Report App", "repository": "acme/rep"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id},
    ).json()["audit"]["id"]

    # Agregar una falla crítica abierta
    client.post(
        "/api/v1/findings",
        headers=headers,
        json={
            "audit_id": audit_id,
            "module": "auth",
            "functionality_name": "Login",
            "finding_kind": "confirmed_bug",
            "severity": "critical",
            "title": "Bypass de autenticación",
            "description": "Permite acceso sin token.",
        },
    )

    generated = client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)
    assert generated.status_code == 200
    rep = generated.json()
    assert rep["verdict"] == "not_approved"
    assert rep["open_critical_count"] == 1
    assert rep["summary_json"]["disclaimer"] == MANDATORY_DISCLAIMER

    fetched = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == rep["id"]
