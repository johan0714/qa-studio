import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.modules.ai.sanitizer import sanitize_for_ai, wrap_untrusted_repo_data


def _auth_headers(client: TestClient, email: str) -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "QA Lead", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_pdf_export_generates_valid_pdf_document(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVIDENCE_LOCAL_DIR", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()

    headers = _auth_headers(client, "pdf@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "PDF App", "repository": "acme/pdf-app"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id},
    ).json()["audit"]["id"]

    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=headers)
    pdf_resp = client.get(f"/api/v1/reports/audits/{audit_id}/pdf", headers=headers)
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-")


def test_history_and_comparison_detects_fixed_new_and_recurring(client: TestClient) -> None:
    headers = _auth_headers(client, "hist@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Hist App", "repository": "acme/hist-app"},
    ).json()["id"]

    audit1 = client.post(
        "/api/v1/audits", headers=headers, json={"project_id": project_id}
    ).json()["audit"]["id"]
    audit2 = client.post(
        "/api/v1/audits", headers=headers, json={"project_id": project_id}
    ).json()["audit"]["id"]

    # En audit1: Bug A (se corregirá) y Bug B (recurrente)
    for title in ("Bug A corregido", "Bug B recurrente"):
        client.post(
            "/api/v1/findings",
            headers=headers,
            json={
                "audit_id": audit1,
                "module": "orders",
                "functionality_name": "Checkout",
                "severity": "high",
                "title": title,
                "description": "Detalle del error",
            },
        )

    # En audit2: Bug B (recurrente) y Bug C (nuevo)
    for title in ("Bug B recurrente", "Bug C nuevo"):
        client.post(
            "/api/v1/findings",
            headers=headers,
            json={
                "audit_id": audit2,
                "module": "orders",
                "functionality_name": "Checkout",
                "severity": "high",
                "title": title,
                "description": "Detalle del error",
            },
        )

    hist = client.get(f"/api/v1/history/projects/{project_id}", headers=headers)
    assert hist.status_code == 200
    assert len(hist.json()) == 2

    cmp = client.get(
        f"/api/v1/history/compare?base_audit_id={audit1}&target_audit_id={audit2}",
        headers=headers,
    )
    assert cmp.status_code == 200
    data = cmp.json()
    assert data["delta_summary"]["fixed_count"] == 1
    assert data["delta_summary"]["new_count"] == 1
    assert data["delta_summary"]["recurring_count"] == 1


def test_ai_sanitizer_strips_pii_secrets_and_logs_consent(client: TestClient) -> None:
    sample = (
        "contact=maria.perez@empresa.com tel=+57 300-555-1234 "
        "token=ghp_1234567890abcdefghijklmnop"
    )
    sanitized = sanitize_for_ai(sample)
    assert "maria.perez@empresa.com" not in sanitized.sanitized_text
    assert "300-555-1234" not in sanitized.sanitized_text
    assert "ghp_1234567890" not in sanitized.sanitized_text
    assert sanitized.redacted_items_count >= 3

    wrapped = wrap_untrusted_repo_data(sanitized.sanitized_text)
    assert "<UNTRUSTED_REPO_DATA>" in wrapped

    headers = _auth_headers(client, "ai@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "AI App", "repository": "acme/ai"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits", headers=headers, json={"project_id": project_id}
    ).json()["audit"]["id"]

    consent = client.post(
        "/api/v1/ai/consent",
        headers=headers,
        json={
            "audit_id": audit_id,
            "scope_summary": "Análisis de resumen de hallazgos",
            "sample_content": sample,
            "approved": True,
        },
    )
    assert consent.status_code == 201
    assert consent.json()["redacted_items_count"] >= 3
    assert consent.json()["approved"] is True
