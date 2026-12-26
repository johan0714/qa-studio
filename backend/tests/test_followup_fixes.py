"""Pruebas para los 5 ajustes de seguimiento de QA Studio."""

import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.models import (
    Audit,
    AuditPhase,
    AuditVerdict,
    PhaseStatus,
    Project,
    TestRun,
    TestRunStatus,
)
from app.db.session import SessionLocal
from app.modules.engine.adapters.base import match_specific_test_files
from app.modules.engine.adapters.node_web import NodeWebAdapter
from app.modules.engine.adapters.python_web import PythonWebAdapter
from app.modules.engine.executor import run_execution_phases_f5_and_f8
from app.modules.evidences.storage import LocalEvidenceStorage
from app.modules.reports.verdict import evaluate_verdict
from app.modules.sandbox.manager import SandboxExecResult, SandboxHandle
from app.modules.sandbox.policy import SandboxSpec


def test_followup1_any_failed_test_including_global_suite_produces_not_approved(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Punto 1: si falla cualquier prueba (incluida una suite global), el dictamen es NO APROBADO."""
    ok_phases = [
        AuditPhase(phase_number=3, name="Entorno", status=PhaseStatus.completed),
        AuditPhase(phase_number=5, name="Funcionales", status=PhaseStatus.completed),
    ]
    # 1a. Prueba directa de evaluate_verdict: 1 suite global fallida sin hallazgos críticos -> NO APROBADO
    global_fail_runs = [
        TestRun(status=TestRunStatus.passed, metrics={"scope": "functionality"}),
        TestRun(status=TestRunStatus.failed, metrics={"scope": "global"}),
    ]
    res = evaluate_verdict(ok_phases, [], [], global_fail_runs)
    assert res.verdict == AuditVerdict.not_approved

    # 1b. Flujo E2E: prueba específica en verde, pero suite global `pytest -q` falla -> informe NO APROBADO
    reg = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "fu1@qastudio.example",
            "full_name": "QA Admin",
            "password": "StrongPassword!123",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    project_id = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Global Fail App", "repository": "acme/global-fail"},
    ).json()["id"]

    repo_files = [
        "pyproject.toml",
        "app/orders/router.py",
        "app/reports/router.py",
        "tests/test_orders.py",
    ]
    monkeypatch.setattr(
        "app.modules.engine.orchestrator.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "1" * 40,
            "truncated": False,
            "files": repo_files,
        },
    )
    monkeypatch.setattr(
        "app.modules.sandbox.manager.inspect_host_sandbox_capability",
        lambda: {"ready": False, "configured_runtime": "gvisor"},
    )

    def _ok_download(owner, repo, commit_sha, dest_dir: Path, token=None, timeout=30.0):
        dest_dir.mkdir(parents=True, exist_ok=True)
        for rel in repo_files:
            p = dest_dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# stub\n", encoding="utf-8")
        return dest_dir

    monkeypatch.setattr("app.modules.engine.executor.download_repo_tarball", _ok_download)

    audit_id = client.post(
        "/api/v1/audits",
        headers=headers,
        json={"project_id": project_id, "allow_plan_without_sandbox": True},
    ).json()["audit"]["id"]
    assert client.post(f"/api/v1/audits/{audit_id}/run-planning", headers=headers).status_code == 200

    class _GlobalSuiteFailSandbox:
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
            # Suite global `pytest -q` falla; todo lo demás (prueba específica y bandit) aprueba
            if command == ["pytest", "-q"]:
                return SandboxExecResult(
                    exit_code=1,
                    stdout_redacted="1 failed, 2 passed",
                    stderr_redacted="AssertionError: regression in global suite",
                    duration_ms=30,
                )
            return SandboxExecResult(
                exit_code=0, stdout_redacted="1 passed", stderr_redacted="", duration_ms=10
            )

        def destroy(self, handle: SandboxHandle) -> None:
            return None

    with SessionLocal() as db:
        audit = db.get(Audit, uuid.UUID(audit_id))
        project = db.get(Project, uuid.UUID(project_id))
        assert audit is not None and project is not None
        run_execution_phases_f5_and_f8(
            db=db,
            audit=audit,
            project=project,
            sandbox_manager=_GlobalSuiteFailSandbox(),
            evidence_storage=LocalEvidenceStorage(base_dir=str(tmp_path)),
        )

    report = client.get(f"/api/v1/reports/audits/{audit_id}", headers=headers).json()
    assert report["verdict"] == "not_approved"
    assert report["summary_json"]["test_matrix"]["failed"] >= 1


def test_followup2_match_specific_test_files_ignores_generic_folders_like_routers() -> None:
    """Punto 2: match_specific_test_files no empareja por carpetas genéricas como 'routers'."""
    # Carpeta 'routers' no debe emparejar orders.py con test_users.py ni con test_routers.py
    assert (
        match_specific_test_files(
            module="routers",
            stem="orders",
            existing_test_files=["tests/routers/test_users.py", "tests/test_routers.py"],
            allowed_extensions=(".py",),
        )
        == ()
    )
    assert match_specific_test_files(
        module="routers",
        stem="orders",
        existing_test_files=["tests/routers/test_users.py", "tests/routers/test_orders.py"],
        allowed_extensions=(".py",),
    ) == ("tests/routers/test_orders.py",)

    # Tampoco debe emparejar invoices.py con test_refunds.py solo por compartir carpeta 'billing/'
    assert (
        match_specific_test_files(
            module="billing",
            stem="invoices",
            existing_test_files=["tests/billing/test_refunds.py"],
            allowed_extensions=(".py",),
        )
        == ()
    )
    assert match_specific_test_files(
        module="billing",
        stem="invoices",
        existing_test_files=["tests/billing/test_refunds.py", "tests/billing/test_invoices.py"],
        allowed_extensions=(".py",),
    ) == ("tests/billing/test_invoices.py",)

    # Cuando el archivo tiene nombre genérico (router.py), sí usa el nombre del recurso/módulo ('orders')
    assert match_specific_test_files(
        module="orders",
        stem="router",
        existing_test_files=["tests/test_orders.py", "tests/test_users.py"],
        allowed_extensions=(".py",),
    ) == ("tests/test_orders.py",)

    # Comprobación end-to-end a través del adaptador
    adapter = PythonWebAdapter()
    fns = adapter.discover_functionalities(
        [
            "pyproject.toml",
            "app/routers/orders.py",
            "app/routers/users.py",
            "tests/routers/test_users.py",
        ]
    )
    by_name = {f.name: f for f in fns}
    assert by_name["API routers/users"].specific_test_targets == ("tests/routers/test_users.py",)
    assert by_name["API routers/orders"].specific_test_targets == ()


def test_followup3_test_files_never_appear_as_functionalities() -> None:
    """Punto 3: los archivos de prueba nunca deben aparecer en el inventario de funcionalidades."""
    py_adapter = PythonWebAdapter()
    py_files = [
        "pyproject.toml",
        "app/orders/router.py",
        "tests/test_views.py",
        "tests/test_routers.py",
        "tests/endpoints/test_orders.py",
        "tests/conftest.py",
        "app/orders/router_test.py",
        "frontend/src/pages/Checkout.tsx",
        "frontend/src/pages/Checkout.test.tsx",
        "frontend/src/features/orders/OrdersView.spec.tsx",
    ]
    py_fns = py_adapter.discover_functionalities(py_files)
    py_names = {f.name for f in py_fns}
    assert py_names == {"API orders/router", "UI Checkout"}

    node_adapter = NodeWebAdapter()
    node_files = [
        "package.json",
        "src/routes/orders.ts",
        "src/routes/orders.test.ts",
        "src/pages/Checkout.tsx",
        "src/pages/Checkout.test.tsx",
        "src/pages/Checkout.spec.tsx",
        "__tests__/routes/auth.ts",
    ]
    node_fns = node_adapter.discover_functionalities(node_files)
    node_names = {f.name for f in node_fns}
    assert node_names == {"API routes/orders", "UI Checkout"}


def test_followup4_launcher_runs_alembic_upgrade_head_before_uvicorn() -> None:
    """Punto 4: Iniciar_QA_Studio.bat debe ejecutar 'alembic upgrade head' antes de uvicorn."""
    repo_root = Path(__file__).resolve().parents[2]
    bat_content = (repo_root / "Iniciar_QA_Studio.bat").read_text(encoding="utf-8")

    alembic_pos = bat_content.find("alembic upgrade head")
    uvicorn_pos = bat_content.find("uvicorn app.main:app")
    assert alembic_pos != -1
    assert uvicorn_pos != -1
    assert alembic_pos < uvicorn_pos
    assert "alembic upgrade head && uvicorn app.main:app" in bat_content


def test_followup5_registration_status_endpoint_and_admin_users_ui(client: TestClient) -> None:
    """Punto 5: registro público siempre cerrado, bootstrap controlado + pantalla de usuarios admin."""
    # 1. Antes del bootstrap, el registro público ya está cerrado y se requiere bootstrap controlado
    before = client.get("/api/v1/auth/registration-status")
    assert before.status_code == 200
    assert before.json()["public_registration_open"] is False
    assert before.json()["bootstrap_required"] is True

    # 2. Al completar el bootstrap controlado, bootstrap_required pasa a False
    reg = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={
            "email": "admin-ui@qastudio.example",
            "full_name": "Admin UI",
            "password": "StrongPassword!123",
        },
    )
    assert reg.status_code == 201
    admin_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    after = client.get("/api/v1/auth/registration-status")
    assert after.status_code == 200
    assert after.json()["public_registration_open"] is False
    assert after.json()["bootstrap_required"] is False

    # 3. El administrador crea y lista usuarios; un auditor recibe 403
    created = client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": "qa-member@qastudio.example",
            "full_name": "QA Member",
            "password": "StrongPassword!456",
            "role": "auditor",
        },
    )
    assert created.status_code == 201
    listed = client.get("/api/v1/auth/users", headers=admin_headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    login_aud = client.post(
        "/api/v1/auth/login",
        json={"email": "qa-member@qastudio.example", "password": "StrongPassword!456"},
    )
    aud_headers = {"Authorization": f"Bearer {login_aud.json()['access_token']}"}
    assert client.get("/api/v1/auth/users", headers=aud_headers).status_code == 403

    # 4. La UI incluye pantalla de creación de usuarios para admin y oculta el registro público si está cerrado
    repo_root = Path(__file__).resolve().parents[2]
    users_view = repo_root / "frontend" / "src" / "features" / "users" / "UsersAdminView.tsx"
    app_tsx = repo_root / "frontend" / "src" / "App.tsx"
    assert users_view.is_file()
    users_src = users_view.read_text(encoding="utf-8")
    app_src = app_tsx.read_text(encoding="utf-8")
    assert "api.createUser" in users_src and "api.listUsers" in users_src
    assert "getRegistrationStatus" in app_src
    assert "publicRegistrationOpen" in app_src
    assert "UsersAdminView" in app_src
