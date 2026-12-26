"""Pruebas de regresión para las correcciones de la auditoría de QA Studio."""

import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.models import Audit, Functionality, Project, TestCase, TestRunnerType
from app.db.session import SessionLocal
from app.modules.engine.executor import run_execution_phases_f5_and_f8
from app.modules.evidences.storage import LocalEvidenceStorage
from app.modules.github.service import GitHubIntegrationError
from app.modules.sandbox.manager import (
    SandboxExecResult,
    SandboxHandle,
    SandboxUnavailableError,
)
from app.modules.sandbox.policy import SandboxSpec


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "QA Auditor", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


class _AllGreenStubSandboxManager:
    """Sandbox simulado donde cualquier prueba que se ejecute responde en verde."""

    def __init__(self, *, fail_copy: bool = False) -> None:
        self.fail_copy = fail_copy
        self.created = 0
        self.copied = 0
        self.execute_calls = 0
        self.commands: list[list[str]] = []
        self.destroyed = 0

    def is_available(self) -> bool:
        return True

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        self.created += 1
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        self.copied += 1
        if self.fail_copy:
            raise SandboxUnavailableError("Error simulado al copiar código al workspace.")

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        self.execute_calls += 1
        self.commands.append(list(command))
        return SandboxExecResult(
            exit_code=0,
            stdout_redacted="1 passed",
            stderr_redacted="",
            duration_ms=10,
        )

    def destroy(self, handle: SandboxHandle) -> None:
        self.destroyed += 1


class _NoCopyStubSandboxManager:
    """Sandbox simulado que no implementa copy_dir_to_workspace."""

    def __init__(self) -> None:
        self.created = 0
        self.execute_calls = 0
        self.destroyed = 0

    def is_available(self) -> bool:
        return True

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        self.created += 1
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        self.execute_calls += 1
        return SandboxExecResult(
            exit_code=0,
            stdout_redacted="1 passed",
            stderr_redacted="",
            duration_ms=10,
        )

    def destroy(self, handle: SandboxHandle) -> None:
        self.destroyed += 1


def _ok_download_factory(files: list[str]):
    def _ok_download(owner, repo, commit_sha, dest_dir: Path, token=None, timeout=30.0):
        dest_dir.mkdir(parents=True, exist_ok=True)
        for rel in files:
            target = dest_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# stub\n", encoding="utf-8")
        return dest_dir

    return _ok_download


def _setup_planned_audit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    email: str,
) -> tuple[dict[str, str], str, str]:
    headers = _auth_headers(client, email)
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 1", "repository": "acme/demo-app"},
    ).json()["id"]

    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "a" * 40,
            "truncated": False,
            "files": ["pyproject.toml", "app/main.py", "app/orders/router.py"],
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
    assert len(planned.json()["test_cases"]) > 0
    return headers, project_id, audit_id


# ---------------- PUNTO 1 ----------------


def test_point1_tarball_download_failure_fails_audit_not_approved_and_runs_zero_tests(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 1: si falla la descarga del commit, falla la auditoría, dictamen NO APROBADO y 0 pruebas."""
    headers, project_id, audit_id = _setup_planned_audit(
        client, monkeypatch, "p1-download@qastudio.example"
    )

    def _fail_download(*args, **kwargs):
        raise GitHubIntegrationError("No se pudo descargar el tarball del commit (HTTP 404).")

    monkeypatch.setattr("app.modules.engine.executor.download_repo_tarball", _fail_download)

    stub = _AllGreenStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))

    with SessionLocal() as db:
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

    assert stub.execute_calls == 0
    assert stub.destroyed == 1

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert detail["audit"]["status"] == "failed"
    assert detail["audit"]["verdict"] == "not_approved"
    phases = {p["phase_number"]: p["status"] for p in detail["phases"]}
    assert phases[5] == "failed"
    assert all(f["result"] == "not_tested" for f in detail["functionalities"])

    progress = client.get(f"/api/v1/audits/{audit_id}/progress", headers=headers).json()
    assert progress["executed_tests"] == 0

    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers)
    assert report.status_code == 200
    assert report.json()["verdict"] == "not_approved"
    assert report.json()["summary_json"]["test_matrix"]["executed"] == 0


def test_point1_copy_to_workspace_failure_fails_audit_not_approved_and_runs_zero_tests(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 1: si falla la copia al workspace aislado, falla la auditoría, dictamen NO APROBADO y 0 pruebas."""
    headers, project_id, audit_id = _setup_planned_audit(
        client, monkeypatch, "p1-copy@qastudio.example"
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(["app.py"]),
    )

    stub = _AllGreenStubSandboxManager(fail_copy=True)
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))

    with SessionLocal() as db:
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

    assert stub.copied == 1
    assert stub.execute_calls == 0
    assert stub.destroyed == 1

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert detail["audit"]["status"] == "failed"
    assert detail["audit"]["verdict"] == "not_approved"
    phases = {p["phase_number"]: p["status"] for p in detail["phases"]}
    assert phases[5] == "failed"

    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers)
    assert report.status_code == 200
    assert report.json()["verdict"] == "not_approved"
    assert report.json()["summary_json"]["test_matrix"]["executed"] == 0


def test_point1_missing_copy_capability_fails_audit_not_approved_and_runs_zero_tests(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 1: si el sandbox no soporta copiar código, no se ejecuta ninguna prueba y es NO APROBADO."""
    headers, project_id, audit_id = _setup_planned_audit(
        client, monkeypatch, "p1-nocopy@qastudio.example"
    )

    stub = _NoCopyStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))

    with SessionLocal() as db:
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

    assert stub.execute_calls == 0
    assert stub.destroyed == 1

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert detail["audit"]["status"] == "failed"
    assert detail["audit"]["verdict"] == "not_approved"
    phases = {p["phase_number"]: p["status"] for p in detail["phases"]}
    assert phases[5] == "failed"


def test_point1_empty_tarball_fails_audit_not_approved_and_runs_zero_tests(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 1: si el tarball descargado está vacío, falla la auditoría, dictamen NO APROBADO y 0 pruebas."""
    headers, project_id, audit_id = _setup_planned_audit(
        client, monkeypatch, "p1-empty@qastudio.example"
    )

    def _empty_download(owner, repo, commit_sha, dest_dir: Path, token=None, timeout=30.0):
        dest_dir.mkdir(parents=True, exist_ok=True)
        return dest_dir

    monkeypatch.setattr("app.modules.engine.executor.download_repo_tarball", _empty_download)

    stub = _AllGreenStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))

    with SessionLocal() as db:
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

    assert stub.copied == 0
    assert stub.execute_calls == 0
    assert stub.destroyed == 1

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert detail["audit"]["status"] == "failed"
    assert detail["audit"]["verdict"] == "not_approved"
    phases = {p["phase_number"]: p["status"] for p in detail["phases"]}
    assert phases[5] == "failed"

    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers)
    assert report.status_code == 200
    assert report.json()["verdict"] == "not_approved"
    assert report.json()["summary_json"]["test_matrix"]["executed"] == 0


# ---------------- PUNTO 2 ----------------


def test_point2_generic_commands_never_mark_functionalities_as_works_and_report_globally(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 2: comandos genéricos en verde NO marcan funciones como works y se reportan como suite global."""
    headers = _auth_headers(client, "p2-generic@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 2 Generic", "repository": "acme/demo-p2"},
    ).json()["id"]

    repo_files = [
        "pyproject.toml",
        "app/main.py",
        "app/orders/router.py",
        "app/auth/router.py",
        "frontend/src/App.tsx",
    ]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "b" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(repo_files),
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    planned = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert planned.status_code == 200
    assert len(planned.json()["functionalities"]) == 4

    stub = _AllGreenStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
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

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert len(detail["functionalities"]) == 4
    # Ninguna de las 4 funciones tuvo prueba específica: ninguna puede quedar works ni runtime_verified
    assert all(f["result"] == "not_tested" for f in detail["functionalities"])
    assert all(f["origin"] == "code_detected" for f in detail["functionalities"])

    # No se repiten comandos genéricos idénticos por cada función
    pytest_generic_runs = [c for c in stub.commands if c == ["pytest", "-q"]]
    playwright_generic_runs = [
        c for c in stub.commands if c == ["npx", "playwright", "test", "--reporter=list"]
    ]
    assert len(pytest_generic_runs) <= 1
    assert len(playwright_generic_runs) <= 1

    # Resultado global reportado en F5 y en el informe final, sin aprobar funciones críticas no probadas
    p5 = next(p for p in detail["phases"] if p["phase_number"] == 5)
    assert len(p5["summary"].get("global_suites", [])) >= 1
    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers).json()
    assert len(report["summary_json"].get("global_suite_results", [])) >= 1
    assert report["verdict"] != "approved"


def test_point2_linked_testcase_with_generic_command_cannot_mark_functionality_works(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 2: incluso si un TestCase apunta a functionality_id, un comando genérico no marca works."""
    headers = _auth_headers(client, "p2-linked@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 2 Linked", "repository": "acme/demo-p2-linked"},
    ).json()["id"]

    repo_files = ["pyproject.toml", "app/billing/router.py"]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "c" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(repo_files),
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)

    # Inserta manualmente un TestCase ligado a la funcionalidad pero SIN objetivo específico
    with SessionLocal() as db:
        fn = db.query(Functionality).filter(Functionality.audit_id == uuid.UUID(audit_id)).first()
        assert fn is not None
        db.add(
            TestCase(
                audit_id=uuid.UUID(audit_id),
                functionality_id=fn.id,
                category="normal",
                title="Caso genérico ligado a función",
                preconditions="Sandbox activo",
                inputs={"module": fn.module},
                expected_result="OK",
                requires_rule_confirmation=False,
                rule_confirmed=True,
                runner_type=TestRunnerType.pytest,
            )
        )
        db.commit()

    stub = _AllGreenStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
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

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert all(f["result"] == "not_tested" for f in detail["functionalities"])
    assert all(f["origin"] == "code_detected" for f in detail["functionalities"])


def test_point2_specific_test_marks_only_exercised_functionality_as_works(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 2: solo la función ejercitada por una prueba específica queda works; las demás quedan not_tested."""
    headers = _auth_headers(client, "p2-specific@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 2 Specific", "repository": "acme/demo-p2-spec"},
    ).json()["id"]

    repo_files = [
        "pyproject.toml",
        "app/main.py",
        "app/orders/router.py",
        "app/auth/router.py",
        "tests/test_orders.py",
    ]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "d" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(repo_files),
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    planned = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert planned.status_code == 200

    stub = _AllGreenStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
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

    assert ["pytest", "-q", "tests/test_orders.py"] in stub.commands

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    by_name = {f["name"]: f for f in detail["functionalities"]}
    assert by_name["API orders/router"]["result"] == "works"
    assert by_name["API orders/router"]["origin"] == "runtime_verified"
    assert by_name["API app/main"]["result"] == "not_tested"
    assert by_name["API app/main"]["origin"] == "code_detected"
    assert by_name["API auth/router"]["result"] == "not_tested"
    assert by_name["API auth/router"]["origin"] == "code_detected"


# ---------------- PUNTO 3 ----------------


class _EnvErrorStubSandboxManager:
    """Sandbox simulado donde todos los comandos de pruebas fallan por error de entorno (127/2/5)."""

    def __init__(self) -> None:
        self.created = 0
        self.copied = 0
        self.destroyed = 0

    def is_available(self) -> bool:
        return True

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        self.created += 1
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        self.copied += 1

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        if command[0] == "bandit":
            return SandboxExecResult(exit_code=0, stdout_redacted="", stderr_redacted="", duration_ms=10)
        if command[0] == "npx":
            return SandboxExecResult(
                exit_code=127,
                stdout_redacted="",
                stderr_redacted="error finding executable npx: not found",
                duration_ms=5,
            )
        return SandboxExecResult(
            exit_code=2,
            stdout_redacted="ERROR collecting tests/test_orders.py",
            stderr_redacted="ModuleNotFoundError: No module named 'missing_dep'",
            duration_ms=15,
        )

    def destroy(self, handle: SandboxHandle) -> None:
        self.destroyed += 1


def test_point3_all_env_error_runs_produce_not_approved_verdict() -> None:
    """Punto 3: con 0 aprobadas y solo errores de entorno (o sin pruebas), el dictamen debe ser NO APROBADO."""
    from app.db.models import (
        AuditPhase,
        AuditVerdict,
        FunctionalityOrigin,
        FunctionalityResult,
        PhaseStatus,
        TestRun,
        TestRunStatus,
    )
    from app.modules.reports.verdict import evaluate_verdict

    ok_phases = [
        AuditPhase(phase_number=3, name="Entorno", status=PhaseStatus.completed),
        AuditPhase(phase_number=5, name="Funcionales", status=PhaseStatus.completed),
    ]
    eight_env_errors = [TestRun(status=TestRunStatus.error) for _ in range(8)]
    untested_critical = [
        Functionality(
            module="auth",
            name="API auth/router",
            origin=FunctionalityOrigin.code_detected,
            is_critical=True,
            result=FunctionalityResult.not_tested,
        )
    ]

    res_only_errors = evaluate_verdict(ok_phases, [], [], eight_env_errors)
    assert res_only_errors.verdict == AuditVerdict.not_approved

    res_errors_with_crit = evaluate_verdict(ok_phases, untested_critical, [], eight_env_errors)
    assert res_errors_with_crit.verdict == AuditVerdict.not_approved

    res_no_runs = evaluate_verdict(ok_phases, [], [], [])
    assert res_no_runs.verdict == AuditVerdict.not_approved


def test_point3_execution_with_only_env_errors_produces_not_approved_report(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 3 (E2E): si todas las pruebas terminan con error de entorno en F5, el informe es NO APROBADO."""
    headers = _auth_headers(client, "p3-enverr@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 3", "repository": "acme/demo-p3"},
    ).json()["id"]

    repo_files = [
        "pyproject.toml",
        "app/main.py",
        "app/orders/router.py",
        "frontend/src/App.tsx",
        "tests/test_orders.py",
    ]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "f" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(repo_files),
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    planned = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert planned.status_code == 200

    stub = _EnvErrorStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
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

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    assert detail["audit"]["verdict"] == "not_approved"

    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers).json()
    assert report["verdict"] == "not_approved"
    assert report["summary_json"]["test_matrix"]["passed"] == 0
    assert report["summary_json"]["test_matrix"]["executed"] == 0
    assert report["summary_json"]["test_matrix"]["infra_errors"] >= 1


# ---------------- PUNTO 4 ----------------


def test_point4_validation_bench_runs_real_engine_not_handwritten_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Punto 4: si el motor real devuelve 0 hallazgos, el banco DEBE medir 0 TP y 5 FN (no sondas a mano)."""
    from app.modules.engine.runtime_prober import LiveProbeResult
    from app.modules.validation_bench import runner as bench_runner

    # Si el banco usa el motor real, silenciar los analizadores y el prober debe resultar en 0 detecciones.
    monkeypatch.setattr(
        "app.modules.engine.analyzers.run_all_static_and_ux_analyzers",
        lambda workspace: {6: [], 7: [], 8: [], 10: []},
    )
    monkeypatch.setattr(
        "app.modules.engine.runtime_prober.run_live_probe_on_directory",
        lambda workspace, **kwargs: LiveProbeResult(booted=False, boot_error="desactivado en test"),
        raising=False,
    )
    if hasattr(bench_runner, "run_all_static_and_ux_analyzers"):
        monkeypatch.setattr(
            bench_runner,
            "run_all_static_and_ux_analyzers",
            lambda workspace: {6: [], 7: [], 8: [], 10: []},
        )
    if hasattr(bench_runner, "run_live_probe_on_directory"):
        monkeypatch.setattr(
            bench_runner,
            "run_live_probe_on_directory",
            lambda workspace, **kwargs: LiveProbeResult(booted=False, boot_error="desactivado en test"),
        )

    outcome = bench_runner.execute_validation_benchmark()
    assert outcome.seeded_bugs_total == 5
    assert outcome.detected_true_positives == 0
    assert outcome.missed_false_negatives == 5
    assert outcome.false_positives == 0
    assert outcome.recall == 0.0


def test_point4_validation_bench_counts_real_engine_false_positives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Punto 4: un hallazgo del motor real sobre una ruta sana debe contarse como falso positivo."""
    from app.db.models import FindingKind, FindingSeverity
    from app.modules.engine.analyzers import AnalyzerIssue
    from app.modules.engine.runtime_prober import LiveProbeResult
    from app.modules.validation_bench import runner as bench_runner

    fake_issues = {
        6: [],
        7: [],
        8: [
            AnalyzerIssue(
                phase_number=8,
                module="validation_app",
                functionality_name="Autorización en GET /admin/export",
                finding_kind=FindingKind.potential_risk,
                severity=FindingSeverity.high,
                title="Endpoint sensible sin autenticación: GET /admin/export",
                description="Sin Depends de auth.",
                expected_result="401/403",
                actual_result="200",
                repro_steps="GET /admin/export",
                technical_log="app.py:48",
                probable_cause="Sin auth",
                suggested_fix="Agregar Depends",
            ),
            AnalyzerIssue(
                phase_number=8,
                module="validation_app",
                functionality_name="GET /health",
                finding_kind=FindingKind.potential_risk,
                severity=FindingSeverity.low,
                title="Falsa alarma en GET /health",
                description="Alerta ficticia sobre un endpoint sano.",
                expected_result="OK",
                actual_result="Falsa alarma",
                repro_steps="GET /health",
                technical_log="app.py:27",
                probable_cause="Ruido",
                suggested_fix="N/A",
            ),
        ],
        10: [],
    }
    monkeypatch.setattr(
        "app.modules.engine.analyzers.run_all_static_and_ux_analyzers",
        lambda workspace: fake_issues,
    )
    monkeypatch.setattr(
        "app.modules.engine.runtime_prober.run_live_probe_on_directory",
        lambda workspace, **kwargs: LiveProbeResult(booted=False, boot_error="desactivado en test"),
        raising=False,
    )
    if hasattr(bench_runner, "run_all_static_and_ux_analyzers"):
        monkeypatch.setattr(
            bench_runner,
            "run_all_static_and_ux_analyzers",
            lambda workspace: fake_issues,
        )
    if hasattr(bench_runner, "run_live_probe_on_directory"):
        monkeypatch.setattr(
            bench_runner,
            "run_live_probe_on_directory",
            lambda workspace, **kwargs: LiveProbeResult(booted=False, boot_error="desactivado en test"),
        )

    outcome = bench_runner.execute_validation_benchmark()
    assert outcome.detected_true_positives == 1
    assert outcome.missed_false_negatives == 4
    assert outcome.false_positives == 1
    assert outcome.precision == 0.5
    assert outcome.recall == 0.2


def test_point4_validation_bench_honestly_measures_real_engine_on_validation_app() -> None:
    """Punto 4: contra validation_app real, reporta solo lo que el motor real detecta (2 de 5 hoy, 0 FP)."""
    from app.modules.validation_bench.runner import execute_validation_benchmark

    outcome = execute_validation_benchmark()
    assert outcome.seeded_bugs_total == 5
    assert outcome.detected_true_positives + outcome.missed_false_negatives == 5
    # El motor actual detecta SEED-001 (F6) y SEED-003 (F8/F9), y honestamente omite SEED-002, SEED-004 y SEED-005
    assert outcome.detected_true_positives == 2
    assert outcome.missed_false_negatives == 3
    assert outcome.false_positives == 0
    assert outcome.precision == 1.0
    assert outcome.recall == 0.4

    by_id = {d["id"]: d for d in outcome.details if d.get("kind") == "seeded_bug"}
    assert by_id["SEED-001"]["detected"] is True
    assert by_id["SEED-003"]["detected"] is True
    assert by_id["SEED-002"]["detected"] is False
    assert by_id["SEED-004"]["detected"] is False
    assert by_id["SEED-005"]["detected"] is False


# ---------------- PUNTO 5 ----------------


def test_point5_public_registration_closed_after_first_user_and_admin_creates_users(
    client: TestClient,
) -> None:
    """Punto 5: el administrador inicial se crea por bootstrap controlado; registro público cerrado."""
    first = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "p5-admin@qastudio.example",
            "full_name": "Admin Principal",
            "password": "StrongPassword!123",
        },
    )
    assert first.status_code == 201
    assert first.json()["user"]["role"] == "admin"
    admin_headers = {"Authorization": f"Bearer {first.json()['access_token']}"}

    # Un segundo intento de registro público debe ser rechazado con 403
    public_second = client.post(
        "/api/v1/auth/register",
        json={
            "email": "p5-intruder@qastudio.example",
            "full_name": "Usuario Externo",
            "password": "StrongPassword!456",
        },
    )
    assert public_second.status_code == 403

    # El administrador sí puede crear nuevos usuarios
    created = client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": "p5-auditor@qastudio.example",
            "full_name": "Auditor Autorizado",
            "password": "StrongPassword!789",
            "role": "auditor",
        },
    )
    assert created.status_code == 201
    assert created.json()["role"] == "auditor"

    # El usuario creado por admin puede iniciar sesión, pero no crear otros usuarios
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "p5-auditor@qastudio.example", "password": "StrongPassword!789"},
    )
    assert login.status_code == 200
    auditor_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    non_admin_create = client.post(
        "/api/v1/auth/users",
        headers=auditor_headers,
        json={
            "email": "p5-other@qastudio.example",
            "full_name": "No Permitido",
            "password": "StrongPassword!999",
            "role": "auditor",
        },
    )
    assert non_admin_create.status_code == 403


def test_point5_user_isolation_across_all_endpoints(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 5: cada usuario accede únicamente a sus propios proyectos y recursos en todos los endpoints."""
    monkeypatch.setenv("EVIDENCE_LOCAL_DIR", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()

    # Usuario A (admin inicial mediante bootstrap controlado)
    reg_a = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "owner-a@qastudio.example",
            "full_name": "Owner A",
            "password": "StrongPassword!123",
        },
    )
    assert reg_a.status_code == 201
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}

    # Usuario B creado por el administrador
    created_b = client.post(
        "/api/v1/auth/users",
        headers=headers_a,
        json={
            "email": "owner-b@qastudio.example",
            "full_name": "Owner B",
            "password": "StrongPassword!456",
            "role": "auditor",
        },
    )
    assert created_b.status_code == 201
    login_b = client.post(
        "/api/v1/auth/login",
        json={"email": "owner-b@qastudio.example", "password": "StrongPassword!456"},
    )
    assert login_b.status_code == 200
    headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}

    # Usuario A crea Proyecto A con todos sus recursos asociados
    proj_a = client.post(
        "/api/v1/projects",
        headers=headers_a,
        json={"name": "Proyecto Secreto A", "repository": "acme/secret-a"},
    ).json()["id"]
    client.put(
        f"/api/v1/projects/{proj_a}/env-vars",
        headers=headers_a,
        json={"key": "API_TOKEN", "value": "top-secret-value", "is_secret": True},
    )
    rule_a = client.post(
        f"/api/v1/projects/{proj_a}/business-rules",
        headers=headers_a,
        json={
            "module": "pagos",
            "description": "No aceptar montos negativos",
            "expected_behavior": "HTTP 422",
            "is_critical": True,
        },
    ).json()["id"]
    audit_a = client.post(
        "/api/v1/audits",
        headers=headers_a,
        json={"project_id": proj_a},
    ).json()["audit"]["id"]
    finding_a = client.post(
        "/api/v1/findings",
        headers=headers_a,
        json={
            "audit_id": audit_a,
            "module": "pagos",
            "functionality_name": "Cobro",
            "severity": "high",
            "title": "Hallazgo privado A",
            "description": "Detalle confidencial A",
        },
    ).json()["id"]
    evidence_a = client.post(
        "/api/v1/evidences",
        headers=headers_a,
        json={"audit_id": audit_a, "evidence_type": "log", "content": "log privado A"},
    ).json()["id"]
    client.post(f"/api/v1/reports/audits/{audit_a}/generate", headers=headers_a)
    client.post(
        "/api/v1/ai/consent",
        headers=headers_a,
        json={"audit_id": audit_a, "scope_summary": "Resumen privado A", "approved": True},
    )

    # Usuario B crea su propio Proyecto B y Auditoría B
    proj_b = client.post(
        "/api/v1/projects",
        headers=headers_b,
        json={"name": "Proyecto Propio B", "repository": "beta/own-b"},
    ).json()["id"]
    audit_b = client.post(
        "/api/v1/audits",
        headers=headers_b,
        json={"project_id": proj_b},
    ).json()["audit"]["id"]

    # 1. Listados aislados: B solo ve lo suyo; A solo ve lo suyo
    assert [p["id"] for p in client.get("/api/v1/projects", headers=headers_b).json()] == [proj_b]
    assert [p["id"] for p in client.get("/api/v1/projects", headers=headers_a).json()] == [proj_a]
    assert [a["id"] for a in client.get("/api/v1/audits", headers=headers_b).json()] == [audit_b]
    assert [a["id"] for a in client.get("/api/v1/audits", headers=headers_a).json()] == [audit_a]
    assert client.get("/api/v1/findings", headers=headers_b).json() == []
    assert client.get("/api/v1/evidences", headers=headers_b).json() == []
    assert client.get("/api/v1/reports", headers=headers_b).json() == []
    assert client.get("/api/v1/ai/consents", headers=headers_b).json() == []

    # 2. Usuario B NO puede leer ni modificar Proyecto A ni ninguno de sus subrecursos
    assert client.get(f"/api/v1/projects/{proj_a}", headers=headers_b).status_code == 404
    assert (
        client.patch(
            f"/api/v1/projects/{proj_a}",
            headers=headers_b,
            json={"repository": "evil/hijacked"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/v1/projects/{proj_a}", headers=headers_b).status_code == 404
    assert client.get(f"/api/v1/projects/{proj_a}/env-vars", headers=headers_b).status_code == 404
    assert (
        client.put(
            f"/api/v1/projects/{proj_a}/env-vars",
            headers=headers_b,
            json={"key": "HACK", "value": "1"},
        ).status_code
        == 404
    )
    assert (
        client.delete(f"/api/v1/projects/{proj_a}/env-vars/API_TOKEN", headers=headers_b).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/projects/{proj_a}/business-rules", headers=headers_b).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/projects/{proj_a}/business-rules",
            headers=headers_b,
            json={"module": "x", "description": "hack rule", "expected_behavior": "none"},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/projects/{proj_a}/business-rules/{rule_a}",
            headers=headers_b,
            json={"confirmed_by_user": True},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/projects/{proj_a}/business-rules/{rule_a}", headers=headers_b
        ).status_code
        == 404
    )
    assert client.post(f"/api/v1/projects/{proj_a}/detect", headers=headers_b).status_code == 404

    # 3. Usuario B NO puede acceder a auditorías, hallazgos, evidencias, reportes, historial ni IA de A
    assert (
        client.post("/api/v1/audits", headers=headers_b, json={"project_id": proj_a}).status_code
        == 404
    )
    assert client.get(f"/api/v1/audits/{audit_a}", headers=headers_b).status_code == 404
    assert client.get(f"/api/v1/audits/{audit_a}/progress", headers=headers_b).status_code == 404
    assert (
        client.get(f"/api/v1/audits/{audit_a}/events/stream", headers=headers_b).status_code == 404
    )
    assert (
        client.get(f"/api/v1/audits/{audit_a}/logs/download", headers=headers_b).status_code == 404
    )
    assert (
        client.post(f"/api/v1/audits/{audit_a}/run-planning", headers=headers_b).status_code == 404
    )
    assert (
        client.post(f"/api/v1/audits/{audit_a}/run-execution", headers=headers_b).status_code == 404
    )
    assert (
        client.post(
            f"/api/v1/audits/{audit_a}/confirm-rules",
            headers=headers_b,
            json={"confirm_all_pending": True},
        ).status_code
        == 404
    )
    assert client.post(f"/api/v1/audits/{audit_a}/pause", headers=headers_b).status_code == 404
    assert client.post(f"/api/v1/audits/{audit_a}/resume", headers=headers_b).status_code == 404
    assert client.post(f"/api/v1/audits/{audit_a}/cancel", headers=headers_b).status_code == 404

    assert (
        client.post(
            "/api/v1/findings",
            headers=headers_b,
            json={
                "audit_id": audit_a,
                "module": "x",
                "title": "Injected",
                "description": "Injected desc",
            },
        ).status_code
        == 404
    )
    assert client.get(f"/api/v1/findings/{finding_a}", headers=headers_b).status_code == 404
    assert (
        client.patch(
            f"/api/v1/findings/{finding_a}", headers=headers_b, json={"status": "discarded"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/evidences",
            headers=headers_b,
            json={"audit_id": audit_a, "evidence_type": "log", "content": "injected"},
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/evidences/{evidence_a}/content", headers=headers_b).status_code == 404
    )
    assert client.get(f"/api/v1/reports/audits/{audit_a}", headers=headers_b).status_code == 404
    assert (
        client.post(f"/api/v1/reports/audits/{audit_a}/generate", headers=headers_b).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/reports/audits/{audit_a}/pdf", headers=headers_b).status_code == 404
    )
    assert (
        client.get(f"/api/v1/reports/audits/{audit_a}/gate", headers=headers_b).status_code == 404
    )
    assert client.get(f"/api/v1/history/projects/{proj_a}", headers=headers_b).status_code == 404
    assert (
        client.get(
            f"/api/v1/history/compare?base_audit_id={audit_a}&target_audit_id={audit_a}",
            headers=headers_b,
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/ai/consent",
            headers=headers_b,
            json={"audit_id": audit_a, "scope_summary": "hack consent", "approved": True},
        ).status_code
        == 404
    )

    # Confirmar que el repositorio de Proyecto A sigue intacto
    proj_a_state = client.get(f"/api/v1/projects/{proj_a}", headers=headers_a).json()
    assert proj_a_state["repo_owner"] == "acme"
    assert proj_a_state["repo_name"] == "secret-a"


# ---------------- PUNTO 6 ----------------


class _ApiFailStubSandboxManager:
    """Sandbox simulado donde fallan las pruebas API (reglas de negocio) y aprueban el resto."""

    def __init__(self) -> None:
        self.created = 0
        self.copied = 0
        self.destroyed = 0

    def is_available(self) -> bool:
        return True

    def create(self, spec: SandboxSpec) -> SandboxHandle:
        self.created += 1
        return SandboxHandle(
            sandbox_id=spec.sandbox_id,
            audit_id=spec.audit_id,
            runtime=spec.runtime,
        )

    def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
        self.copied += 1

    def execute(
        self,
        handle: SandboxHandle,
        command: list[str],
        timeout_seconds: int,
        extra_secrets: tuple[str, ...] = (),
    ) -> SandboxExecResult:
        if command[0] == "pytest" and "-k" in command:
            return SandboxExecResult(
                exit_code=1,
                stdout_redacted="1 failed",
                stderr_redacted="AssertionError: regla de negocio incumplida",
                duration_ms=25,
            )
        return SandboxExecResult(
            exit_code=0,
            stdout_redacted="1 passed",
            stderr_redacted="",
            duration_ms=15,
        )

    def destroy(self, handle: SandboxHandle) -> None:
        self.destroyed += 1


def test_point6_failing_critical_business_rule_creates_critical_finding_and_not_approved(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 6: si falla una regla de negocio marcada como crítica, el hallazgo debe ser critical (NO APROBADO)."""
    headers = _auth_headers(client, "p6-rules@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 6", "repository": "acme/demo-p6"},
    ).json()["id"]

    # Regla crítica confirmada
    crit_rule = client.post(
        f"/api/v1/projects/{project_id}/business-rules",
        headers=headers,
        json={
            "module": "pagos",
            "description": "No emitir factura con monto negativo",
            "expected_behavior": "Rechazar con HTTP 422",
            "is_critical": True,
            "confirmed_by_user": True,
        },
    )
    assert crit_rule.status_code == 201

    # Regla NO crítica confirmada (control para comprobar que sigue siendo high)
    normal_rule = client.post(
        f"/api/v1/projects/{project_id}/business-rules",
        headers=headers,
        json={
            "module": "reportes",
            "description": "Ordenar exportaciones por fecha descendente",
            "expected_behavior": "Lista ordenada por fecha",
            "is_critical": False,
            "confirmed_by_user": True,
        },
    )
    assert normal_rule.status_code == 201

    repo_files = ["pyproject.toml", "app/main.py"]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "6" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(repo_files),
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    planned = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert planned.status_code == 200

    stub = _ApiFailStubSandboxManager()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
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

    findings = client.get(f"/api/v1/findings?audit_id={audit_id}", headers=headers).json()
    crit_findings = [f for f in findings if "monto negativo" in f["title"].lower()]
    normal_findings = [f for f in findings if "ordenar exportaciones" in f["title"].lower()]

    assert len(crit_findings) == 1
    assert crit_findings[0]["severity"] == "critical"
    assert crit_findings[0]["finding_kind"] == "confirmed_bug"

    assert len(normal_findings) == 1
    assert normal_findings[0]["severity"] == "high"

    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers).json()
    assert report["verdict"] == "not_approved"
    assert report["open_critical_count"] >= 1


# ---------------- PUNTO 7 ----------------


def test_point7_runner_dockerfile_includes_node_playwright_and_preserves_hardening() -> None:
    """Punto 7: runner/images/Dockerfile.base debe incluir Node, Playwright y Chromium sin perder endurecimiento."""
    repo_root = Path(__file__).resolve().parents[2]
    dockerfile = repo_root / "runner" / "images" / "Dockerfile.base"
    assert dockerfile.is_file()
    content = dockerfile.read_text(encoding="utf-8")
    low = content.lower()

    assert "nodejs" in low or "nodesource" in low
    assert "@playwright/test" in low
    assert "playwright install" in low and "chromium" in low
    assert "playwright_browsers_path" in low
    assert "node_path" in low
    assert "user 65532:65532" in low
    assert "extra_pip_packages" in low and "extra_npm_packages" in low


def test_point7_playwright_missing_deps_or_no_tests_marks_ui_as_not_tested(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 7: si Playwright falla por dependencias faltantes o sin pruebas, la interfaz queda not_tested (No probada)."""
    from app.modules.engine.executor import _is_infra_or_env_error

    is_no_tests, _ = _is_infra_or_env_error(
        1, "Error: No tests found.", "", TestRunnerType.playwright
    )
    is_missing_mod, _ = _is_infra_or_env_error(
        1, "", "Error: Cannot find module '@playwright/test'", TestRunnerType.playwright
    )
    is_missing_browser, _ = _is_infra_or_env_error(
        1, "", "browserType.launch: Executable doesn't exist at /ms-playwright", TestRunnerType.playwright
    )
    assert is_no_tests is True
    assert is_missing_mod is True
    assert is_missing_browser is True

    headers = _auth_headers(client, "p7-ui@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Point 7 UI", "repository": "acme/demo-p7"},
    ).json()["id"]

    repo_files = [
        "pyproject.toml",
        "app/orders/router.py",
        "tests/test_orders.py",
        "frontend/src/pages/Checkout.tsx",
        "frontend/e2e/checkout.spec.ts",
    ]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "7" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )
    monkeypatch.setattr(
        "app.modules.engine.executor.download_repo_tarball",
        _ok_download_factory(repo_files),
    )

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    planned = client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers)
    assert planned.status_code == 200

    class _PlaywrightMissingDepSandbox:
        def __init__(self) -> None:
            self.destroyed = 0

        def is_available(self) -> bool:
            return True

        def create(self, spec: SandboxSpec) -> SandboxHandle:
            return SandboxHandle(spec.sandbox_id, spec.audit_id, spec.runtime)

        def copy_dir_to_workspace(self, handle: SandboxHandle, local_dir: str) -> None:
            return None

        def execute(
            self,
            handle: SandboxHandle,
            command: list[str],
            timeout_seconds: int,
            extra_secrets: tuple[str, ...] = (),
        ) -> SandboxExecResult:
            if command[0] == "npx":
                return SandboxExecResult(
                    exit_code=1,
                    stdout_redacted="",
                    stderr_redacted="Error: Cannot find module '@playwright/test'",
                    duration_ms=20,
                )
            return SandboxExecResult(
                exit_code=0, stdout_redacted="1 passed", stderr_redacted="", duration_ms=15
            )

        def destroy(self, handle: SandboxHandle) -> None:
            self.destroyed += 1

    stub = _PlaywrightMissingDepSandbox()
    storage = LocalEvidenceStorage(base_dir=str(tmp_path))
    with SessionLocal() as db:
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

    detail = client.get(f"/api/v1/audits/{audit_id}", headers=headers).json()
    by_name = {f["name"]: f for f in detail["functionalities"]}
    assert by_name["UI Checkout"]["result"] == "not_tested"
    assert by_name["UI Checkout"]["origin"] == "code_detected"
    assert by_name["API orders/router"]["result"] == "works"

    findings = client.get(f"/api/v1/findings?audit_id={audit_id}", headers=headers).json()
    assert not any(f["finding_kind"] == "confirmed_bug" for f in findings)


# ---------------- PUNTO 8 ----------------


def test_point8_launcher_uses_relative_path_and_localhost_only() -> None:
    """Punto 8: Iniciar_QA_Studio.bat no debe contener rutas personales ni exponer 0.0.0.0."""
    repo_root = Path(__file__).resolve().parents[2]
    bat = repo_root / "Iniciar_QA_Studio.bat"
    assert bat.is_file()
    content = bat.read_text(encoding="utf-8")
    low = content.lower()

    assert "/mnt/c/users/" not in low
    assert "c:\\users\\" not in low
    assert "yesly" not in low
    assert "pedro" not in low
    assert "%~dp0" in content
    assert "--host 0.0.0.0" not in low
    assert "--host 127.0.0.1" in low


def test_point8_readme_reflects_current_platform_state() -> None:
    """Punto 8: README.md debe estar actualizado y no decir 'Hito 0' ni 'Reservado'."""
    repo_root = Path(__file__).resolve().parents[2]
    readme = repo_root / "README.md"
    assert readme.is_file()
    content = readme.read_text(encoding="utf-8")
    low = content.lower()

    assert "estado actual: hito 0" not in low
    assert "reservado para la aplicación con errores sembrados" not in low
    assert "127.0.0.1" in content
    assert "playwright" in low
    assert "validation_app" in low
    assert "/api/v1/auth/users" in content
