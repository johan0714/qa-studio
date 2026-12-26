import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.modules.engine.runtime_prober import (
    SANDBOX_LIVE_PROBE_SCRIPT,
    parse_live_probe_output,
)


def _auth_headers(client: TestClient, email: str) -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "Gate Tester", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_live_staging_prober_boots_validation_app_and_detects_unauth_admin() -> None:
    """Arranca validation_app en vivo en puerto efímero y verifica F9 + detección runtime de SEED-003."""
    repo_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["QA_PROBE_WORKSPACE"] = str(repo_root)
    env["QA_PROBE_APP_TARGET"] = "validation_app.app:app"
    env["QA_PROBE_PYTHONPATH"] = str(repo_root)

    proc = subprocess.run(
        [sys.executable, "-c", SANDBOX_LIVE_PROBE_SCRIPT],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    result = parse_live_probe_output(proc.stdout, proc.stderr)
    assert result.booted is True, result.boot_error
    assert result.requests_count >= 2
    assert result.p50_ms is not None and result.p50_ms >= 0
    assert result.p95_ms is not None and result.p95_ms >= 0
    assert any(e["path"] == "/admin/export" for e in result.unauthenticated_exposures)


def test_release_quality_gate_endpoint_enforces_verdict(client: TestClient) -> None:
    headers = _auth_headers(client, "gate@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Gate App", "repository": "acme/gate"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits", headers=headers, json={"project_id": project_id}
    ).json()["audit"]["id"]

    # Sin pruebas ejecutadas -> not_approved (ni con allow_conditions pasa)
    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)
    no_tests_gate = client.get(
        f"/api/v1/reports/audits/{audit_id}/gate?allow_conditions=true", headers=headers
    )
    assert no_tests_gate.status_code == 200
    assert no_tests_gate.json()["verdict"] == "not_approved"
    assert no_tests_gate.json()["passed"] is False

    # Con una prueba realmente ejecutada en verde + hallazgo medio -> approved_with_conditions
    import uuid

    from app.db.models import TestCase, TestRun, TestRunStatus
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        tc = TestCase(
            audit_id=uuid.UUID(audit_id),
            category="normal",
            title="Prueba real de gate",
            preconditions="Sandbox",
            inputs={"target_test_path": "tests/test_gate.py"},
            expected_result="OK",
        )
        db.add(tc)
        db.flush()
        db.add(
            TestRun(
                audit_id=uuid.UUID(audit_id),
                test_case_id=tc.id,
                status=TestRunStatus.passed,
                actual_result="OK",
            )
        )
        db.commit()

    client.post(
        "/api/v1/findings",
        headers=headers,
        json={
            "audit_id": audit_id,
            "module": "ui",
            "severity": "medium",
            "finding_kind": "potential_risk",
            "title": "Riesgo medio pendiente",
            "description": "Revisar validación menor.",
        },
    )
    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)
    strict_gate = client.get(f"/api/v1/reports/audits/{audit_id}/gate", headers=headers)
    assert strict_gate.status_code == 200
    assert strict_gate.json()["verdict"] == "approved_with_conditions"
    assert strict_gate.json()["passed"] is False
    assert strict_gate.json()["gate_status"] == "NOT_APPROVED"
    assert strict_gate.json()["development_intermediate_state"] == "APPROVED_WITH_CONDITIONS_DEV_ONLY"

    # Incluso si el cliente solicita allow_conditions=true, una aprobación condicionada NUNCA devuelve passed: true
    attempted_override = client.get(
        f"/api/v1/reports/audits/{audit_id}/gate?allow_conditions=true", headers=headers
    )
    assert attempted_override.status_code == 200
    assert attempted_override.json()["passed"] is False
    assert attempted_override.json()["client_override_rejected"] is True

    # Con falla crítica abierta -> not_approved (ni con allow_conditions pasa)
    client.post(
        "/api/v1/findings",
        headers=headers,
        json={
            "audit_id": audit_id,
            "module": "auth",
            "severity": "critical",
            "finding_kind": "confirmed_bug",
            "title": "Bypass crítico",
            "description": "Acceso sin token.",
        },
    )
    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)
    blocked = client.get(
        f"/api/v1/reports/audits/{audit_id}/gate?allow_conditions=true", headers=headers
    )
    assert blocked.status_code == 200
    assert blocked.json()["verdict"] == "not_approved"
    assert blocked.json()["passed"] is False
