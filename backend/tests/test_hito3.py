import os

import pytest
from fastapi.testclient import TestClient


def _auth_headers(client: TestClient, email: str = "qa@qastudio.example") -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "QA Lead", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_project(client: TestClient, headers: dict) -> str:
    resp = client.post(
        "/api/v1/projects",
        headers=headers,
        json={
            "name": "API Facturación",
            "repository": "acme/billing-api",
            "default_branch": "main",
            "target_branch": "main",
        },
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def test_create_audit_initializes_11_phases_honestly(client: TestClient) -> None:
    headers = _auth_headers(client)
    project_id = _create_project(client, headers)

    created = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "audit_type": "complete"},
    )
    assert created.status_code == 201
    body = created.json()
    assert len(body["phases"]) == 11
    statuses = {p["phase_number"]: p["status"] for p in body["phases"]}
    assert statuses[1] == "pending"
    assert statuses[6] == "pending"
    assert statuses[9] == "pending"
    assert statuses[10] == "pending"
    assert len(body["events"]) == 1


def test_planning_f3_fails_closed_without_sandbox(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _auth_headers(client, "failclosed@qastudio.example")
    project_id = _create_project(client, headers)

    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "c" * 40,
            "truncated": False,
            "files": ["pyproject.toml", "app/main.py", "app/auth/router.py"],
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": False},
    ).json()["audit"]["id"]

    res = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["audit"]["commit_sha"] == "c" * 40
    assert body["audit"]["status"] == "failed"
    phases = {p["phase_number"]: p["status"] for p in body["phases"]}
    assert phases[1] == "completed"
    assert phases[2] == "completed"
    assert phases[3] == "failed"
    assert phases[4] == "pending"
    assert all(f["origin"] == "code_detected" and f["result"] == "not_tested" for f in body["functionalities"])


def test_planning_f1_to_f4_pauses_for_unconfirmed_rules_and_confirms(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _auth_headers(client, "planner@qastudio.example")
    project_id = _create_project(client, headers)

    # Regla sin confirmar por el usuario
    rule_resp = client.post(
        f"/api/v1/projects/{project_id}/business-rules",
        headers=headers,
        json={
            "module": "pagos",
            "description": "No permitir reembolsos mayores al monto pagado",
            "expected_behavior": "Rechazar con HTTP 422",
            "is_critical": True,
            "confirmed_by_user": False,
        },
    )
    assert rule_resp.status_code == 201

    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "d" * 40,
            "truncated": False,
            "files": [
                "pyproject.toml",
                "app/main.py",
                "app/pagos/router.py",
                "frontend/src/App.tsx",
            ],
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]

    planned = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert planned.status_code == 200
    body = planned.json()
    assert body["audit"]["status"] == "awaiting_confirmation"
    phases = {p["phase_number"]: p["status"] for p in body["phases"]}
    assert phases[3] == "skipped"
    assert phases[4] == "completed"
    assert len(body["functionalities"]) >= 2
    assert any(tc["requires_rule_confirmation"] and not tc["rule_confirmed"] for tc in body["test_cases"])

    confirmed = client.post(
        f"/api/v1/audits/{audit_id}/confirm-rules",
        headers=headers,
        json={"confirm_all_pending": True},
    )
    assert confirmed.status_code == 200
    c_body = confirmed.json()
    assert c_body["audit"]["status"] == "queued"
    assert all(tc["rule_confirmed"] for tc in c_body["test_cases"] if tc["requires_rule_confirmation"])

    cancelled = client.post(f"/api/v1/audits/{audit_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["audit"]["status"] == "cancelled"
