import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.models import Audit, Project
from app.db.session import SessionLocal
from app.modules.engine.executor import run_execution_phases_f5_and_f8
from app.modules.evidences.storage import LocalEvidenceStorage
from app.modules.sandbox.manager import SandboxExecResult, SandboxHandle
from app.modules.sandbox.policy import SandboxSpec


def _auth_headers(client: TestClient, email: str) -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "QA Engineer", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_evidence_storage_redacts_and_verifies_sha256(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVIDENCE_LOCAL_DIR", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()

    headers = _auth_headers(client, "ev@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Evidencia App", "repository": "acme/ev"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id},
    ).json()["audit"]["id"]

    created = client.post(
        "/api/v1/evidences",
        headers=headers,
        json={
            "audit_id": audit_id,
            "evidence_type": "log",
            "content": "Authorization: Bearer super_secret_token_1234567890\nOK",
        },
    )
    assert created.status_code == 201
    ev = created.json()
    assert ev["is_redacted"] is True
    assert len(ev["sha256_hash"]) == 64

    downloaded = client.get(f"/api/v1/evidences/{ev['id']}/content", headers=headers)
    assert downloaded.status_code == 200
    assert "super_secret_token_1234567890" not in downloaded.text
    assert "[REDACTED_TOKEN]" in downloaded.text


def test_findings_crud_codes_and_redaction(client: TestClient) -> None:
    headers = _auth_headers(client, "find@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Ventas Core", "repository": "acme/ventas"},
    ).json()["id"]
    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id},
    ).json()["audit"]["id"]

    created = client.post(
        "/api/v1/findings",
        headers=headers,
        json={
            "audit_id": audit_id,
            "module": "checkout",
            "functionality_name": "Crear orden",
            "finding_kind": "confirmed_bug",
            "severity": "critical",
            "title": "Permite total negativo en orden",
            "description": "El endpoint acepta monto -50 y persiste la orden.",
            "expected_result": "HTTP 422",
            "actual_result": "HTTP 201",
            "repro_steps": "POST /orders con total=-50",
            "technical_log": "db=postgresql://user:SecretDBPass!@db/app",
        },
    )
    assert created.status_code == 201
    f = created.json()
    assert f["code"].startswith("QA-VENT-")
    assert "SecretDBPass!" not in f["technical_log_redacted"]
    assert f["status"] == "open"

    updated = client.patch(
        f"/api/v1/findings/{f['id']}",
        headers=headers,
        json={"status": "verified"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "verified"

    detail = client.get(f"/api/v1/findings/{f['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["finding"]["code"] == f["code"]


class _StubSandboxManager:
    """Sandbox simulado exclusivamente para probar la tubería de ejecución F5/F8 en tests unitarios."""

    def __init__(self) -> None:
        self.created = 0
        self.copied = 0
        self.destroyed = 0
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        self.created += 1
        return SandboxHandle(sandbox_id=spec.sandbox_id, audit_id=spec.audit_id, runtime=spec.runtime)

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        self.copied += 1

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        self.calls += 1
        if command[0] == "bandit":
            return SandboxExecResult(exit_code=1, stdout_redacted="B101 assert_used", stderr_redacted="", duration_ms=40)
        # Primera prueba pasa, segunda falla (y contiene un secreto que debe redactarse)
        if self.calls == 1:
            return SandboxExecResult(exit_code=0, stdout_redacted="1 passed", stderr_redacted="", duration_ms=120)
        return SandboxExecResult(
            exit_code=1,
            stdout_redacted="",
            stderr_redacted="AssertionError: expected 422 got 500 token=ghp_1234567890abcdefghijklmnop",
            duration_ms=95,
        )

    def destroy(self, handle: SandboxHandle) -> None:
        self.destroyed += 1


def test_execution_f5_f8_with_stub_sandbox_creates_findings_and_cleans_up(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _auth_headers(client, "exec@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Billing", "repository": "acme/billing"},
    ).json()["id"]

    # Regla sin confirmar bloquea ejecución por API con 409
    client.post(
        f"/api/v1/projects/{project_id}/business-rules",
        headers=headers,
        json={
            "module": "billing",
            "description": "No duplicar facturas",
            "expected_behavior": "HTTP 409",
            "confirmed_by_user": False,
        },
    )

    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "e" * 40,
            "truncated": False,
            "files": [
                "pyproject.toml",
                "app/main.py",
                "app/billing/router.py",
                "tests/test_billing.py",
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
    client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)

    blocked = client.post(f"/api/v1/audits/{audit_id}/run-execution", headers=headers)
    assert blocked.status_code == 409

    # Confirmar reglas y ejecutar con stub sandbox para verificar tubería completa F5/F8
    client.post(
        f"/api/v1/audits/{audit_id}/confirm-rules",
        headers=headers,
        json={"confirm_all_pending": True},
    )

    def _fake_download(owner, repo, commit_sha, dest_dir: Path, token=None, timeout=30.0) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "app.py").write_text("def ok():\n    return True\n", encoding="utf-8")
        return dest_dir

    monkeypatch.setattr("app.modules.engine.executor.download_repo_tarball", _fake_download)

    stub = _StubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
        import uuid

        audit = db.get(Audit, uuid.UUID(audit_id))
        project = db.get(Project, uuid.UUID(project_id))
        assert audit is not None and project is not None
        run_execution_phases_f5_and_f8(
            db=db,
            audit=audit,
            project=project,
            sandbox_manager=stub,
            evidence_storage=storage,
        )

    assert stub.created == 1
    assert stub.copied == 1
    assert stub.destroyed == 1  # limpieza garantizada

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert detail["audit"]["status"] == "completed"
    assert any(f["origin"] == "runtime_verified" for f in detail["functionalities"])

    findings = client.get(f"/api/v1/findings?audit_id={audit_id}", headers=headers).json()
    assert any(f["finding_kind"] == "confirmed_bug" for f in findings)
    assert any(f["finding_kind"] == "potential_risk" for f in findings)
    assert all("ghp_1234567890" not in f["technical_log_redacted"] for f in findings)


def test_infra_errors_127_and_2_do_not_create_false_confirmed_bugs() -> None:
    from app.db.models import TestRunnerType
    from app.modules.engine.executor import _is_infra_or_env_error

    is_127, _ = _is_infra_or_env_error(127, "", "error finding executable npx", TestRunnerType.playwright)
    is_2, _ = _is_infra_or_env_error(2, "ERROR collecting test_core.py", "", TestRunnerType.pytest)
    is_real_fail, _ = _is_infra_or_env_error(1, "1 failed", "AssertionError", TestRunnerType.pytest)
    assert is_127 is True
    assert is_2 is True
    assert is_real_fail is False
