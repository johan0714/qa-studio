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

    # Verificar Dependabot, archivos de políticas de seguridad y scripts de control
    assert (REPO_ROOT / ".github" / "dependabot.yml").is_file()
    assert (REPO_ROOT / ".gitleaks.toml").is_file()
    assert (REPO_ROOT / ".trivyignore").is_file()
    assert (REPO_ROOT / ".pip-audit-ignore.json").is_file()
    assert (REPO_ROOT / "scripts" / "check_coverage.py").is_file()
    assert (REPO_ROOT / "scripts" / "check_pip_audit.py").is_file()
    assert (REPO_ROOT / "runner" / "pyproject.toml").is_file()

    # Verificar que el frontend tiene ESLint + Vitest configurados
    assert (REPO_ROOT / "frontend" / "eslint.config.js").is_file()
    assert (REPO_ROOT / "frontend" / "vitest.config.ts").is_file()
    assert (REPO_ROOT / "frontend" / "src" / "test" / "setup.ts").is_file()
    pkg_text = (REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    assert '"lint": "eslint src"' in pkg_text
    assert '"test:coverage": "vitest run --coverage"' in pkg_text

    # Verificar nombres de artefactos de cobertura exigidos por el contrato CI
    for wf_name, artifact in (
        ("frontend-ci.yml", "name: frontend-coverage\n"),
        ("backend-ci.yml", "name: backend-coverage\n"),
        ("runner-ci.yml", "name: runner-coverage\n"),
    ):
        assert artifact in (workflows_dir / wf_name).read_text(encoding="utf-8")


def test_production_compose_separates_backend_from_docker_socket() -> None:
    compose_path = REPO_ROOT / "infra" / "docker-compose.prod.yml"
    assert compose_path.is_file()
    text = compose_path.read_text(encoding="utf-8")

    # Dockerfiles existen
    assert (REPO_ROOT / "backend" / "Dockerfile").is_file()
    assert (REPO_ROOT / "frontend" / "Dockerfile").is_file()
    assert (REPO_ROOT / "frontend" / "nginx.conf").is_file()
    assert (REPO_ROOT / "runner" / "service" / "Dockerfile").is_file()

    # Solo el servicio runner menciona /var/run/docker.sock (una sola aparición en todo el Compose)
    assert text.count("/var/run/docker.sock:/var/run/docker.sock") == 1

    # El Dockerfile del backend nunca instala docker ni corre como root
    backend_df = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "docker.io" not in backend_df
    assert "USER 10001:10001" in backend_df

    # Sin contraseñas reales en el Compose (se exigen variables ${...:?})
    assert "${POSTGRES_PASSWORD:?" in text
    assert "${REDIS_PASSWORD:?" in text
    assert "${SECRET_KEY:?" in text
    assert "${FERNET_ENCRYPTION_KEY:?" in text
    assert "${RUNNER_API_TOKEN:?" in text
