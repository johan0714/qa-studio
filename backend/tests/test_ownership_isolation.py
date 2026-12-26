"""Pruebas de Fase 3: Aislamiento de propiedad, protección de relaciones y owner_id NOT NULL."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.security import hash_password
from app.db.models import (
    Audit,
    PlatformAuditLog,
    Project,
    TestCase,
    TestRun,
    TestRunStatus,
    User,
    UserRole,
)
from app.db.session import SessionLocal
from app.modules.auth.ownership_recovery import recover_orphan_projects

BOOTSTRAP_HEADERS = {"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]}
BACKEND_DIR = Path(__file__).resolve().parents[1]


def _setup_two_users(client: TestClient) -> tuple[dict[str, str], dict[str, str]]:
    """Crea Usuario A (admin vía bootstrap) y Usuario B (auditor creado por admin)."""
    boot = client.post(
        "/api/v1/auth/bootstrap",
        headers=BOOTSTRAP_HEADERS,
        json={
            "email": "user-a@qastudio.example",
            "full_name": "Usuario A",
            "password": "StrongPassword!123",
        },
    )
    assert boot.status_code == 201
    headers_a = {"Authorization": f"Bearer {boot.json()['access_token']}"}

    created_b = client.post(
        "/api/v1/auth/users",
        headers=headers_a,
        json={
            "email": "user-b@qastudio.example",
            "full_name": "Usuario B",
            "password": "StrongPassword!456",
            "role": "auditor",
        },
    )
    assert created_b.status_code == 201

    login_b = client.post(
        "/api/v1/auth/login",
        json={"email": "user-b@qastudio.example", "password": "StrongPassword!456"},
    )
    assert login_b.status_code == 200
    headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}
    return headers_a, headers_b


def test_project_owner_id_not_null_enforced_at_database_level() -> None:
    """La columna projects.owner_id es estrictamente NOT NULL en el esquema de BD."""
    with SessionLocal() as db:
        cols = {col["name"]: col for col in inspect(db.get_bind()).get_columns("projects")}
        assert cols["owner_id"]["nullable"] is False

        db.add(Project(name="Proyecto sin dueño", owner_id=None))  # type: ignore[arg-type]
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_user_a_cannot_access_or_forge_relations_with_user_b_resources(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pruebas negativas Fase 3: Usuario A intenta acceder, modificar o inyectar recursos de B."""
    monkeypatch.setenv("EVIDENCE_LOCAL_DIR", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()

    headers_a, headers_b = _setup_two_users(client)

    # Usuario B crea su proyecto, variables, reglas, auditoría, test_run, hallazgo, evidencia e informe
    proj_b = client.post(
        "/api/v1/projects",
        headers=headers_b,
        json={"name": "Proyecto B Confidencial", "repository": "orgb/secret-app"},
    ).json()["id"]
    client.put(
        f"/api/v1/projects/{proj_b}/env-vars",
        headers=headers_b,
        json={"key": "DB_PASSWORD", "value": "secret-b-pass", "is_secret": True},
    )
    rule_b = client.post(
        f"/api/v1/projects/{proj_b}/business-rules",
        headers=headers_b,
        json={
            "module": "facturacion",
            "description": "No emitir facturas con total cero",
            "expected_behavior": "Rechazar con HTTP 422",
            "is_critical": True,
        },
    ).json()["id"]
    audit_b = client.post(
        "/api/v1/audits", headers=headers_b, json={"project_id": proj_b}
    ).json()["audit"]["id"]

    # Insertar un TestCase y TestRun reales dentro de la auditoría de B
    with SessionLocal() as db:
        tc_b = TestCase(
            audit_id=uuid.UUID(audit_b),
            title="Prueba B",
            expected_result="HTTP 200",
        )
        db.add(tc_b)
        db.flush()
        tr_b = TestRun(
            audit_id=uuid.UUID(audit_b),
            test_case_id=tc_b.id,
            status=TestRunStatus.passed,
        )
        db.add(tr_b)
        db.commit()
        test_run_b_id = str(tr_b.id)

    finding_b = client.post(
        "/api/v1/findings",
        headers=headers_b,
        json={
            "audit_id": audit_b,
            "test_run_id": test_run_b_id,
            "module": "facturacion",
            "functionality_name": "Emisión",
            "severity": "high",
            "title": "Error privado de B",
            "description": "Confidencial B",
        },
    ).json()["id"]
    evidence_b = client.post(
        "/api/v1/evidences",
        headers=headers_b,
        json={
            "audit_id": audit_b,
            "finding_id": finding_b,
            "test_run_id": test_run_b_id,
            "evidence_type": "log",
            "content": "salida privada de B",
        },
    ).json()["id"]
    client.post(f"/api/v1/reports/audits/{audit_b}/generate", headers=headers_b)

    # Usuario A crea su propio proyecto y dos auditorías propias
    proj_a = client.post(
        "/api/v1/projects",
        headers=headers_a,
        json={"name": "Proyecto A", "repository": "orga/app-a"},
    ).json()["id"]
    audit_a1 = client.post(
        "/api/v1/audits", headers=headers_a, json={"project_id": proj_a}
    ).json()["audit"]["id"]
    audit_a2 = client.post(
        "/api/v1/audits", headers=headers_a, json={"project_id": proj_a}
    ).json()["audit"]["id"]

    with SessionLocal() as db:
        tc_a2 = TestCase(
            audit_id=uuid.UUID(audit_a2),
            title="Prueba A2",
            expected_result="HTTP 200",
        )
        db.add(tc_a2)
        db.flush()
        tr_a2 = TestRun(
            audit_id=uuid.UUID(audit_a2),
            test_case_id=tc_a2.id,
            status=TestRunStatus.passed,
        )
        db.add(tr_a2)
        db.commit()
        test_run_a2_id = str(tr_a2.id)

    # --- 1. Usuario A intenta consultar/modificar recursos directos de Usuario B ---
    assert client.get(f"/api/v1/projects/{proj_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/audits/{audit_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/audits/{audit_b}/progress", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/audits/{audit_b}/events/stream", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/audits/{audit_b}/logs/download", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/evidences/{evidence_b}/content", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/findings/{finding_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/reports/audits/{audit_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/reports/audits/{audit_b}/pdf", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/reports/audits/{audit_b}/gate", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/history/projects/{proj_b}", headers=headers_a).status_code == 404
    assert (
        client.get(
            f"/api/v1/history/compare?base_audit_id={audit_a1}&target_audit_id={audit_b}",
            headers=headers_a,
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/projects/{proj_b}/business-rules/{rule_b}",
            headers=headers_a,
            json={"confirmed_by_user": True},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/projects/{proj_b}/business-rules/{rule_b}", headers=headers_a
        ).status_code
        == 404
    )
    assert client.get(f"/api/v1/projects/{proj_b}/env-vars", headers=headers_a).status_code == 404
    assert (
        client.put(
            f"/api/v1/projects/{proj_b}/env-vars",
            headers=headers_a,
            json={"key": "DB_PASSWORD", "value": "hijacked"},
        ).status_code
        == 404
    )

    # --- 2. Filtros explícitos apuntando a IDs de Usuario B deben rechazarse con 404 ---
    assert client.get(f"/api/v1/audits?project_id={proj_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/findings?project_id={proj_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/findings?audit_id={audit_b}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/evidences?audit_id={audit_b}", headers=headers_a).status_code == 404
    assert (
        client.get(f"/api/v1/evidences?finding_id={finding_b}", headers=headers_a).status_code == 404
    )
    assert (
        client.get(f"/api/v1/evidences?test_run_id={test_run_b_id}", headers=headers_a).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/ai/consents?audit_id={audit_b}", headers=headers_a).status_code == 404
    )

    # --- 3. Protección de relaciones cruzadas (forjar test_run_id/finding_id de otro dueño u otra auditoría) ---
    # A intenta crear hallazgo en su propia audit_a1 enlazando test_run de B -> 404
    forged_finding = client.post(
        "/api/v1/findings",
        headers=headers_a,
        json={
            "audit_id": audit_a1,
            "test_run_id": test_run_b_id,
            "module": "auth",
            "functionality_name": "Login",
            "severity": "medium",
            "title": "Intento enlace cruzado B",
            "description": "Debe fallar",
        },
    )
    assert forged_finding.status_code == 404

    # A intenta crear hallazgo en audit_a1 enlazando test_run de su OTRA auditoría audit_a2 -> 404
    cross_audit_finding = client.post(
        "/api/v1/findings",
        headers=headers_a,
        json={
            "audit_id": audit_a1,
            "test_run_id": test_run_a2_id,
            "module": "auth",
            "functionality_name": "Login",
            "severity": "medium",
            "title": "Intento enlace otra auditoría",
            "description": "Debe fallar",
        },
    )
    assert cross_audit_finding.status_code == 404

    # A intenta crear evidencia en audit_a1 enlazando test_run_id o finding_id de B -> 404
    forged_ev_tr = client.post(
        "/api/v1/evidences",
        headers=headers_a,
        json={
            "audit_id": audit_a1,
            "test_run_id": test_run_b_id,
            "evidence_type": "log",
            "content": "forged",
        },
    )
    assert forged_ev_tr.status_code == 404

    forged_ev_fn = client.post(
        "/api/v1/evidences",
        headers=headers_a,
        json={
            "audit_id": audit_a1,
            "finding_id": finding_b,
            "evidence_type": "log",
            "content": "forged",
        },
    )
    assert forged_ev_fn.status_code == 404


def test_ownership_recovery_never_blindly_assigns_and_migration_blocks_nulls(
    tmp_path: Path,
) -> None:
    """Verifica backfill seguro con evidencia + bloqueo de migración NOT NULL si quedan NULLs."""
    mig_db = tmp_path / "migration_owner_check.db"
    db_url = f"sqlite:///{mig_db.as_posix()}"
    env = dict(os.environ)
    env["DATABASE_URL"] = db_url

    # 1. Llevar BD a revisión c3a1f7b2e904 (antes de exigir NOT NULL en projects.owner_id)
    res_pre = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "c3a1f7b2e904"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_pre.returncode == 0, res_pre.stderr

    mig_engine = create_engine(db_url, connect_args={"check_same_thread": False})
    MigSession = sessionmaker(bind=mig_engine, autoflush=False, autocommit=False)

    # Sembrar 2 usuarios + 3 proyectos con owner_id=NULL:
    # - p_log: recuperable por PlatformAuditLog(project.create) -> user2
    # - p_audit: recuperable por Audit.created_by único -> user2
    # - p_unknown: sin evidencia (NO debe asignarse ciegamente al primer admin user1)
    with MigSession() as db:
        u1 = User(
            email="first-admin@qastudio.example",
            full_name="First Admin",
            password_hash=hash_password("StrongPassword!123"),
            role=UserRole.admin,
        )
        u2 = User(
            email="real-owner@qastudio.example",
            full_name="Real Owner",
            password_hash=hash_password("StrongPassword!456"),
            role=UserRole.auditor,
        )
        db.add_all([u1, u2])
        db.flush()

        p_log_id = uuid.uuid4()
        p_audit_id = uuid.uuid4()
        p_unknown_id = uuid.uuid4()
        for pid, pname in (
            (p_log_id, "Proj By Log"),
            (p_audit_id, "Proj By Audit"),
            (p_unknown_id, "Proj Undetermined"),
        ):
            db.execute(
                text(
                    "INSERT INTO projects (id, owner_id, name, description, repo_owner, repo_name, "
                    "default_branch, target_branch, language, framework, app_type, database_engine, "
                    "install_cmd, run_cmd, test_cmd, special_instructions, detected_config, is_configured, "
                    "created_at, updated_at) "
                    "VALUES (:id, NULL, :name, '', '', '', 'main', 'main', '', '', 'web', '', '', '', '', '', '{}', 0, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"id": pid.hex, "name": pname},
            )
        db.add(
            PlatformAuditLog(
                actor_user_id=u2.id,
                action="project.create",
                resource_type="project",
                resource_id=str(p_log_id),
                metadata_json={},
            )
        )
        db.add(
            Audit(
                project_id=p_audit_id,
                created_by=u2.id,
                branch="main",
            )
        )
        db.commit()
        u2_id = u2.id

    # 2. Intentar migrar a head con proyectos NULL DEBE fallar sin asignar ciegamente
    res_blocked = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_blocked.returncode != 0
    assert "ownership_recovery" in (res_blocked.stderr + res_blocked.stdout)

    # 3. Ejecutar recuperación basada en evidencia -> recupera p_log y p_audit, deja p_unknown sin asignar
    with MigSession() as db:
        summary1 = recover_orphan_projects(db, dry_run=False)
        assert summary1["total_orphans_before"] == 3
        assert len(summary1["recovered"]) == 2
        assert len(summary1["unresolved"]) == 1
        assert summary1["unresolved"][0]["project_id"] == str(p_unknown_id)
        for item in summary1["recovered"]:
            assert item["owner_id"] == str(u2_id)

        # 4. Administrador asigna explícitamente el proyecto indeterminado
        summary2 = recover_orphan_projects(
            db,
            dry_run=False,
            explicit_assignments={p_unknown_id: "first-admin@qastudio.example"},
        )
        assert summary2["remaining_orphans"] == 0

    mig_engine.dispose()

    # 5. Ahora la migración `alembic upgrade head` aplica NOT NULL limpiamente
    res_ok = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok.returncode == 0, res_ok.stderr
