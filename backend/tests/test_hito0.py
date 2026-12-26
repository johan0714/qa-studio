import os

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import decrypt_secret, encrypt_secret

_BOOTSTRAP_HEADERS = {"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]}


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"


def test_system_status_honest_defaults(client: TestClient) -> None:
    response = client.get("/api/v1/system/status")
    assert response.status_code == 200
    body = response.json()
    assert body["sandbox"]["allow_unsandboxed_dev_runner"] is False
    assert body["sandbox"]["ready"] is False
    assert body["github_app"]["configured"] is False
    assert body["ai_provider"]["provider"] == "disabled"


def test_register_login_and_rbac_assignment(client: TestClient) -> None:
    first = client.post(
        "/api/v1/auth/bootstrap",
        headers=_BOOTSTRAP_HEADERS,
        json={
            "email": "admin@qastudio.example",
            "full_name": "Admin Inicial",
            "password": "StrongPassword!123",
        },
    )
    assert first.status_code == 201
    assert first.json()["user"]["role"] == "admin"
    admin_headers = {"Authorization": f"Bearer {first.json()['access_token']}"}

    # El registro público queda cerrado tras el primer administrador
    closed = client.post(
        "/api/v1/auth/register",
        json={
            "email": "auditor@qastudio.example",
            "full_name": "Intento Público",
            "password": "StrongPassword!456",
        },
    )
    assert closed.status_code == 403

    # El administrador crea nuevas cuentas y evita duplicados
    dup = client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": "admin@qastudio.example",
            "full_name": "Duplicado",
            "password": "StrongPassword!123",
            "role": "auditor",
        },
    )
    assert dup.status_code == 409

    second = client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": "auditor@qastudio.example",
            "full_name": "Auditor QA",
            "password": "StrongPassword!456",
            "role": "auditor",
        },
    )
    assert second.status_code == 201
    assert second.json()["role"] == "auditor"

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "auditor@qastudio.example", "password": "StrongPassword!456"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "auditor@qastudio.example"


def test_auth_rejects_missing_or_invalid_token(client: TestClient) -> None:
    assert client.get("/api/v1/auth/me").status_code == 401
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid"}).status_code
        == 401
    )


def test_secret_encryption_roundtrip() -> None:
    plain = "super-secret-env-value-123"
    cipher = encrypt_secret(plain)
    assert cipher != plain
    assert decrypt_secret(cipher) == plain


def test_production_safety_rejects_unsandboxed_runner() -> None:
    settings = Settings(
        environment="production",
        secret_key="x" * 40,
        fernet_encryption_key="y" * 44,
        allow_unsandboxed_dev_runner=True,
    )
    with pytest.raises(RuntimeError, match="ALLOW_UNSANDBOXED_DEV_RUNNER"):
        settings.validate_production_safety()
