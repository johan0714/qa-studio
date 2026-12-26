"""Pruebas de Fase 2: Bootstrap atómico y controlado del administrador inicial."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.models import PlatformAuditLog, SystemBootstrapState, User, UserRole
from app.db.session import SessionLocal
from app.modules.auth.bootstrap import (
    BootstrapAlreadyCompletedError,
    bootstrap_initial_admin,
)
from app.modules.auth.bootstrap_admin import main as bootstrap_cli_main

BOOTSTRAP_TOKEN = os.environ["BOOTSTRAP_TOKEN"]


def test_bootstrap_normal_flow_logs_audit_without_secrets(client: TestClient) -> None:
    """Escenario 1: Inicialización normal controlada vía API con X-Bootstrap-Token."""
    status_before = client.get("/api/v1/auth/registration-status")
    assert status_before.status_code == 200
    assert status_before.json() == {
        "public_registration_open": False,
        "bootstrap_required": True,
        "bootstrap_token_configured": True,
    }

    # Sin token o con token incorrecto -> 403
    no_tok = client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "admin@qastudio.example",
            "full_name": "Admin Inicial",
            "password": "SuperSecurePassword!123",
        },
    )
    assert no_tok.status_code == 403

    bad_tok = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": "wrong-token-value"},
        json={
            "email": "admin@qastudio.example",
            "full_name": "Admin Inicial",
            "password": "SuperSecurePassword!123",
        },
    )
    assert bad_tok.status_code == 403

    # Con token válido -> 201 y rol admin
    ok = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": BOOTSTRAP_TOKEN},
        json={
            "email": "admin@qastudio.example",
            "full_name": "Admin Inicial",
            "password": "SuperSecurePassword!123",
        },
    )
    assert ok.status_code == 201
    body = ok.json()
    assert body["user"]["role"] == "admin"
    assert body["user"]["email"] == "admin@qastudio.example"

    status_after = client.get("/api/v1/auth/registration-status")
    assert status_after.json()["bootstrap_required"] is False
    assert status_after.json()["public_registration_open"] is False

    # Verificar registro en bitácora sin contraseña ni token en texto plano
    with SessionLocal() as db:
        logs = list(
            db.scalars(
                select(PlatformAuditLog).where(PlatformAuditLog.action == "auth.admin.bootstrap")
            ).all()
        )
        assert len(logs) == 1
        serialized = str(logs[0].metadata_json)
        assert "SuperSecurePassword!123" not in serialized
        assert BOOTSTRAP_TOKEN not in serialized
        assert logs[0].metadata_json["method"] == "api_bootstrap"

        # La contraseña nunca se guarda en texto plano en `users`
        user = db.scalar(select(User).where(User.email == "admin@qastudio.example"))
        assert user is not None
        assert user.password_hash != "SuperSecurePassword!123"


def test_bootstrap_two_concurrent_initializations_allow_only_one_admin(tmp_path: Path) -> None:
    """Escenario 2: Dos inicializaciones simultáneas — la BD garantiza exactamente 1 administrador."""
    db_file = tmp_path / "concurrent_bootstrap.db"
    conc_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    Base.metadata.create_all(bind=conc_engine)
    ConcSession = sessionmaker(bind=conc_engine, autoflush=False, autocommit=False)

    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        with ConcSession() as db:
            barrier.wait(timeout=5)
            try:
                bootstrap_initial_admin(
                    db,
                    email=f"race-admin-{idx}@qastudio.example",
                    full_name=f"Race Admin {idx}",
                    password="SuperSecurePassword!999",
                    method="concurrent_test",
                )
                outcome = "created"
            except BootstrapAlreadyCompletedError:
                outcome = "conflict"
            with lock:
                results.append(outcome)

    t1 = threading.Thread(target=_worker, args=(1,))
    t2 = threading.Thread(target=_worker, args=(2,))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert sorted(results) == ["conflict", "created"]
    with ConcSession() as db:
        admins = list(db.scalars(select(User).where(User.role == UserRole.admin)).all())
        states = list(db.scalars(select(SystemBootstrapState)).all())
        assert len(admins) == 1
        assert len(states) == 1
        assert states[0].admin_user_id == admins[0].id
    conc_engine.dispose()


def test_bootstrap_rejected_when_admin_already_exists_in_legacy_install(
    client: TestClient,
) -> None:
    """Escenario 3: Instalación existente que ya tiene un administrador (sin fila singleton previa)."""
    with SessionLocal() as db:
        legacy_admin = User(
            email="legacy-admin@qastudio.example",
            full_name="Legacy Admin",
            password_hash=hash_password("LegacyPassword!123"),
            role=UserRole.admin,
            is_active=True,
        )
        db.add(legacy_admin)
        db.commit()

    # Estado informa que ya no se requiere bootstrap
    st = client.get("/api/v1/auth/registration-status")
    assert st.json()["bootstrap_required"] is False

    # Intento de bootstrap sobre instalación existente -> 409 Conflict
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": BOOTSTRAP_TOKEN},
        json={
            "email": "attacker-admin@qastudio.example",
            "full_name": "Attacker",
            "password": "AttackerPassword!123",
        },
    )
    assert resp.status_code == 409

    with SessionLocal() as db:
        assert db.scalar(select(func.count(User.id))) == 1


def test_public_register_never_grants_admin_even_on_empty_db(client: TestClient) -> None:
    """Escenario 4: Intento de registro público (incluso con campo role=admin en BD vacía) -> 403."""
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "public-hacker@qastudio.example",
            "full_name": "Public Hacker",
            "password": "StrongPassword!123",
            "role": "admin",
        },
    )
    assert resp.status_code == 403

    with SessionLocal() as db:
        assert db.scalar(select(func.count(User.id))) == 0


def test_bootstrap_persists_across_application_restart(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 5: Reinicio de la aplicación tras el bootstrap mantiene bloqueo y acceso del admin."""
    # Inicializar vía CLI controlado usando variable de entorno (sin exponer password en argv)
    monkeypatch.setenv("QA_TEST_INIT_PW", "RestartSafePass!456")
    rc = bootstrap_cli_main(
        [
            "--email",
            "restart-admin@qastudio.example",
            "--full-name",
            "Restart Admin",
            "--password-env",
            "QA_TEST_INIT_PW",
        ]
    )
    assert rc == 0

    # Simular reinicio limpiando caché de configuración y creando nuevo cliente de aplicación
    get_settings.cache_clear()
    from app.main import app as restarted_app

    restarted_client = TestClient(restarted_app)

    status_after = restarted_client.get("/api/v1/auth/registration-status")
    assert status_after.status_code == 200
    assert status_after.json()["bootstrap_required"] is False

    # Re-ejecutar bootstrap por API o CLI tras el reinicio DEBE fallar
    retry_api = restarted_client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": BOOTSTRAP_TOKEN},
        json={
            "email": "second-admin@qastudio.example",
            "full_name": "Second Admin",
            "password": "AnotherPassword!789",
        },
    )
    assert retry_api.status_code == 409
    assert (
        bootstrap_cli_main(
            [
                "--email",
                "second-cli@qastudio.example",
                "--full-name",
                "Second CLI",
                "--password-env",
                "QA_TEST_INIT_PW",
            ]
        )
        == 1
    )

    # El administrador inicial sigue autenticándose con normalidad tras el reinicio
    login = restarted_client.post(
        "/api/v1/auth/login",
        json={"email": "restart-admin@qastudio.example", "password": "RestartSafePass!456"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "admin"


def test_bootstrap_api_fails_closed_when_token_not_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sin BOOTSTRAP_TOKEN configurado (>= 24 chars), el endpoint de bootstrap queda bloqueado (503)."""
    monkeypatch.setenv("BOOTSTRAP_TOKEN", "")
    get_settings.cache_clear()
    try:
        resp = client.post(
            "/api/v1/auth/bootstrap",
            headers={"X-Bootstrap-Token": "anything"},
            json={
                "email": "no-token@qastudio.example",
                "full_name": "No Token",
                "password": "StrongPassword!123",
            },
        )
        assert resp.status_code == 503
    finally:
        monkeypatch.setenv("BOOTSTRAP_TOKEN", BOOTSTRAP_TOKEN)
        get_settings.cache_clear()
