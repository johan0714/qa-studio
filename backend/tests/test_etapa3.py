import os

from fastapi.testclient import TestClient

from app.modules.engine.adapters.registry import select_adapter
from app.workers.celery_app import celery_app


def _auth_headers(client: TestClient, email: str) -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "QA Lead", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_audit_pause_and_resume_lifecycle(client: TestClient) -> None:
    headers = _auth_headers(client, "pause@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Pause App", "repository": "acme/pause"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits", headers=headers, json={"project_id": project_id}
    ).json()["audit"]["id"]

    # No se puede reanudar si no está pausada
    assert client.post(f"/api/v1/audits/{audit_id}/resume", headers=headers).status_code == 409

    paused = client.post(f"/api/v1/audits/{audit_id}/pause", headers=headers)
    assert paused.status_code == 200
    assert paused.json()["audit"]["status"] == "paused"

    resumed = client.post(f"/api/v1/audits/{audit_id}/resume", headers=headers)
    assert resumed.status_code == 200
    assert resumed.json()["audit"]["status"] == "queued"

    # Cancelada no se puede pausar
    client.post(f"/api/v1/audits/{audit_id}/cancel", headers=headers)
    assert client.post(f"/api/v1/audits/{audit_id}/pause", headers=headers).status_code == 409


def test_node_web_adapter_selected_and_builds_plan() -> None:
    files = [
        "package.json",
        "src/routes/orders.ts",
        "src/pages/Checkout.tsx",
        "src/pages/Checkout.test.tsx",
    ]
    adapter = select_adapter(files)
    assert adapter is not None
    assert adapter.name == "node_web"
    fns = adapter.discover_functionalities(files, critical_keywords=("checkout",))
    assert any(f.name == "UI Checkout" and f.is_critical for f in fns)
    plan = adapter.build_test_plan(fns, [])
    assert len(plan) >= 2


def test_celery_tasks_registered() -> None:
    import app.workers.tasks  # noqa: F401

    assert "qa_studio.run_audit_planning" in celery_app.tasks
    assert "qa_studio.run_audit_execution" in celery_app.tasks
