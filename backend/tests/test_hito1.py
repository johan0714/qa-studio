import os

import pytest
from fastapi.testclient import TestClient

from app.modules.github.service import GitHubIntegrationError, parse_github_repo
from app.modules.projects.detector import detect_stack_from_files


def _register_and_get_headers(client: TestClient, email: str, password: str = "StrongPass!123") -> dict:
    resp = client.post(
        "/api/v1/auth/bootstrap",
        headers={"X-Bootstrap-Token": os.environ["BOOTSTRAP_TOKEN"]},
        json={"email": email, "full_name": "Usuario Test", "password": password},
    )
    assert resp.status_code == 201
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_parse_github_repo_accepts_valid_formats() -> None:
    assert parse_github_repo("octocat/hello-world").full_name == "octocat/hello-world"
    assert parse_github_repo("https://github.com/octocat/hello-world.git").full_name == "octocat/hello-world"


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "http://localhost:8080/org/repo",
        "https://evil.example.com/org/repo",
        "ftp://github.com/org/repo",
        "only-one-segment",
    ],
)
def test_parse_github_repo_rejects_invalid_or_ssrf(bad_input: str) -> None:
    with pytest.raises(GitHubIntegrationError):
        parse_github_repo(bad_input)


def test_detector_python_react_and_unknown() -> None:
    detected = detect_stack_from_files(
        [
            "backend/pyproject.toml",
            "backend/app/main.py",
            "backend/alembic.ini",
            "frontend/package.json",
            "frontend/vite.config.ts",
        ]
    )
    assert "Python" in detected["language"]
    assert "React/Vite" in detected["framework"]
    assert detected["app_type"] == "fullstack"
    assert "PostgreSQL" in detected["database_engine"]
    assert "run_cmd" in detected["missing_fields"]

    empty = detect_stack_from_files(["README.md"])
    assert "language" in empty["missing_fields"]
    assert "framework" in empty["missing_fields"]


def test_project_crud_env_vars_and_business_rules(client: TestClient) -> None:
    admin_headers = _register_and_get_headers(client, "admin@qastudio.example")
    created_auditor = client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": "auditor@qastudio.example",
            "full_name": "Auditor Test",
            "password": "StrongPass!123",
            "role": "auditor",
        },
    )
    assert created_auditor.status_code == 201
    auditor_login = client.post(
        "/api/v1/auth/login",
        json={"email": "auditor@qastudio.example", "password": "StrongPass!123"},
    )
    assert auditor_login.status_code == 200
    auditor_headers = {"Authorization": f"Bearer {auditor_login.json()['access_token']}"}

    create = client.post(
        "/api/v1/projects",
        headers=auditor_headers,
        json={
            "name": "Portal Ventas",
            "description": "Aplicación de prueba",
            "repository": "https://github.com/octocat/hello-world",
            "default_branch": "main",
            "target_branch": "develop",
            "language": "Python",
            "run_cmd": "uvicorn app.main:app",
        },
    )
    assert create.status_code == 201
    project = create.json()
    project_id = project["id"]
    assert project["repo_owner"] == "octocat"
    assert project["repo_name"] == "hello-world"
    assert project["is_configured"] is True

    # Variable de entorno secreta: se cifra y nunca se devuelve en texto plano
    env_resp = client.put(
        f"/api/v1/projects/{project_id}/env-vars",
        headers=auditor_headers,
        json={"key": "API_TOKEN", "value": "top-secret-value-999", "is_secret": True},
    )
    assert env_resp.status_code == 200
    assert env_resp.json()["has_value"] is True
    assert "top-secret-value-999" not in env_resp.text

    listed_env = client.get(f"/api/v1/projects/{project_id}/env-vars", headers=auditor_headers)
    assert listed_env.status_code == 200
    assert "top-secret-value-999" not in listed_env.text

    # Regla de negocio y confirmación explícita
    rule = client.post(
        f"/api/v1/projects/{project_id}/business-rules",
        headers=auditor_headers,
        json={
            "module": "facturacion",
            "description": "No emitir factura con total negativo",
            "expected_behavior": "Retornar HTTP 422 y no insertar registro",
            "is_critical": True,
        },
    )
    assert rule.status_code == 201
    rule_id = rule.json()["id"]
    assert rule.json()["confirmed_by_user"] is False

    confirmed = client.patch(
        f"/api/v1/projects/{project_id}/business-rules/{rule_id}",
        headers=auditor_headers,
        json={"confirmed_by_user": True},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["confirmed_by_user"] is True
    assert confirmed.json()["confirmed_at"] is not None

    # Aislamiento por dueño: otro usuario (incluso admin) no puede borrar el proyecto ajeno
    assert client.delete(f"/api/v1/projects/{project_id}", headers=admin_headers).status_code == 404
    assert client.delete(f"/api/v1/projects/{project_id}", headers=auditor_headers).status_code == 204


def test_github_resolve_and_project_detect_mocked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _register_and_get_headers(client, "lead@qastudio.example")

    monkeypatch.setattr(
        "app.modules.github.router.fetch_repo_info",
        lambda owner, repo, token=None: {
            "owner": owner,
            "repo": repo,
            "default_branch": "main",
            "is_private": False,
            "description": "Demo repo",
            "language": "Python",
            "branches": [{"name": "main", "commit_sha": "a" * 40}],
        },
    )
    resolved = client.post(
        "/api/v1/github/resolve",
        headers=headers,
        json={"repository": "acme/demo-app"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["default_branch"] == "main"
    assert resolved.json()["branches"][0]["commit_sha"] == "a" * 40

    created = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Demo Auto", "repository": "acme/demo-app", "target_branch": "main"},
    )
    assert created.status_code == 201
    project_id = created.json()["id"]

    monkeypatch.setattr(
        "app.modules.projects.router.fetch_repo_tree",
        lambda owner, repo, branch, token=None: {
            "branch": branch,
            "commit_sha": "b" * 40,
            "truncated": False,
            "files": ["requirements.txt", "manage.py", "tests/test_views.py"],
        },
    )
    detected = client.post(f"/api/v1/projects/{project_id}/detect", headers=headers)
    assert detected.status_code == 200
    body = detected.json()
    assert body["commit_sha"] == "b" * 40
    assert body["project"]["language"] == "Python"
    assert body["project"]["framework"] == "Django"
    assert body["project"]["is_configured"] is True


def test_delete_project_cascades_audits_findings_and_reports(client: TestClient) -> None:
    admin_headers = _register_and_get_headers(client, "deladmin@qastudio.example")
    project_id = client.post(
        "/api/v1/projects",
        headers=admin_headers,
        json={"name": "Proyecto Borrable", "repository": "acme/borrable"},
    ).json()["id"]

    audit_id = client.post(
        "/api/v1/audits",
        headers=admin_headers,
        json={"project_id": project_id},
    ).json()["audit"]["id"]
    client.post(
        "/api/v1/findings",
        headers=admin_headers,
        json={
            "audit_id": audit_id,
            "module": "core",
            "title": "Error de prueba",
            "description": "Debe eliminarse en cascada con el proyecto.",
        },
    )
    client.post(f"/api/v1/reports/audits/{audit_id}/generate", headers=admin_headers)

    deleted = client.delete(f"/api/v1/projects/{project_id}", headers=admin_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/projects/{project_id}", headers=admin_headers).status_code == 404
    assert client.get(f"/api/v1/audits/{audit_id}", headers=admin_headers).status_code == 404
