"""Pruebas de Fase 6 y Fase 8: integridad de CI/CD en .github/workflows y despliegue de producción."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_github_actions_workflows_exist_and_have_no_hardcoded_prod_secrets() -> None:
    workflows_dir = REPO_ROOT / ".github" / "workflows"
    expected = {
        "backend-ci.yml",
        "frontend-ci.yml",
        "runner-ci.yml",
        "integration-ci.yml",
        "secrets-scan.yml",
        "security.yml",
    }
    present = {p.name for p in workflows_dir.glob("*.yml")}
    assert expected.issubset(present)

    for name in expected:
        text = (workflows_dir / name).read_text(encoding="utf-8")
        assert "permissions:" in text
        assert "ghp_" not in text
        assert "BEGIN RSA PRIVATE KEY" not in text
        # Ningún workflow de CI puede activar ejecución insegura sin sandbox
        assert 'ALLOW_UNSANDBOXED_DEV_RUNNER: "true"' not in text
        assert "ALLOW_UNSANDBOXED_DEV_RUNNER: true" not in text

    # Verificar Dependabot, archivos de políticas de seguridad y scripts de control
    assert (REPO_ROOT / ".github" / "dependabot.yml").is_file()
    assert (REPO_ROOT / ".gitleaks.toml").is_file()
    assert (REPO_ROOT / ".trivyignore").is_file()
    assert (REPO_ROOT / ".pip-audit-ignore.json").is_file()
    assert (REPO_ROOT / "scripts" / "check_coverage.py").is_file()
    assert (REPO_ROOT / "scripts" / "check_pip_audit.py").is_file()
    assert (REPO_ROOT / "runner" / "pyproject.toml").is_file()

    # Verificar que el frontend tiene ESLint + Vitest + Node >= 22.22.2 configurados
    assert (REPO_ROOT / "frontend" / "eslint.config.js").is_file()
    assert (REPO_ROOT / "frontend" / "vitest.config.ts").is_file()
    assert (REPO_ROOT / "frontend" / "src" / "test" / "setup.ts").is_file()
    pkg_text = (REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    assert '"lint": "eslint src"' in pkg_text
    assert '"test:coverage": "vitest run --coverage"' in pkg_text
    assert '"node": ">=22.22.2"' in pkg_text

    # Verificar Node 24 LTS en workflows de frontend y seguridad (compatible con Vitest 5 / jsdom 31)
    assert 'node-version: "24"' in (workflows_dir / "frontend-ci.yml").read_text(encoding="utf-8")
    assert 'node-version: "24"' in (workflows_dir / "security.yml").read_text(encoding="utf-8")

    # Verificar nombres de artefactos de cobertura exigidos por el contrato CI
    for wf_name, artifact in (
        ("frontend-ci.yml", "name: frontend-coverage\n"),
        ("backend-ci.yml", "name: backend-coverage\n"),
        ("runner-ci.yml", "name: runner-coverage\n"),
    ):
        assert artifact in (workflows_dir / wf_name).read_text(encoding="utf-8")

    # Verificar que Integration CI apunta explícitamente a PostgreSQL 16 y Redis 7
    int_text = (workflows_dir / "integration-ci.yml").read_text(encoding="utf-8")
    assert "QA_TEST_DATABASE_URL:" in int_text
    assert "QA_TEST_REDIS_URL:" in int_text
    assert "tests/test_services_integration.py" in int_text


def test_production_compose_separates_backend_from_docker_socket() -> None:
    compose_path = REPO_ROOT / "infra" / "docker-compose.prod.yml"
    cp_path = REPO_ROOT / "infra" / "docker-compose.control-plane.prod.yml"
    runner_path = REPO_ROOT / "infra" / "docker-compose.runner.prod.yml"

    assert compose_path.is_file()
    assert cp_path.is_file()
    assert runner_path.is_file()

    text = compose_path.read_text(encoding="utf-8")
    cp_text = cp_path.read_text(encoding="utf-8")
    runner_text = runner_path.read_text(encoding="utf-8")

    # Dockerfiles existen y usan Node 24 LTS en frontend
    assert (REPO_ROOT / "backend" / "Dockerfile").is_file()
    assert (REPO_ROOT / "frontend" / "Dockerfile").is_file()
    assert "FROM node:24-alpine" in (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert (REPO_ROOT / "frontend" / "nginx.conf").is_file()
    assert (REPO_ROOT / "runner" / "service" / "Dockerfile").is_file()

    # 1. En el despliegue single-host de staging solo `runner` menciona docker.sock y usa QA_RUNNER_ENV
    assert text.count("/var/run/docker.sock:/var/run/docker.sock") == 1
    assert "QA_RUNNER_ENV: production" in text
    assert "RUNNER_ENVIRONMENT:" not in text

    # 2. En el nodo Control Plane de producción (VM A): CERO docker.sock montado y CERO servicio runner
    cp_non_comment = "\n".join(
        line for line in cp_text.splitlines() if not line.lstrip().startswith("#")
    )
    assert "docker.sock" not in cp_non_comment
    assert "\n  runner:\n" not in cp_non_comment
    assert "RUNNER_URL: ${RUNNER_URL:?" in cp_text
    assert 'ALLOW_UNSANDBOXED_DEV_RUNNER: "false"' in cp_text

    # 3. En la VM dedicada del Runner (VM B): CERO secretos de BD/JWT/Fernet y endurecimiento completo
    assert "QA_RUNNER_ENV: production" in runner_text
    assert "RUNNER_ENVIRONMENT:" not in runner_text
    assert "POSTGRES_PASSWORD" not in runner_text
    assert "DATABASE_URL" not in runner_text
    assert "SECRET_KEY" not in runner_text
    assert "FERNET_ENCRYPTION_KEY" not in runner_text
    assert "read_only: true" in runner_text
    assert "no-new-privileges:true" in runner_text
    assert "ALL" in runner_text

    # El Dockerfile del backend nunca instala docker ni corre como root
    backend_df = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "docker.io" not in backend_df
    assert "USER 10001:10001" in backend_df

    # Sin contraseñas reales en el Compose (se exigen variables ${...:?})
    for doc in (text, cp_text):
        assert "${POSTGRES_PASSWORD:?" in doc
        assert "${REDIS_PASSWORD:?" in doc
        assert "${SECRET_KEY:?" in doc
        assert "${FERNET_ENCRYPTION_KEY:?" in doc
        assert "${RUNNER_API_TOKEN:?" in doc
